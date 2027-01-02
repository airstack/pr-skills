"""GitHub via gh and HTTPS. No shell, stored credentials or application write retries."""

import aos
import json
import os
from functools import partial
from copy import copy
import subprocess
lazy import hashlib
import re
import time
lazy from datetime import datetime, timezone
lazy from urllib.parse import urlencode, quote
lazy from email.utils import format_datetime, parsedate_to_datetime

from . import GITHUB_TIMING
from .comments import render
from aos.sdk import Observation, Outcome, Page
from aos.core.diagnostics import scrub
from aos.core.store import Failure


class APIError(Exception):
    # Set when GitHub refused the request for its rate limit: when to try again.
    limited_until = None

    def __init__(self, message="", *, diagnostic=None):
        super().__init__(message)
        self.poll_diagnostic = diagnostic or scrub(message)


def rate_limit(status, head, text, now):
    """When GitHub allows the next request, if it marks this refusal as a rate limit."""
    if status not in ("403", "429"):
        return None
    headers = {
        name.strip().lower(): value.strip()
        for name, _, value in (line.partition(b":") for line in head.splitlines())
    }
    retry = headers.get(b"retry-after", b"")
    reset = headers.get(b"x-ratelimit-reset", b"")
    if retry.isdigit():
        return now + max(1, int(retry))
    if headers.get(b"x-ratelimit-remaining") == b"0" and reset.isdigit():
        return max(now + 1, int(reset))
    if status == "429" or re.search(rb"(?i)API rate limit exceeded|secondary rate limit", text):
        # GitHub asks for at least a minute when it names no time.
        return now + 60


def diagnostic(result, status):
    line = scrub(result.stderr.decode(errors="replace"))
    return " · ".join(
        filter(
            None,
            (f"gh exit {result.returncode}", f"HTTP {status}" if status else "", line),
        )
    )


class Unsent(APIError):
    """Role login failed before gh api could send the request."""


class Rejected(APIError):
    pass


class ServerError(APIError):
    """A definite HTTP 5xx response."""


class Missing(APIError):
    pass


