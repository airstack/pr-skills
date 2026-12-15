"""Private API 1 projection for one isolated Codex session. No transcript parsing."""

from contextlib import contextmanager
import json
import os
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID

from planning import require

TOKENS = (
    "input_uncached",
    "cache_read",
    "cache_creation",
    "output",
    "reasoning_output",
    "total",
)


class RouteMismatch(ValueError):
    """A confirmed route change stops future launches for this provider."""


def usage(call, start, end, model):
    cursor = "0"
    seen = set()
    sessions = []
    rows = []
    cache = None
    while True:
        require(cursor and cursor not in seen and len(seen) < 100, "invalid activity cursor")
        seen.add(cursor)
        page = call("activity", "--since", cursor, "--limit", "100")
        cache = cache or page["cache_id"]
        require(
            page["api_version"] == 1 and cache and cache == page["cache_id"],
            "wrong companion scope",
        )
        require(
            page["status"] == "fresh" and not page["last_attempt_failed"],
            "incomplete collection",
        )
        require(
            set(page["sources"]) == {"cx"} and not page["coverage"]["missing_sources"],
            "unexpected sources",
        )
        source = page["sources"]["cx"]
        counts = source["counts"]
        require(
            source["status"] == "fresh" and counts["discovered"] == counts["imported"] == 1,
            "ambiguous sample",
        )
        require(
            not any(counts.get(k) for k in ("partial_tail", "missing_usage", "deferred")),
            "incomplete sample",
        )
        for event in page["records"]:
            item = event["value"]
            require(
                event["op"] == "upsert" and item["harness"] == "codex" and item["source"] == "cx",
                "unexpected record",
            )
            if event["kind"] == "session":
                require(not item["partial"], "truncated session")
                sessions.append(item["session"])
            else:
                require(
                    event["kind"] == "usage" and item["grain"] == "counter_delta",
                    "unexpected grain",
                )
                require(type(item["at"]) in (int, float) and start <= item["at"] < end, "missing or invalid timing")
                if (item["provider"] and item["provider"] != "openai") or (item["model"] and item["model"] != model):
                    raise RouteMismatch("unexpected Codex route")
                require(item["provider"] and item["model"], "missing route evidence")
                rows.append(item)
        if page["has_more"] is False:
            break
        require(page["has_more"] is True, "invalid page")
        cursor = page["next_cursor"]
    require(
        len(sessions) == 1 and rows and all(r["session"] == sessions[0] for r in rows),
        "missing or mixed usage",
    )
    result = {
        "provider": "openai",
        "model": model,
        "effort": None,
        "counter_deltas": len(rows),
    }
    for field in TOKENS:
        values = [r[field] for r in rows]
        require(
            all(v is None or type(v) is int and v >= 0 for v in values),
            "invalid token count",
        )
        result[field] = None if None in values else sum(values)
    return result


def collect(cli, repo, sessions, native, start, end, model):
    """Only for a fresh, closed sample tree supplied by the host."""
    require(str(UUID(native)) == native, "invalid session identity")
    files = list(sessions.rglob("*.jsonl"))
    require(
        len(files) == 1
        and files[0].name.endswith("-" + native + ".jsonl")
        and files[0].resolve() == files[0]
        and files[0].is_file(),
        "unexpected transcript",
    )
    with client(cli, repo, sessions) as call:
        require(call("collect")["status"] == "collected", "collection failed")
        return usage(call, start, end, model)


def preflight(cli, repo):
    with tempfile.TemporaryDirectory(prefix="bench-empty-") as tmp:
        with client(cli, repo, Path(tmp).resolve()) as call:
            check_capabilities(call("capabilities"))


def check_capabilities(info):
    require(
        info["api_version"] == 1
        and 1 in info["api_majors"]
        and info["status"] == "available"
        and {"collect", "activity"} <= set(info["commands"])
        and len(info["sources"]) == 1
        and info["sources"][0]["adapter"] == "codex"
        and info["sources"][0]["grain"] == "counter_delta",
        "incompatible companion",
    )


@contextmanager
def client(cli, repo, sessions):
    with tempfile.TemporaryDirectory(prefix="bench-metrics-") as tmp:
        private = Path(tmp).resolve()
        config = private / "config.json"
        config.write_text(
            json.dumps(
                dict(
                    config_version=1,
                    repo_id="benchmark",
                    machine="fixture",
                    repo=str(repo.resolve()),
                    cache=str(private / "usage.sqlite"),
                    sources=[dict(id="cx", adapter="codex", roots=[str(sessions)])],
                )
            )
        )
        config.chmod(0o600)

        def call(*args):
            output = subprocess.run(
                # --operator-config: this private single-file config. --config names a repository
                # registration and would read the machine registry (pr-telemetry fleet registration).
                [cli, "--operator-config", config, *args],
                cwd=private,
                env=dict(HOME=str(private), PATH=os.defpath, PYTHONDONTWRITEBYTECODE="1"),
                capture_output=True,
                timeout=120,
                check=True,
            )
            return json.loads(output.stdout)

        yield call
