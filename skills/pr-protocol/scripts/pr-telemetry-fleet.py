"""pr-telemetry-fleet.py — the fleet adapter for pr-telemetry (#165).

The only pr-skills file pr-telemetry runs. It translates this repository's fleet state into a versioned API and
promises that API across pr-skills releases; the files and modules behind it can change freely. Spec:
pr-telemetry docs/specs/2026-12-15-fleet-registration.md, "Fleet adapter API 1".

  status --api 1 [--ended-after UNIX]
  events --api 1 --after SEQ --limit N --max-bytes B

Read only: it writes and creates nothing, takes no pr-skills lock, runs no Git and uses no network. Settings come
from the settings files only: every AOS_* environment variable is dropped first. One JSON object goes to stdout.
Exit 0: the result. Exit 1: {"api": null, "error": "unsupported_api" | "bad_arguments"}. Exit 2:
{"api": N, "error": "pending_migration" | "invalid_state" | "state_unreadable" | "row_too_large" | "internal_error"}.
"""

import sys

sys.dont_write_bytecode = True

import argparse  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import os  # noqa: E402
from pathlib import Path  # noqa: E402

SUPPORTED = (1,)
MAX_LIMIT = 256
HERE = Path(__file__).resolve().parent


class Stop(Exception):
    def __init__(self, code, error, **extra):
        super().__init__(error)
        self.code, self.error, self.extra = code, error, extra


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Stop(1, "bad_arguments")


def dump(obj):
    return json.dumps(obj, separators=(",", ":"))


def iso_ts(value):
    """Unix seconds, or None when the value does not parse. A naive time is UTC."""
    from datetime import datetime, timezone

    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)).timestamp()


def text(value):
    return value if isinstance(value, str) and value else None


def string(value):
    """A required string field. Anything else is invalid state."""
    if not isinstance(value, str):
        raise TypeError
    return value


def declared(value):
    """`model` and `effort` record `-` when nothing was declared."""
    return None if value == "-" else text(value)


def integer(value):
    return value if type(value) is int else None


# ── API 1 ─────────────────────────────────────────────────────────────────────


def worktrees(primary):
    """Every checkout root that still exists, primary first, read from Git's files without running Git."""
    dot = primary / ".git"
    if dot.is_dir():
        gitdir = dot
    else:
        line = dot.read_text(encoding="utf-8").strip()
        gitdir = (primary / line.removeprefix("gitdir:").strip()).resolve()
    found = []
    for entry in sorted((gitdir / "worktrees").glob("*/gitdir")):
        try:
            # Relative when Git writes worktree.useRelativePaths; relative to the entry's own directory.
            root = (entry.parent / entry.read_text(encoding="utf-8").strip()).resolve().parent
        except OSError:
            continue
        if root.is_dir() and root != primary:
            found.append(str(root))
    return [str(primary), *found]


def execution_v1(run):
    return {
        "id": run["id"],
        "alias": text(run.get("alias")),
        "harness": text(run.get("harness")),
        "model": declared(run.get("model")),
        "effort": declared(run.get("effort")),
        "skills_version": text(run.get("version")),
        "repository": text(run.get("repository")),
        "worktree": text(run.get("worktree")),
        "native": {
            "session": text(run.get("session")),
            "codex_thread": text(run.get("codexThread")),
            "subagent": text(run.get("subagent")),
        },
        "t3": {
            "thread": text(run.get("thread")),
            "environment": text(run.get("environment")),
            "project": text(run.get("project")),
        },
        "started": text(run.get("started")),
        "ended": text(run.get("ended")),
        "end_reason": text(run.get("reason")),
    }


def seat_v1(seat, runs):
    scope = seat.get("scope") or {}
    return {
        "id": seat["id"],
        "parent": text(seat.get("parent")),
        "skill": seat["skill"],
        "mode": string(seat["mode"]),
        "status": string(seat["status"]),
        "lane": text(seat.get("lane")),
        "created": text(seat.get("created")),
        "scope": {k: integer(scope.get(k)) for k in ("pr", "issue", "board")},
        "prs": [n for n in seat.get("prs") or [] if type(n) is int],
        "issues": [n for n in seat.get("issues") or [] if type(n) is int],
        "executions": runs,
    }