def api(path, method="GET", data=None, timeout=8, headers=(), *, account=None, response=None):
    # The response headers say when a rate limit ends.
    cmd = ["gh", "api", "--hostname", "github.com", "--method", method, path, "--include"]
    for header in headers:
        cmd.extend(("-H", header))
    if data is not None:
        cmd.extend(("--input", "-"))
    env = None
    if account:
        # Keep the shared gh default unchanged.
        deadline = time.monotonic() + timeout
        try:
            lookup = subprocess.run(
                [
                    "gh",
                    "auth",
                    "token",
                    "--hostname",
                    "github.com",
                    "--user",
                    account,
                    "--no-refresh",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                # Leave time for the sender to return a definitive rejection.
                timeout=max(0, timeout - 0.05),
                env={
                    k: v
                    for k, v in os.environ.items()
                    if k not in ("GH_TOKEN", "GITHUB_TOKEN")
                },
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise Unsent("GitHub account unavailable") from exc
        timeout = deadline - time.monotonic()
        if lookup.returncode or not lookup.stdout.strip() or timeout <= 0:
            raise Unsent("GitHub account unavailable")
        env = dict(os.environ, GH_TOKEN=lookup.stdout.strip().decode())
    try:
        result = subprocess.run(
            cmd,
            env=env,
            input=json.dumps(data).encode() if data is not None else b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise APIError(
            "transport unavailable", diagnostic=f"gh {type(exc).__name__}"
        ) from exc
    status = None
    head = b""
    if match := re.match(rb"HTTP/[\d.]+ (\d{3})\b", result.stdout):
        status = match[1].decode()
        head, _, result.stdout = result.stdout.replace(b"\r\n", b"\n").partition(b"\n\n")
    elif result.returncode and (
        match := re.search(rb"HTTP(?:/[\d.]+)? (\d{3})\b", result.stderr)
    ):
        status = match[1].decode()
    return decode(path, method, data, headers, response, status, head, result.stdout, result)


def decode(path, method, data, headers, response, status, head, body, gh=None, *, reason=""):
    if response is not None:
        date = re.search(rb"(?im)^date:[ \t]*(.*)$", head)
        response["github_date"] = date[1].strip().decode("ascii", "replace") if date else None
        tag = re.search(rb"(?im)^etag:[ \t]*(.*)$", head)
        if tag:
            response["etag"] = tag[1].strip().decode("ascii", "replace")
    if headers and status == "304":
        return None
    failed = gh.returncode if gh else int(status) > 299
    if failed:
        stderr = gh.stderr if gh else b""
        until = rate_limit(status, head, stderr + body, time.time())
        # A primary GraphQL refusal on a linked-issue lookup cannot exhaust REST.
        if path == "graphql" and re.search(rb"(?im)^x-ratelimit-remaining:\s*0\s*$", head):
            until = None
        if method != "GET" and status in (
            "400",
            "401",
            "403",
            "404",
            "405",
            "409",
            "422",
        ):
            message = "GitHub refused request · HTTP " + status
            if status == "422" and path.endswith("/pulls") and data and data.get("draft"):
                message += " · " + scrub(stderr.decode(errors="replace"))
            error = Rejected(message)
            error.limited_until = until
            raise error
        detail = None
        if method == "GET":
            detail = diagnostic(gh, status) if gh else f"HTTP {status}"
            if reason:
                detail = scrub(f"{detail} · {reason}")
        if status and status.startswith("5"):
            raise ServerError("GitHub server error", diagnostic=detail)
        if status == "404":
            raise Missing("not found", diagnostic=detail)
        error = APIError(f"{method} request failed", diagnostic=detail)
        error.limited_until = until
        raise error
    try:
        return json.loads(body) if body.strip() else None
    except ValueError as exc:
        raise APIError("invalid provider response") from exc


def graphql(client, query, variables, timeout):
    result = client("graphql", "POST", {"query": query, "variables": variables}, timeout=timeout)
    if not isinstance(result, dict) or result.get("errors") or not isinstance(result.get("data"), dict):
        raise APIError("GraphQL request failed")
    return result["data"]


def repository_query(client, query, repo, repo_id, timeout, **variables):
    owner, name = repo.split("/")
    data = graphql(client, query, dict(owner=owner, name=name, **variables), timeout)
    row = data.get("repository")
    if not isinstance(row, dict) or row.get("databaseId") is None:
        raise APIError("Repository unavailable")
    if row["databaseId"] != repo_id:
        raise Failure("CONFLICT", message="Repository identity changed")
    return row


CLOSING = """query($owner:String!, $name:String!, $number:Int!, $after:String) {
  repository(owner:$owner, name:$name) {
    databaseId
    defaultBranchRef { name }
    pullRequest(number:$number) {
      closingIssuesReferences(first:100, after:$after) {
        totalCount
        pageInfo { hasNextPage endCursor }
        nodes { number repository { nameWithOwner databaseId } }
      }
    }
  }
}
"""


def closing_references(client, source):
    after = total = None
    found = set()
    try:
        for _ in range(3):
            repo = repository_query(client, CLOSING, source.repo, source.repo_id,
                                    GITHUB_TIMING["request"], number=int(source.number), after=after)
            default = repo["defaultBranchRef"]["name"]
            refs = repo["pullRequest"]["closingIssuesReferences"]
            if total is None:
                total = refs["totalCount"]
            for node in refs["nodes"]:
                name = node["repository"]["nameWithOwner"].lower()
                found.add(f"issue:{name}#{node['number']}")
            info = refs["pageInfo"]
            if not info["hasNextPage"]:
                break
            after = info["endCursor"]
            if not after:
                raise APIError("Missing cursor")
        complete = not info["hasNextPage"] and total == refs["totalCount"] == len(found)
        return dict(closing=sorted(found), closing_complete=complete, default_branch=default)
    except (APIError, Failure, KeyError, TypeError, AttributeError) as exc:
        # A rate limit must reach the poll, which backs the whole machine off.
        if getattr(exc, "limited_until", None):
            raise
        return dict(closing=None, closing_complete=False, default_branch=None)


ISSUES = """query($owner:String!, $name:String!, $after:String) {
  repository(owner:$owner, name:$name) {
    databaseId
    issues(states:OPEN, first:100, after:$after,
           orderBy:{field:CREATED_AT, direction:ASC}) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes { number title labels(first:20) { nodes { name } } }
    }
  }
}
"""


def issue_list(client, a):
    if not a.repo or not a.repo_id:
        raise Failure("CONFIG", message="Expected board repo and repo_id")
    deadline = time.monotonic() + GITHUB_TIMING["lease"]
    budget = a.params["budget"]
    rows = []
    after = first = total = None
    reason = ""
    for page in range(1, 11):
        remaining = deadline - time.monotonic()
        if remaining < Github.minimum:
            reason = "deadline"
            break
        try:
            repo = repository_query(client, ISSUES, a.repo, a.repo_id,
                                    min(remaining, GITHUB_TIMING["request"]), after=after)
            issues = repo["issues"]
            info = issues["pageInfo"]
            more = info["hasNextPage"]
            after = info["endCursor"]
            if more and not after:
                raise APIError("Missing cursor")
            batch = [dict(number=r["number"], title=r["title"],
                          labels=[label["name"] for label in r["labels"]["nodes"]])
                     for r in issues["nodes"]]
            total = issues["totalCount"]
        except (APIError, KeyError, TypeError):
            reason = f"GitHub error on page {page}"
            break
        if first is None:
            first = total
        for row in batch:
            budget -= len(json.dumps(row, ensure_ascii=False).encode())
            if budget < 0:
                reason = "read budget"
                break
            rows.append(row)
        if reason or not more:
            break
    else:
        reason = "stopped at 10 pages"
    if first is None:
        raise Failure("UNAVAILABLE", message=reason)
    if first != total or (not reason and len(rows) != total):
        reason = " · ".join(filter(None, (reason, "issues changed during the read")))
    result = dict(repo=a.repo, board=a.board, total=total, listed=len(rows),
                  complete=not reason, issues=rows, _first=first, _reason=reason)
    if reason:
        result["next"] = (f"gh issue list --repo {a.repo} --state open "
                          f"--limit {max(1, total)} --json number,title,labels")
    return result


MARKER_BUDGET = 1024
COLLABORATORS = ("OWNER", "MEMBER", "COLLABORATOR")
SIZE = 24
HOUR = 3600
MARK = re.compile(r"\n\n<!-- aos v=1 (\{[^\n]*\}) -->\Z")
TARGET = re.compile(r"(pr|issue):([\w.-]+/[\w.-]+)#([1-9]\d*)")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def identity(intent):
    return {
        key: intent[key]
        for key in (
            "project",
            "machine_id",
            "machine_name",
            "seat",
            "seat_alias",
            "operation",
            "subject",
            "rev",
            "target",
            "repo_id",
            "fingerprint",
        )
    }


def marker(intent):
    return (
        "\n\n<!-- aos v=1 "
        + json.dumps(identity(intent), sort_keys=True, separators=(",", ":")).replace(
            "--", "\\u002d\\u002d"
        )
        + " -->"
    )


def unpack(body):
    match = MARK.search(body)
    if match:
        try:
            stamp = json.loads(match[1])
            if all(
                isinstance(stamp.get(k), str)
                for k in (
                    "operation",
                    "seat_alias",
                    "project",
                    "machine_id",
                    "machine_name",
                )
            ):
                return body[: match.start()], stamp
        except (ValueError, RecursionError):
            pass
    return body, None


def matches(intent, comment, remote_id=""):
    key = remote_id or intent["remote_id"]
    content, stamp = unpack(comment["body"])
    return (
        stamp == identity(intent)
        and digest(content.encode()) == intent["fingerprint"]
        and comment["user"]["login"].lower() == intent["expected_author"].lower()
        and (not key or str(comment["id"]) == str(key))
    )


def own(action, author):
    return bool(author) and author.casefold() == action.account.casefold()


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def timestamp(value):
    if value:
        return datetime.fromisoformat(value).timestamp()


def exact(value):
    """True for a real time in the form that GitHub uses."""
    try:
        return isinstance(value, str) and iso(timestamp(value)) == value
    except (TypeError, ValueError, OverflowError, OSError):
        return False


def clock(response):
    """GitHub's time and our boot clock after it. Whole seconds and latency only make it earlier."""
    from aos.core.earlier import boot_clock

    try:
        date = parsedate_to_datetime(response.get("github_date") or "")
        return (date.timestamp(), boot_clock()) if date.tzinfo else None
    except (TypeError, ValueError, OverflowError):
        return None


def etag(value):
    return isinstance(value, str) and re.fullmatch(r'(?:W/)?"[!#-~]{1,128}"', value)


def poll_state(row):
    """Keep just the input to normalization and freshness, never the issue body."""
    state = {k: row[k] for k in (
        "id", "title", "updated_at", "state", "closed_at", "mergeable", "draft",
        "merged", "merged_at",
    ) if k in row}
    state["labels"] = [{"name": label["name"]} for label in row["labels"]]
    if "head" in row:
        state["user"] = {"login": (row.get("user") or {}).get("login")}
        for side in ("base", "head"):
            branch = row[side]
            state[side] = dict(ref=branch.get("ref"), sha=branch.get("sha"),
                               repo={"id": (branch.get("repo") or {}).get("id")})
    return state


def validator(path, data):
    # A corrupt entry or a different URL (including head or since) is a cache miss.
    signature = digest(json.dumps([path, data], sort_keys=True).encode())[:24]
    return dict(data, signature=signature)


def conditional(client, path, saved, fallback=()):
    headers = fallback
    if isinstance(saved, dict) and etag(saved.get("etag")):
        data = saved.copy()
        data.pop("signature", None)
        if validator(path, data) == saved:
            headers = ("If-None-Match: " + saved["etag"],)
    response = {}
    result = client(path, headers=headers, response=response)
    if result is None and headers and headers != fallback:
        return None, saved, clock(response)
    tag = response.get("etag")
    entry = dict(etag=tag) if result is not None and etag(tag) else {}
    return result, entry, clock(response)


def observation(resource, key, updated, kind, facts, body="", stamp=None, created=None):
    version = digest(json.dumps((updated, facts, body, stamp), sort_keys=True).encode())
    return Observation(resource, key, version, updated, kind, facts, body, stamp, created)


def normalize(source, resource, collection, row):
    if collection == "comments":
        body, stamp = unpack(row["body"] or "")
        user = row.get("user") or {}
        author = user.get("login", "unknown")
        if (row["body"] or "").startswith("<!-- aos:test-evidence v=1 "):
            from . import test_evidence

            facts = dict(author=user.get("login") or "", url=row.get("html_url") or "")
            try:
                records = test_evidence.parse(row["body"], source.repo, source.number)
                if len(records) > 72:
                    raise ValueError
                facts["records"] = records
            except (ValueError, OverflowError):
                facts["malformed"] = True
            return observation(resource, "comment:" + str(row["id"]), row["updated_at"],
                               "evidence", facts)
        bot = user.get("type") == "Bot" or author.lower() in {
            b.lower() for b in source.bots
        }
        collaborator = row.get("author_association") in COLLABORATORS
        facts = dict(
            author=author, bot=bot, collaborator=collaborator, remote_id=str(row["id"])
        )
        return observation(
            resource,
            "comment:" + str(row["id"]),
            row["updated_at"],
            "comment",
            facts,
            body,
            stamp,
            timestamp(row.get("created_at")),
        )
    if collection == "reviews":
        author = (row.get("user") or {}).get("login", "unknown")
        facts = dict(
            author=author,
            state=row["state"],
            url=row.get("html_url", ""),
            head=row.get("commit_id"),
        )
        # The same accounts are trusted for AOS markers in PR comments.
        if row["state"] == "COMMENTED" and (
            row.get("author_association") in COLLABORATORS
            or (source.account and source.account.casefold() == author.casefold())
        ):
            from aos.core import verdicts

            if mark := verdicts.stamped(row.get("body")):
                facts.update(state="CHANGES_REQUESTED", seat=mark[0])
        return observation(
            resource,
            "review:" + str(row["id"]),
            row.get("submitted_at") or "",
            "review",
            facts,
        )
    if collection == "statuses":
        return observation(
            resource, "status:" + str(row["id"]), row["updated_at"], "check",
            dict(type="status", name=row["context"], state=row["state"],
                 creator=(row.get("creator") or {}).get("login") or "",
                 description=row.get("description") or "",
                 head=row["sha"], url=row.get("target_url") or ""),
        )
    if collection == "checks":
        details = row.get("details_url") or ""
        match = re.search(r"/actions/runs/(\d+)/job/(\d+)", details)
        base = next(
            ((pr.get("base") or {}).get("sha") for pr in row.get("pull_requests") or ()
             if str(pr.get("number")) == str(source.number)), ""
        )
        return observation(
            resource,
            "check:" + str(row["id"]),
            row.get("completed_at") or row.get("started_at") or "",
            "check",
            dict(
                name=row["name"],
                state=row.get("conclusion") or row["status"],
                head=row.get("head_sha"),
                url=row.get("html_url") or details,
                app=(row.get("app") or {}).get("slug") or "",
                run=match[1] if match else "",
                job=match[2] if match else "",
                base=base or "",
            ),
        )
    facts = dict(
        title=row["title"],
        state=row["state"],
        closed_at=timestamp(row.get("closed_at")),
        labels=[x["name"] for x in row["labels"]],
    )
    if "head" in row:
        facts.update(
            author=(row.get("user") or {}).get("login"),
            head=row["head"]["sha"],
            target=row["base"]["ref"],
            branch=row["head"].get("ref"),
            head_repo=(row["head"].get("repo") or {}).get("id"),
            base_repo=(row["base"].get("repo") or {}).get("id"),
            base_sha=row["base"].get("sha"),
            behind_by=row.get("behind_by"),
            strict=row.get("strict"),
            mergeable=row["mergeable"],
            draft=row.get("draft", False),
            closing=row.get("closing"),
            closing_complete=row.get("closing_complete", False),
            default_branch=row.get("default_branch"),
            merged=bool(row.get("merged")),
            merged_at=timestamp(row.get("merged_at")),
        )
    return observation(resource, "state", row["updated_at"], "state", facts)


RESOURCES = frozenset({
    "issues", "pulls", "comments", "reviews", "commits", "branches",
    "compare", "protection", "merge", "labels", "events", "check-runs", "statuses",
})


UNCLEAR = 0
# GitHub marks a PR as merged some seconds before its list for the commit shows the train as merged.
SETTLE = 20


def settling(merged_at):
    """Seconds until GitHub's list for a commit shows what merged it. The limit covers a slow local clock."""
    return max(0, min(SETTLE, (merged_at or 0) + SETTLE - time.time()))


def containing(client, repo, number, head, target, merged_at):
    """The PR whose merge brought `head` into the target branch. None for a merge of its own, or UNCLEAR.

    GitHub merges the PR of a branch first. A second or more later it marks every PR whose head is in that branch.
    Two PRs that merged in the same second can name each other, so that order proves nothing.
    """
    merged = []
    for page in range(1, 6):
        rows = client(f"repos/{repo}/commits/{head}/pulls?per_page={SIZE}&page={page}")
        merged += [
            (timestamp(row["merged_at"]), row["number"]) for row in rows
            if row["number"] != number and row["merged_at"] and row["base"]["ref"] == target
            and timestamp(row["merged_at"]) <= merged_at
        ]
        if len(rows) < SIZE:
            break
    else:
        return UNCLEAR
    if not merged:
        return None
    merged.sort()
    if merged[0][0] == merged_at or len(merged) > 1 and merged[0][0] == merged[1][0]:
        return UNCLEAR
    return merged[0][1]


READY = """mutation($id:ID!) {
  markPullRequestReadyForReview(input:{pullRequestId:$id}) { pullRequest { id } }
}"""


def ready_result(row, head, label="ready"):
    observed = row["head"]["sha"]
    proof = f"{label} · head {head}"
    if observed != head:
        proof += f" · head moved to {observed}"
    return Outcome("confirmed", proof, observed_head=observed)


def ready(client, path, action, timeout):
    deadline = time.monotonic() + timeout
    head = action["head"]

    def remaining():
        left = deadline - time.monotonic()
        if left < Github.minimum:
            raise APIError("ready deadline")
        return left

    try:
        row = client(path, timeout=remaining())
        if action["resource"] != f"{action['repo_id']}/pr/{row['id']}":
            return Outcome("rejected", "PR identity changed")
        if row["state"] != "open":
            return Outcome("rejected", "PR " + row["state"])
        if row["draft"] is False:
            return ready_result(row, head, "already ready")
        if row["draft"] is not True:
            return Outcome("rejected", "Draft state unavailable")
        if row["head"]["sha"] != head:
            return Outcome("rejected", "head moved to " + row["head"]["sha"])
        node = row["node_id"]
        budget = remaining()
    except (APIError, KeyError, TypeError):
        return Outcome("absent", "Ready preflight unavailable")
    try:
        graphql(client, READY, dict(id=node), budget)
        observed = client(path, timeout=remaining())
        if observed["id"] == row["id"] and observed["draft"] is False:
            return ready_result(observed, head)
    except (APIError, KeyError, TypeError):
        pass
    return Outcome("uncertain", "Verify draft state")


class Github:
    render = staticmethod(render)
    capabilities = frozenset(("pr.comment", "issue.comment"))
    coverage = "Complete bounded scan with hourly replay, no server snapshot"
    minimum = 0.25
    absence = dict.fromkeys(
        capabilities,
        "Only pre-dispatch failures prove absence. Negative listings remain uncertain.",
    )

    def __init__(self, root, provider="github", slot="forge", client=api, *, settings=None):
        self.id, self.slot, self._client = provider, slot, client

    def client(self, path, *args, **kwargs):
        if not aos.trace or aos.trace.level != "trace":
            return self._client(path, *args, **kwargs)
        parts = path.partition("?")[0].strip("/").split("/")
        endpoint = "user" if parts == ["user"] else "repos/{owner}/{repo}"
        for part in parts[3:]:
            endpoint += "/" + (part if part in RESOURCES else "{id}")
        method = args[0] if args else kwargs.get("method", "GET")
        if method not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
            method = "other"
        return aos.trace.measure(self.slot, lambda: self._client(path, *args, **kwargs),
                                 method=method, endpoint=endpoint)

    def bounded(self, deadline):
        adapter = copy(self)

        def request(*args, **kwargs):
            remaining = deadline - time.monotonic() - 0.05
            if remaining < self.minimum:
                raise APIError("poll lease nearly expired")
            return client(*args, timeout=min(kwargs.pop("timeout", 8), remaining), **kwargs)

        if self._client is api and "client" not in vars(self):
            from .github_reads import Reads

            # Keep tracing around the bounded transport. Copies share one login.
            if not hasattr(self, "_reads"):
                self._reads = Reads()
            client = self._reads
            adapter._client = request
        else:
            client = self.client
            adapter.client = request
        return adapter

    def validate(self, payload):
        length = len(payload.decode())
        if length > 65536 - MARKER_BUDGET:
            raise ValueError(
                f"GitHub comment {length} characters, allowed {65536 - MARKER_BUDGET} before attribution"
            )

    def push(self, attempt, payload, timeout):
        intent = json.loads(attempt.intent)
        match = TARGET.fullmatch(intent["target"])
        if len(payload.decode() + marker(intent)) > 65536:
            return Outcome("rejected", "comment exceeds GitHub limit")
        if not match or not intent["account"]:
            return Outcome("absent", "missing destination or account")
        _, repo, number = match.groups()
        base = "repos/" + repo
        end = time.monotonic() + timeout

        def remaining():
            return max(0.001, end - time.monotonic())

        try:
            user = self.client("user", timeout=remaining())["login"]
            if user.lower() != intent["expected_author"].lower():
                return Outcome("absent", "account mismatch")
            if self.client(base, timeout=remaining())["id"] != intent["repo_id"]:
                return Outcome("absent", "repository mismatch")
            url = base + "/issues/" + number + "/comments"
            method = "POST"
            if key := intent["remote_id"]:
                method = "PATCH"
                url = base + "/issues/comments/" + key
                current = self.client(url, timeout=remaining())
                if (
                    not current["issue_url"].endswith("/issues/" + number)
                    or current["user"]["login"].casefold() != user.casefold()
                ):
                    return Outcome("rejected", "wrong edit destination")
        except APIError:
            return Outcome("absent", "preflight unavailable")
        if remaining() < self.minimum:
            return Outcome("absent", "preflight deadline")
        try:
            result = self.client(
                url,
                method,
                {"body": payload.decode() + marker(intent)},
                timeout=remaining(),
            )
            if matches(intent, result):
                return Outcome("confirmed", str(result["id"]))
        except APIError:
            pass
        return Outcome("uncertain", "verify remote comment")

    def inspect(self, attempt):
        try:
            return self._inspect(attempt)
        except APIError:
            return Outcome("uncertain", "inspection unavailable")

    def _inspect(self, attempt):
        intent = json.loads(attempt.intent)
        match = TARGET.fullmatch(intent["target"])
        if not match:
            return Outcome("uncertain", "missing destination")
        _, repo, number = match.groups()
        base = "repos/" + repo
        if self.client(base)["id"] != intent["repo_id"]:
            return Outcome("uncertain", "repository mismatch")
        if intent["remote_id"]:
            row = self.client(base + "/issues/comments/" + intent["remote_id"])
            if row["issue_url"].endswith("/issues/" + number) and matches(intent, row):
                return Outcome("confirmed", str(row["id"]))
            return Outcome("uncertain", "edited object differs")
        since = urlencode({"since": iso(attempt.started - 120)})
        matches_found = []
        for page in range(1, 6):
            rows = self.client(
                f"{base}/issues/{number}/comments?per_page=100&page={page}&{since}"
            )
            for row in rows:
                _, stamp = unpack(row["body"] or "")
                if (
                    stamp
                    and stamp.get("operation") == attempt.operation
                    and (row.get("user") or {}).get("login", "").casefold()
                    == intent["expected_author"].casefold()
                ):
                    matches_found.append(row)
            if len(rows) < 100:
                if len(matches_found) == 1 and matches(intent, matches_found[0]):
                    return Outcome("confirmed", str(matches_found[0]["id"]))
                break
        return Outcome("uncertain", "ambiguous or unsettled listing")

    def verify(self, source, resource, key):
        repo = "repos/" + source.repo
        try:
            row = self.client(repo + "/issues/comments/" + key.split(":")[1])
        except Missing:
            # A private repo also returns 404 when access is lost.
            if self.client(repo)["id"] != source.repo_id:
                raise APIError("repository identity changed")
            parent = self.client(repo + "/issues/" + str(source.number))
            if not parent or parent["number"] != source.number:
                raise APIError("parent inaccessible")
            return observation(resource, key, iso(time.time()), "deleted", {})
        if not row["issue_url"].endswith("/issues/" + str(source.number)):
            raise APIError("comment moved")
        return normalize(source, resource, "comments", row)

    def freshness(self, repo, state, cache, now):
        """Cache the reported base separately from the live tip returned by compare."""
        base, head = state["base"], state["head"]["sha"]
        if not base.get("sha") or state["state"] != "open":
            return state, {}
        ref = base["ref"]
        branch = quote(ref, safe="")
        if not isinstance(cache, dict) or cache.get("ref") != ref:
            cache = {}

        def recent(key):
            stamp = cache.get(key)
            return type(stamp) in (int, float) and 0 <= now - stamp < HOUR

        key = dict(ref=ref, head=head, reported_sha=base["sha"])
        if not recent("at") or any(cache.get(k) != v for k, v in key.items()):
            fresh = dict(key, at=now, base_sha=None, behind_by=None)
            try:
                result = self.client(f"{repo}/compare/{branch}...{head}?per_page=1")
                fresh.update(
                    base_sha=result["base_commit"]["sha"], behind_by=result["behind_by"]
                )
            except (APIError, KeyError, TypeError) as exc:
                if getattr(exc, "limited_until", None):
                    raise
                # A missing comparison is unknown, including on the next warm poll.
            cache = cache | fresh
        if cache.get("behind_by") and not recent("strict_at"):
            try:
                protection = self.client(
                    f"{repo}/branches/{branch}/protection/required_status_checks"
                )
                strict = protection["strict"]
            except (APIError, KeyError, TypeError) as exc:
                if getattr(exc, "limited_until", None):
                    raise
                strict = None
            cache = dict(cache, strict=strict, strict_at=now)
        return dict(
            state,
            base=dict(base, sha=cache.get("base_sha")),
            behind_by=cache.get("behind_by"),
            strict=cache.get("strict"),
        ), cache

    def train(self, source, facts):
        """The topic of the PR whose merge brought this head in, or ""."""
        query = (source.repo, int(source.number), facts["head"], facts["target"], facts["merged_at"])
        number = containing(self.client, *query)
        # A late list can also show another PR with this head before it shows the train.
        if not number and (wait := settling(facts["merged_at"])):
            time.sleep(wait)
            number = containing(self.client, *query)
        return source.topic.removesuffix(str(source.number)) + str(number) if number else ""

    def summaries(self, sources):
        from .github_summary import summaries
        return summaries(self.client, sources)

    def pull(self, source, cursor=None):
        now = time.time()
        cursor = cursor or {}

        def restart(reason, received=None):
            saved = {}
            if isinstance(cursor, dict) and cursor.get("source") == source.key:
                for field in ("through", "reconciled"):
                    value = cursor.get(field)
                    if type(value) in (int, float) and 0 <= value <= now:
                        saved[field] = value
            if saved:
                saved.update(source=source.key, page=1, full=True)
            return Page((), saved, "partial", now, reason, clock=received)

        if cursor and (
            not isinstance(cursor, dict)
            or cursor.get("source") != source.key
            or type(cursor.get("page")) != int
            or not 1 <= cursor["page"] <= 1000000
            or any(
                type(cursor.get(k, 0)) not in (float, int)
                or not 0 <= cursor.get(k, 0) <= now
                for k in ("upper", "through", "reconciled")
            )
            or (
                cursor["page"] > 1
                and not all(
                    k in cursor
                    for k in ("anchor", "upper", "head", "full", "collection")
                )
            )
        ):
            return restart("invalid cursor, restarting full scan")
        repo = "repos/" + source.repo
        full = cursor.get("full", now - cursor.get("reconciled", 0) >= HOUR)
        validators = cursor.get("validators")
        if not isinstance(validators, dict) or (full and "upper" not in cursor):
            validators = {}
        validators = validators.copy()
        checked = validators.get("checked")
        received = None
        if (validators.get("repo") != repo or type(checked) not in (float, int)
                or not 0 <= now - checked < HOUR):
            response = {}
            if self.client(repo, response=response)["id"] != source.repo_id:
                raise APIError("repository identity changed")
            received = clock(response)
            validators = dict(repo=repo, checked=now)
        prefix = source.topic.split(":")[0]
        path = repo + ("/pulls/" if prefix == "pr" else "/issues/") + str(source.number)
        headers = ()
        if "upper" in cursor and (
            not isinstance(cursor.get("resource"), str)
            or "head" not in cursor
            or not exact(cursor.get("modified"))
        ):
            return restart("invalid continuation")
        if "upper" in cursor and cursor.get("modified") and "state" not in validators:
            headers = (
                "If-Modified-Since: "
                + format_datetime(
                    datetime.fromisoformat(cursor["modified"]), usegmt=True
                ),
            )
        state, entry, server_clock = conditional(
            self.client, path, validators.pop("state", None), headers
        )
        if entry:
            if state is None:
                state = entry["state"]
                validators["state"] = entry
            else:
                validators["state"] = validator(path, dict(entry, state=poll_state(state)))
        received = server_clock or received
        if state is None and headers:
            state = {
                "id": cursor["resource"].split("/")[-1],
                "head": {"sha": cursor["head"]},
                "updated_at": cursor["modified"],
            }
        if prefix == "issue" and "pull_request" in state:
            raise APIError("use the pull request topic")
        resource = f"{source.repo_id}/{prefix}/{state['id']}"
        if cursor.get("resource", resource) != resource:
            return restart("resource changed")
        # Freeze one upper timestamp and one head through all bounded pages.
        upper = cursor.get("upper", now)
        since = 0 if full else max(0, cursor.get("through", 0) - 120)
        head = state.get("head", {}).get("sha")
        moved = cursor.get("head", head) != head
        if moved and cursor.get("collection") != "comments":
            cursor = dict(cursor, collection="reviews", page=1)
        collections = ["comments"] + (["reviews", "checks", "statuses"] if head else [])
        part = cursor.get("collection", "comments")
        page = cursor.get("page", 1)
        if part not in collections:
            return restart("invalid collection")
        paths = {
            "comments": repo + f"/issues/{source.number}/comments",
            "reviews": path + "/reviews",
            "statuses": repo + f"/commits/{head}/statuses",
            "checks": repo + f"/commits/{head}/check-runs",
        }

        def fetch(n, lower):
            nonlocal received
            params = dict(per_page=SIZE, page=n)
            if part == "comments" and lower:
                params["since"] = iso(lower)
            url = paths[part] + "?" + urlencode(params)
            key = part if n == 1 else f"{part}:{n}"
            result, entry, date = conditional(self.client, url, validators.pop(key, None))
            received = received or date
            if result is None and entry:
                validators[key] = entry
                return [], entry.get("anchor")
            rows = result["check_runs"] if part == "checks" else result
            anchor = None
            if len(rows) == SIZE:
                anchor = digest(json.dumps([(r["id"], r.get("updated_at")) for r in rows]).encode())
            # An anchor read must not acknowledge edits we have not imported.
            if n != page:
                return [], anchor
            if part == "statuses":
                rows = [dict(row, sha=head) for row in rows]
            items = [normalize(source, resource, part, r) for r in rows]
            if entry and all(i.updated <= iso(upper) for i in items):
                validators[key] = validator(url, dict(entry, anchor=anchor))
            return items, anchor

        if page > 1:
            _, previous = fetch(page - 1, since)
            if not previous or cursor.get("anchor") != previous:
                return restart("pages moved, restarting full scan", received)
        # Revalidate a short comments list at its previous URL. If it fills up,
        # paginate at the normal overlap so older readers can resume the scan.
        lower = since
        if part == "comments" and page == 1 and not full and part in validators:
            saved = validators.get("since")
            if type(saved) in (int, float) and 0 <= saved <= since:
                lower = saved
        items, anchor = fetch(page, lower)
        if lower != since and anchor:
            lower = since
            items, anchor = fetch(page, lower)
        if part == "comments":
            validators["since"] = lower
        items.sort(key=lambda item: (item.updated, item.object, item.version))
        items = [i for i in items if i.updated <= iso(upper)
                 and (lower == since or i.updated >= iso(since))]
        freshness = cursor.get("freshness", {})
        closing = cursor.get("closing")
        if not isinstance(closing, dict) or not isinstance(closing.get("data"), dict):
            closing = {}
        if (
            (moved or (part == "comments" and page == 1))
            and "title" in state
            and (moved or state["updated_at"] <= iso(upper))
        ):
            if head:
                state, freshness = self.freshness(repo, state, freshness, now)
                key = [state["updated_at"], head, state["base"]["ref"]]
                if closing.get("key") != key or "closing" not in closing["data"]:
                    closing = dict(key=key, data=closing_references(self.client, source))
                state = dict(state, **closing["data"])
            items.insert(0, normalize(source, resource, "state", state))
        next_cursor = dict(
            source=source.key,
            resource=resource,
            page=1,
            through=cursor.get("through", 0),
            reconciled=cursor.get("reconciled", 0),
        )
        # A baseline travels with this scan only. Older readers safely drop it.
        if before := cursor.get("before"):
            next_cursor["before"] = before
        if closing and closing["data"].get("closing") is not None:
            next_cursor["closing"] = closing
        if freshness:
            next_cursor["freshness"] = freshness
        # Leave room for the continuation and the first-scan clock in saved_cursor.
        if len(json.dumps(next_cursor)) > 7000:
            next_cursor.pop("closing", None)
        available = 7000 - len(json.dumps(next_cursor))
        if len(json.dumps(validators)) > available:
            validators.pop("state", None)
        if len(json.dumps(validators)) <= available:
            next_cursor["validators"] = validators
        if anchor or part != collections[-1]:
            next_cursor.update(
                upper=upper,
                head=head,
                modified=state["updated_at"],
                full=full,
                collection=part if anchor else collections[collections.index(part) + 1],
            )
            if anchor:
                next_cursor.update(page=page + 1, anchor=anchor)
            return Page(tuple(items), next_cursor, "scanning", now, clock=received)
        if before:
            next_cursor["summary"] = next_cursor.pop("before")
        next_cursor.update(
            through=upper, reconciled=upper if full else next_cursor["reconciled"]
        )
        return Page(
            tuple(items),
            next_cursor,
            "complete",
            now,
            reconcile=(resource, upper) if full else None,
            clock=received,
        )

    actions = frozenset(
        (
            "pr merge",
            "pr create",
            "pr ready",
            "pr review",
            "pr approve",
            "pr request-changes",
            "pr tests publish",
            "issue triage",
        )
    )

    def action_client(self, account, selected):
        return partial(self.client, account=account) if selected else self.client

    def repository(self, a, client):
        base = "repos/" + a.repo
        if not a.repo or not a.repo_id:
            raise Failure("CONFIG", message="Expected board repo and repo_id")
        if client(base)["id"] != a.repo_id:
            raise Failure("CONFLICT", message="Repository identity changed")
        return base

    def preflight(self, client, deadline):
        def read(path):
            for attempt in range(2):
                remaining = deadline - time.monotonic()
                if remaining < self.minimum:
                    raise APIError("preflight deadline")
                try:
                    result = client(
                        path, timeout=min(GITHUB_TIMING["request"], remaining)
                    )
                    if time.monotonic() >= deadline:
                        raise APIError("preflight deadline")
                    return result
                except ServerError:
                    if attempt:
                        raise

        return read

    def review_form(self, action, author):
        """Say how a change request will be published. GitHub refuses one from the PR author."""
        if action.kind != "pr request-changes":
            return []
        if not author:
            return [f"PR author unknown · if {action.account} opened the PR, this publishes a review comment "
                    "that GitHub does not enforce · otherwise a native change request"]
        if own(action, author):
            return [f"Will publish a review comment, because {action.account} opened the PR · "
                    "AOS records changes_requested · GitHub does not enforce it"]
        return ["Will publish a native change request"]

    def check_approval(self, action, author):
        if own(action, author):
            number = action.topic.split("#")[-1]
            raise Failure(
                "REJECTED",
                message="GitHub does not accept approval from the PR author. "
                "Use aos pr review --approve-comment for a comment sign-off.",
                next=f'aos pr review {number} --head {action.head or "<sha>"} --approve-comment --body "<evidence>"',
            )

    def candidate(self, a, *, deadline=None):
        try:
            client = self.action_client(a.account, a.role_account)
            if a.kind == "pr merge":
                if deadline is None:
                    deadline = time.monotonic() + GITHUB_TIMING["lease"]
                client = self.preflight(client, deadline)
            base = self.repository(a, client)
            if (
                not a.account
                or client("user")["login"].casefold() != a.account.casefold()
            ):
                if a.role_account:
                    raise Unsent("GitHub account mismatch")
                raise Failure(
                    "UNAVAILABLE", message="GitHub account unavailable. Nothing queued."
                )
            if a.kind == "pr create":
                ref = a.params["branch"]
                response = {}
                head = client(base + "/commits/" + quote(ref, safe=""), response=response)["sha"]
                return dict(
                    resource=f"{a.repo_id}/create/{ref}",
                    head=head,
                    target=a.params["base"],
                    params=dict(a.params, github_date=response.get("github_date")),
                )
            kind = "issue" if a.kind.startswith("issue ") else "pr"
            number = a.topic.split("#")[-1]
            manual = a.kind == "pr tests publish" and a.params.get("mode") != "verified"
            response = {}
            path = base + ("/issues/" if kind == "issue" else "/pulls/") + number
            row = client(path, response=response) if manual else client(path)
            if a.kind == "pr approve":
                self.check_approval(a, (row.get("user") or {}).get("login"))
            if kind == "issue" and "pull_request" in row:
                raise Failure("USAGE", message="Use a PR address")
            head = row.get("head", {}).get("sha", "")
            if kind == "pr" and not re.fullmatch("[a-f0-9]{40}", head):
                raise Failure(
                    "UNSUPPORTED", message="Expected a complete GitHub head SHA"
                )
            result = dict(
                resource=f"{a.repo_id}/{kind}/{row['id']}",
                head=head,
                target=row.get("base", {}).get("ref", ""),
            )
            if manual:
                result["params"] = dict(a.params, github_date=response.get("github_date"))
            if a.kind == "pr request-changes" and own(a, (row.get("user") or {}).get("login")):
                result["params"] = dict(a.params, as_comment=True)
            return result
        except Unsent as exc:
            raise Failure(
                "UNAVAILABLE",
                message=f"GitHub login {a.account} unavailable for this role. Nothing queued.",
            ) from exc
        except APIError as exc:
            raise Failure(
                "UNAVAILABLE",
                message=f"GitHub unavailable. {a.kind} was not submitted. Nothing queued.",
            ) from exc

    def test_details(self, repo, head, checks):
        client = self.bounded(time.monotonic() + 8).client
        events = {}
        jobs = 0
        lines = []
        for data in checks:
            run, job = data.get("run"), data.get("job")
            label = f"{data['name']} · {data['state']}"
            if not run or not job:
                if data.get("url"):
                    lines.append(f"{label} · {data['url']}")
                continue
            fallback = f"gh run view {run} --repo {repo}"
            if jobs >= 5:
                lines.append(f"{label} · details unavailable · {fallback} --log-failed")
                continue
            jobs += 1
            try:
                row = client(f"repos/{repo}/actions/jobs/{job}")
                if row["head_sha"] != head:
                    lines.append(f"{label} · job is for another head {row['head_sha']}")
                    continue
                if str(row["run_id"]) != run:
                    raise APIError("run changed")
                attempt = row["run_attempt"]
                url = row.get("html_url") or data.get("url")
                steps = [s["name"] for s in row["steps"] if s.get("conclusion") == "failure"]
            except (APIError, KeyError, TypeError):
                lines.append(f"{label} · details unavailable · {fallback} --log-failed")
                continue
            if run not in events:
                try:
                    events[run] = client(f"repos/{repo}/actions/runs/{run}")["event"]
                except (APIError, KeyError, TypeError):
                    events[run] = None
            event = events[run]
            coverage = "coverage unknown"
            if event == "pull_request":
                coverage = "covers head merged into base " + (data.get("base") or "unknown")
            elif event in ("push", "workflow_dispatch", "schedule"):
                coverage = "covers head only"
            elif event is None:
                coverage += " · details unavailable"
            lines.append(f"{label} · attempt {attempt} · {coverage}")
            if url:
                lines.append(f"  run {url}")
            lines.extend(f"  failed step · {step}" for step in steps)
            lines.append(f"  log · {fallback} --job {job} --log-failed")
        return lines

    def read(self, a):
        try:
            client = self.action_client(a.account, a.role_account)
            if a.kind == "issue list":
                return issue_list(client, a)
            base = self.repository(a, client)
            n = a.topic.split("#")[-1]
            if a.kind == "issue view":
                row = client(base + "/issues/" + n)
                if "pull_request" in row:
                    raise Failure("USAGE", message="Use a PR address")
                comments = []
                more = False
                if row.get("comments", 0):
                    rows = client(
                        base + f"/issues/{n}/comments?per_page={SIZE + 1}&page=1"
                    )
                    more = max(len(rows), row["comments"]) > SIZE
                    for entry in rows[:SIZE]:
                        body = unpack(entry.get("body") or "")[0]
                        more |= len(body) > 2048
                        comments.append(
                            dict(
                                author=(entry.get("user") or {}).get(
                                    "login", "unknown"
                                ),
                                body=body[:2048],
                                url=entry.get("html_url", ""),
                            )
                        )
                result = normalize(None, "", "state", row).facts
                result.update(body=row.get("body"), comments=comments)
                if more:
                    result["more"] = (
                        f"Read full discussion: gh issue view {n} --repo {a.repo} --comments"
                    )
                return result
            from .diff import render

            path = base + f"/pulls/{n}"
            deadline = time.monotonic() + 8
            bounded = self.bounded(deadline).action_client(a.account, a.role_account)
            pr = bounded(path)

            def pages():
                # Reserve time for the final identity check.
                read = self.bounded(deadline - 1).action_client(a.account, a.role_account)
                for page in range(1, 31):
                    try:
                        rows = read(f"{path}/files?per_page=100&page={page}")
                    except APIError:
                        expired = deadline - 1 - time.monotonic() <= self.minimum + 0.05
                        reason = "read deadline" if expired else "GitHub error"
                        yield [], f"{reason} on page {page}"
                        return
                    yield rows, ""

            output = render(a, pr, pages())
            final = bounded(path)
            if any(pr[key]["sha"] != final[key]["sha"] for key in ("head", "base")):
                raise Failure(
                    "CONFLICT",
                    message=f"Head or base moved during the read · head {pr['head']['sha']} → {final['head']['sha']}"
                            f" · base {pr['base']['sha']} → {final['base']['sha']}. Run aos pr diff {n} again.",
                )
            return output
        except Unsent as exc:
            raise Failure(
                "UNAVAILABLE",
                message=f"GitHub login {a.account} unavailable for this role. Nothing queued.",
            ) from exc
        except APIError as exc:
            raise Failure("UNAVAILABLE", message="GitHub unavailable") from exc

    def review_active(self, action, detail, deadline):
        """Recheck the exact review outside the dispatch transaction."""
        client = self.action_client(action.account, action.role_account)
        number = action.topic.split("#")[-1]
        path = f"repos/{action.repo}/pulls/{number}/reviews/{detail['review_id']}"
        try:
            row = self.preflight(client, deadline)(path)
            expected = "APPROVED" if action.verdict == "approved" else "COMMENTED"
            return row["state"] == expected and row["commit_id"] == action.head
        except (APIError, KeyError, TypeError) as exc:
            raise Failure(
                "UNAVAILABLE",
                message="Cannot verify previous review. Nothing submitted.",
            ) from exc

    def issue_state(self, source, deadline, repositories):
        client = self.bounded(deadline).client
        base = "repos/" + source.repo
        try:
            if base not in repositories:
                repositories[base] = None
                repositories[base] = client(base)["id"]
            if repositories[base] == source.repo_id:
                row = client(f"{base}/issues/{source.number}")
                if "pull_request" not in row and row["state"] in ("open", "closed"):
                    return row["state"], timestamp(row.get("closed_at"))
        except (APIError, KeyError, TypeError):
            pass
        return "unknown", None

    def execute(self, attempt, timeout):
        a = json.loads(attempt.intent)
        client = self.action_client(a.get("account"), a.get("role_account"))
        base = "repos/" + a["repo"]
        n = a["topic"].split("#")[-1]
        kind, p = a["kind"], a["params"]
        head = a["head"]
        method = "POST"
        if kind == "pr ready":
            return ready(client, base + f"/pulls/{n}", a, timeout)
        if kind == "pr merge":
            path = base + f"/pulls/{n}/merge"
            method = "PUT"
            body = dict(sha=head, merge_method=p["method"])
        elif kind == "pr create":
            path = base + "/pulls"
            body = dict(
                title=p["title"], base=p["base"], head=p["branch"], body=p["body"]
            )
            if p.get("draft"):
                body["draft"] = True
        elif kind == "issue triage":
            path = base + f"/issues/{n}/labels"
            body = dict(labels=p["labels"])
        elif kind == "pr tests publish":
            if p.get("mode") == "verified":
                from .publication import publish
                return publish(EvidenceForge(client, a, timeout), a)
            path = base + "/statuses/" + head
            body = dict(
                state=p["state"], context=p["context"], description=p["description"]
            )
        else:
            path = base + f"/pulls/{n}/reviews"
            body = dict(
                commit_id=head,
                body=p["body"],
                event={
                    "pr review": "COMMENT",
                    "pr approve": "APPROVE",
                    "pr request-changes": "COMMENT" if p.get("as_comment") else "REQUEST_CHANGES",
                }[kind],
            )
        deadline = time.monotonic() + timeout
        try:
            row = client(path, method, body, timeout=timeout)
        except Unsent:
            return Outcome("rejected", "GitHub account unavailable")
        except Rejected as exc:
            return Outcome("rejected", str(exc))
        except APIError:
            return Outcome("uncertain", "GitHub response lost")
        if kind == "pr create":
            return Outcome("confirmed", f"pr:{a['repo']}#{row['number']}", head=row["head"]["sha"])
        if kind == "pr merge":
            if not row.get("merged"):
                return Outcome("rejected", "GitHub refused the merge")
            target = "unknown"
            if deadline - time.monotonic() > 0.25:
                try:
                    target = client(
                        base + f"/pulls/{n}",
                        timeout=max(0.01, deadline - time.monotonic() - 0.1),
                    )["base"]["ref"]
                except APIError:
                    pass
            return Outcome(
                "confirmed",
                f"commit {row['sha']} · observed target {target}",
                observed_target=target,
            )
        if kind == "issue triage":
            return Outcome("confirmed", ", ".join(r["name"] for r in row))
        return Outcome(
            "confirmed",
            row.get("state", "sent") + " · " + str(row["id"]),
            url=row.get("html_url", ""),
            review_id=row["id"] if kind != "pr tests publish" else None,
        )

    def inspect_action(self, attempt):
        from aos.core import claims, sync

        a = json.loads(attempt.intent)
        client = self.action_client(a.get("account"), a.get("role_account"))
        kind, params, head = a["kind"], a["params"], a["head"]
        base = "repos/" + a["repo"]
        number = a["topic"].split("#")[-1]
        unknown = Outcome("uncertain", "No matching GitHub evidence")

        if kind == "pr tests publish" and params.get("mode") == "verified":
            from .publication import publish
            return publish(EvidenceForge(client, a, GITHUB_TIMING["request"]), a, inspect=True)

        # Legacy attempts omit the key. New attempts record null if the Date header was missing.
        since = None
        if "github_date" in params:
            try:
                since = parsedate_to_datetime(params["github_date"] or "")
                if since.tzinfo is None:
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                return Outcome("uncertain", "No usable GitHub time was saved. Check the result by hand")

        def fresh(row):
            if since is None:
                return True
            try:
                # GitHub gives whole seconds, and the write often follows the read in the same one.
                return datetime.fromisoformat(row["created_at"]) >= since
            except (KeyError, TypeError, ValueError, OverflowError):
                return False

        def authored(row, field="user"):
            return (row.get(field) or {}).get("login", "").casefold() == a[
                "account"
            ].casefold()

        try:
            if client(base)["id"] != a["repo_id"]:
                return Outcome("uncertain", "Repository changed")
            if kind == "pr ready":
                row = client(base + "/pulls/" + number)
                if a["resource"] != f"{a['repo_id']}/pr/{row['id']}":
                    return unknown
                if row["draft"] is False:
                    return ready_result(row, head)
                return Outcome("absent", "still draft", True) if row["draft"] is True else unknown
            if kind == "pr create":
                query = urlencode(
                    dict(
                        head=a["repo"].split("/")[0] + ":" + params["branch"],
                        state="all",
                        per_page=100,
                    )
                )
                rows = client(base + "/pulls?" + query)
                matches = [
                    row
                    for row in rows
                    if authored(row) and fresh(row)
                    and row["head"]["sha"] == head
                    and row["base"]["ref"] == params["base"]
                    and row["title"] == params["title"]
                    and (row.get("body") or "") == params["body"]
                ]
                if len(matches) == 1:
                    return Outcome(
                        "confirmed", f"pr:{a['repo']}#{matches[0]['number']}", head=head
                    )
                return unknown
            if kind == "issue triage":
                row = client(base + "/issues/" + number)
                if a["resource"] != f"{a['repo_id']}/issue/{row['id']}":
                    return unknown
                names = {item["name"] for item in row["labels"]}
                if names.issuperset(params["labels"]):
                    return Outcome("confirmed", ", ".join(params["labels"]))
                return unknown
            if kind == "pr tests publish":
                rows = client(base + f"/commits/{head}/statuses?per_page=100")
                matches = [
                    row for row in rows
                    if authored(row, "creator") and fresh(row)
                    and all(row[k] == params[k] for k in ("state", "context", "description"))
                ]
                if matches:
                    row = matches[0]
                    return Outcome("confirmed", f"{row['state']} · {row['id']}")
                return unknown
            if kind == "pr merge":
                row = client(base + "/pulls/" + number)
                if a["resource"] != f"{a['repo_id']}/pr/{row['id']}":
                    return unknown
                if row["merged"] and row["head"]["sha"] == head:
                    if not row.get("merge_commit_sha"):
                        return unknown
                    train = containing(client, a["repo"], int(number), head, row["base"]["ref"],
                                       timestamp(row["merged_at"]))
                    if train is None and settling(timestamp(row["merged_at"])):
                        return Outcome("uncertain", "Merged seconds ago. GitHub may not show yet which PR merged this head")
                    if train == UNCLEAR:
                        return Outcome("uncertain", "GitHub does not show clearly which PR merged this head")
                    if train:
                        # Another PR brought this head in. The seat's request did nothing.
                        return Outcome(
                            "absent", f"merged through #{train}, not by this attempt", True,
                            train=a["topic"].removesuffix(number) + str(train),
                        )
                    return Outcome(
                        "confirmed",
                        f"commit {row['merge_commit_sha']} · observed target {row['base']['ref']}",
                        observed_target=row["base"]["ref"],
                    )
                if sync.expired(attempt) and claims.gone(attempt.sender):
                    if row["merged"]:
                        return Outcome("absent", "PR merged at another head", True)
                    if row["state"] in ("open", "closed"):
                        return Outcome("absent", f"PR {row['state']}, unmerged", True)
                return unknown
            verdict = {
                "pr review": "COMMENTED",
                "pr approve": "APPROVED",
                "pr request-changes": "COMMENTED" if params.get("as_comment") else "CHANGES_REQUESTED",
            }[kind]
            for page in range(1, 11):
                rows = client(base + f"/pulls/{number}/reviews?per_page=100&page={page}")
                for row in rows:
                    # The stored body contains the operation. Attempts before v0.10.2 can lack it.
                    if (
                        row["commit_id"] == head
                        and authored(row)
                        and (row.get("body") or "") == params["body"]
                        and row["state"] == verdict
                    ):
                        return Outcome(
                            "confirmed",
                            f"{row['state']} · {row['id']}",
                            url=row.get("html_url", ""),
                            review_id=row["id"],
                        )
                if len(rows) < 100:
                    break
            return unknown
        except (APIError, KeyError, TypeError):
            return unknown


class EvidenceForge:
    def __init__(self, client, action, timeout):
        self.client, self.action = client, action
        self.deadline = time.monotonic() + timeout
        self.base = "repos/" + action["repo"]
        self.number = action["topic"].split("#")[-1]
        self.path = f"/issues/{self.number}/comments"

    def call(self, path, *args):
        from .publication import Refused, Unavailable
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise Unavailable("publication timeout")
        try:
            return self.client(self.base + path, *args, timeout=remaining)
        except (Rejected, Unsent) as exc:
            if args:
                raise Refused(str(exc))
            raise Unavailable("read failed")
        except APIError:
            raise Unavailable("GitHub response lost")

    def identity(self):
        if self.call("")["id"] != self.action["repo_id"]:
            raise ValueError("Repository changed")

    def head(self):
        pr = self.call("/pulls/" + self.number)
        if pr["state"] != "open":
            raise ValueError("PR " + pr["state"])
        return pr["head"]["sha"]

    def pages(self, path, limit, name):
        from .publication import Unavailable
        for page in range(1, limit + 1):
            try:
                rows = self.call(f"{path}?per_page=100&page={page}")
            except Unavailable:
                raise Unavailable(name + " unavailable")
            if not isinstance(rows, list):
                break
            yield from rows
            if len(rows) < 100:
                return
        raise Unavailable(name + " unavailable")

    def comments(self):
        return self.pages(self.path, 10, "comments")

    def statuses(self):
        return self.pages("/commits/" + self.action["head"] + "/statuses", 3, "statuses")

    def save(self, item, body):
        if item:
            return self.call(f"/issues/comments/{item['id']}", "PATCH", dict(body=body))
        return self.call(self.path, "POST", dict(body=body))

    def post(self, status):
        self.call("/statuses/" + self.action["head"], "POST", status)
