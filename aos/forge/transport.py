"""One gh api invocation per request. Pagination belongs here, never in gh."""

import json
import re
import subprocess
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from time import sleep
from typing import Any, Generic, TypeVar

from aos.observe import log, trace

T = TypeVar("T")


@dataclass(frozen=True)
class Collection(Generic[T]):
    items: tuple[T, ...]
    complete: bool


class ForgeError(Exception):
    def __init__(
        self, message: str, *, uncertain: bool = False, transient: bool = False
    ):
        super().__init__(message)
        self.uncertain = uncertain
        self.transient = transient


class DiffTooLarge(ForgeError):
    """The GitHub PR diff exceeded the server's size limit."""


class RulesPlanUnavailable(ForgeError):
    """GitHub explicitly identified a repository plan limitation."""


class Client:
    def __init__(
        self,
        root: Path,
        host: str,
        repo: str,
        *,
        purpose="user",
        dry_run=False,
        transport=None,
        current=False,
        account_env=None,
    ):
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", host):
            raise ValueError("expected hostname")
        if not re.fullmatch(r"[\w.-]+/[\w.-]+", repo, re.ASCII) or set(
            repo.split("/")
        ) & {".", ".."}:
            raise ValueError("expected OWNER/REPOSITORY")
        self.root, self.host, self.repo = root, host.lower(), repo
        self.purpose, self.dry_run = purpose, dry_run
        self.transport = transport or self._gh
        self.counts = Counter()
        self._env = account_env
        self._env_lock = Lock()
        self._counts_lock = Lock()
        self.current = current

    def _gh(self, method, endpoint, data, headers):
        from aos.native.accounts import environment

        args = ["gh", "api", "--hostname", self.host, "--method", method, endpoint]
        for name, value in headers.items():
            args.extend(["-H", f"{name}: {value}"])
        if data is not None:
            args.extend(["--input", "-"])
        try:
            with self._env_lock:
                if self._env is None:
                    self._env = environment(
                        self.root, "gh", host=self.host, current=self.current
                    )
            result = subprocess.run(
                args,
                check=False,
                cwd=self.root,
                env=self._env,
                capture_output=True,
                timeout=30,
                input=json.dumps(data).encode() if data is not None else None,
            )
        except (ValueError, OSError) as exc:
            raise ForgeError("GitHub client unavailable") from exc
        if result.returncode:
            status = re.search(rb"\(HTTP (\d+)\)", result.stderr)
            if (
                status
                and status[1] == b"406"
                and method == "GET"
                and endpoint.startswith(f"repos/{self.repo}/pulls/")
                and headers.get("Accept") == "application/vnd.github.diff"
            ):
                try:
                    body = json.loads(result.stdout)
                except ValueError:
                    body = None
                errors = body.get("errors") if isinstance(body, dict) else None
                if isinstance(errors, list) and any(
                    isinstance(err, dict)
                    and err.get("resource") == "PullRequest"
                    and err.get("field") == "diff"
                    and err.get("code") == "too_large"
                    for err in errors
                ):
                    raise DiffTooLarge("GitHub PR diff too large")
            if (
                status
                and status[1] == b"403"
                and method == "GET"
                and endpoint.startswith(f"repos/{self.repo}/rules/branches/")
            ):
                try:
                    body = json.loads(result.stdout)
                except ValueError:
                    body = None
                if isinstance(body, dict) and body.get("message") == (
                    "Upgrade to GitHub Pro or make this repository public to enable this feature."
                ):
                    raise RulesPlanUnavailable(
                        "Branch rules unavailable on current GitHub plan"
                    )
            if status and int(status[1]) in {
                400,
                401,
                403,
                404,
                405,
                409,
                412,
                422,
                429,
            }:
                raise ForgeError(f"GitHub rejected request ({int(status[1])})")
            raise ForgeError(
                "GitHub result unavailable",
                uncertain=True,
                transient=bool(status and 500 <= int(status[1]) < 600),
            )
        if headers.get("Accept") == "application/vnd.github.diff":
            return result.stdout.decode(errors="replace")
        return json.loads(result.stdout) if result.stdout else None

    def request(
        self, operation: str, path: str, *, method="GET", data=None, headers=None
    ) -> Any:
        # Only the adapter builds paths. Absolute paths address account and GraphQL endpoints.
        endpoint = (
            path[1:]
            if path.startswith("/")
            else f"repos/{self.repo}" + (f"/{path}" if path else "")
        )
        write = method != "GET" and not (
            path == "/graphql" and data["query"].lstrip().startswith("query ")
        )
        if write and self.dry_run:
            raise ForgeError("dry run")
        for attempt in range(2):
            with self._counts_lock:
                self.counts["write" if write else self.purpose, operation] += 1
            try:
                with trace.span(
                    "forge.request",
                    kind="client",
                    route=operation,
                    purpose="write" if write else self.purpose,
                    method=method,
                    attempt=attempt,
                ) as span:
                    log.trace("forge.request", route=operation, method=method)
                    try:
                        result = self.transport(method, endpoint, data, headers or {})
                    except RulesPlanUnavailable as exc:
                        # An expected capability response still counts as one request.
                        span.set(reason="plan_unavailable")
                        result = exc
                    if isinstance(result, str):
                        span.set(output_bytes=len(result.encode()))
                break
            except ForgeError as exc:
                if write or attempt or not exc.transient:
                    raise
                trace.event("forge.retry", attempt=attempt, retryable=True)
                sleep(0.25)
            except (OSError, subprocess.SubprocessError, ValueError) as exc:
                raise ForgeError("GitHub result unavailable", uncertain=write) from exc
        if isinstance(result, RulesPlanUnavailable):
            raise result
        if path == "/graphql" and (
            not isinstance(result, dict) or result.get("errors")
        ):
            raise ForgeError("GraphQL result unavailable", uncertain=write)
        return result

    def pages(
        self, operation: str, path: str, key: str | None = None
    ) -> Collection[dict]:
        rows = []
        sep = "&" if "?" in path else "?"
        page = 0
        restriction = None
        with trace.span("forge.pages", kind="client", route=operation) as span:
            for page in range(1, 101):
                try:
                    payload = self.request(
                        operation, f"{path}{sep}per_page=100&page={page}"
                    )
                    batch = payload[key] if key else payload
                    if not isinstance(batch, list) or not all(
                        isinstance(item, dict) for item in batch
                    ):
                        break
                    rows.extend(batch)
                    if len(batch) < 100:
                        total = (
                            payload.get("total_count", len(rows)) if key else len(rows)
                        )
                        result = Collection(tuple(rows), len(rows) == total)
                        span.set(pages=page, complete=result.complete)
                        return result
                except ForgeError as exc:
                    if operation == "ci.rules" and page == 1:
                        if isinstance(exc, RulesPlanUnavailable):
                            restriction = exc
                            span.set(reason="plan_unavailable")
                            break
                        raise
                    break
                except (KeyError, TypeError):
                    break
            span.set(pages=page, complete=False)
        if restriction:
            raise restriction
        return Collection(tuple(rows), False)