def status_v1(args, aos_env, aos_state):
    here = Path.cwd()
    cfg = aos_env.config(here)
    primary = aos_env.primary_root(here)
    current = aos_env.checkout_root(here)
    if primary is None or current is None:
        raise Stop(2, "state_unreadable")
    file = aos_state.path()
    result = {
        "api": 1,
        "mode": aos_env.telemetry_mode(here, cfg),
        "machine": cfg.get("AOS_MACHINE_ALIAS") or None,
        "pins": {"fleet": cfg.get("AOS_FLEET_ID") or None, "repository": cfg.get("AOS_REPOSITORY") or None},
        "checkout": {"current": str(current), "primary": str(primary), "worktrees": worktrees(primary)},
        "fleet": None,
        "outbox": file.with_name("events.sqlite").is_file(),
        "seats": [],
    }
    if not file.exists():
        return result
    try:
        data = json.loads(file.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Stop(2, "state_unreadable") from None
    if not isinstance(data, dict) or data.get("schema") != 1:
        raise Stop(2, "invalid_state")
    if data.get("pending"):
        raise Stop(2, "pending_migration")
    fleet, epoch = data.get("fleet"), data.get("epoch")
    if not (isinstance(fleet, str) and fleet and type(epoch) is int and epoch >= 1):
        raise Stop(2, "invalid_state")
    try:
        result["fleet"] = {"id": fleet, "repository": data["repository"], "primary": data["primary"], "epoch": epoch}
        result["seats"] = seats_v1(data["seats"], fleet, args.ended_after)
    except (KeyError, TypeError, AttributeError):
        raise Stop(2, "invalid_state") from None
    return result


def seats_v1(seats, fleet, ended_after):
    out = []
    for key, seat in seats.items():
        if seat["id"] != key or seat.get("fleet") != fleet:
            raise TypeError
        runs = []
        for run in seat.get("executions") or []:
            ended = iso_ts(run["ended"]) if text(run.get("ended")) else None
            if ended_after is not None and ended is not None and ended < ended_after:
                continue
            runs.append(execution_v1(run))
        if ended_after is not None and not runs and seat.get("status") not in ("assigned", "active"):
            continue
        out.append(seat_v1(seat, runs))
    return out


def events_v1(args, aos_env, aos_state):
    import sqlite3
    from contextlib import closing

    file = aos_state.path().with_name("events.sqlite")
    result = {"api": 1, "outbox": file.is_file(), "anchor": None, "events": [], "has_more": False}
    if args.after:
        result["anchor"] = {"seq": args.after, "id": None}
    if not result["outbox"]:
        return result
    try:
        with closing(sqlite3.connect(file.as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
            db.execute("PRAGMA trusted_schema=OFF")
            db.execute("BEGIN")
            try:
                if args.after:
                    row = db.execute("SELECT id FROM events WHERE seq=?", (args.after,)).fetchone()
                    result["anchor"]["id"] = row[0] if row else None
                rows = db.execute(
                    "SELECT seq,id,body FROM events WHERE seq>? ORDER BY seq LIMIT ?", (args.after, args.limit + 1)
                ).fetchall()
            except sqlite3.OperationalError as exc:
                if "no such table" not in str(exc):
                    raise
                rows = []
    except sqlite3.Error:
        raise Stop(2, "state_unreadable") from None
    # The budget covers the whole stdout: the envelope, every row and the newline. A page of k rows says
    # has_more exactly when a row follows it, so each candidate is measured with its own flag.
    envelope = {flag: len(dump(dict(result, has_more=flag))) + 1 for flag in (True, False)}
    page, size = [], 0
    for n, (seq, ident, body) in enumerate(rows[: args.limit]):
        row = {"seq": seq, "id": ident, "body": body}
        grown = size + len(dump(row)) + (1 if n else 0)
        if envelope[n + 1 < len(rows)] + grown > args.max_bytes:
            if n == 0:
                raise Stop(2, "row_too_large", seq=seq)
            break
        page.append(row)
        size = grown
    result["events"] = page
    result["has_more"] = len(page) < len(rows)
    return result


VERSIONS = {1: {"status": status_v1, "events": events_v1}}


# ── entry point ───────────────────────────────────────────────────────────────


def parse(argv):
    ap = Parser(prog="pr-telemetry-fleet.py", add_help=False, allow_abbrev=False)
    sub = ap.add_subparsers(dest="cmd", required=True)
    status = sub.add_parser("status", add_help=False, allow_abbrev=False)
    status.add_argument("--api", type=int, required=True)
    status.add_argument("--ended-after", type=float)
    events = sub.add_parser("events", add_help=False, allow_abbrev=False)
    events.add_argument("--api", type=int, required=True)
    events.add_argument("--after", type=int, required=True)
    events.add_argument("--limit", type=int, required=True)
    events.add_argument("--max-bytes", type=int, required=True)
    for parser in (sub, status, events):
        parser.error = ap.error
    a = ap.parse_args(argv)
    if a.cmd == "events" and (a.after < 0 or not 1 <= a.limit <= MAX_LIMIT or a.max_bytes < 1):
        raise Stop(1, "bad_arguments")
    if a.cmd == "status" and a.ended_after is not None and not math.isfinite(a.ended_after):
        raise Stop(1, "bad_arguments")
    return a


def main(argv):
    for key in [k for k in os.environ if k.startswith("AOS_")]:
        del os.environ[key]
    api = None
    try:
        a = parse(argv)
        if a.api not in SUPPORTED:
            raise Stop(1, "unsupported_api", supported=list(SUPPORTED))
        api = a.api
        sys.path.insert(0, str(HERE))
        import aos_env
        import aos_state

        result = VERSIONS[api][a.cmd](a, aos_env, aos_state)
    except Stop as stop:
        print(dump({"api": None if stop.code == 1 else api, "error": stop.error, **stop.extra}))
        return stop.code
    except Exception:
        print(dump({"api": api, "error": "internal_error"}))
        return 2
    print(dump(result))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
