"""Private, append-only observations. Never call a companion on the write path."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
import time
from contextlib import closing

import aos_state as state


def enabled():
    return state.aos_env.telemetry_mode(Path.cwd()) == "shadow"


def snapshot(data):
    if not enabled():
        return {}
    return {
        (s["id"], r["id"], kind): r[kind]
        for s in data["seats"].values()
        for r in s["executions"]
        for kind in ("started", "ended")
        if r.get(kind)
    }


def transitions(data, before):
    try:
        for (seat, run, kind), stamp in sorted(snapshot(data).items() - before.items(), key=lambda x: x[1]):
            append(data, seat, run, kind, {"time": stamp})
    except Exception:
        print("telemetry: missed lifecycle observation", file=sys.stderr)


def append(data, seat, run, kind, payload):
    import datetime

    at = (
        datetime.datetime.fromisoformat(payload["time"].replace("Z", "+00:00")).timestamp()
        if "time" in payload
        else time.time()
    )
    body = dict(
        schema=1,
        producer="pr-skills",
        fleet=data["fleet"],
        epoch=data["epoch"],
        seat=seat,
        execution=run,
        kind=kind,
        payload=payload,
    )
    ident = hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    raw = json.dumps(dict(body, at=at), separators=(",", ":"))
    if len(raw) > 65536:
        raise ValueError("oversize")
    file = state.path().with_name("events.sqlite")
    if file.is_symlink():
        raise ValueError
    if not file.exists():
        file.touch(mode=0o600, exist_ok=True)
    if file.stat().st_mode & 0o077 or file.stat().st_uid != os.getuid():
        raise ValueError
    with closing(sqlite3.connect(file, timeout=0.15)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY,id TEXT UNIQUE,body TEXT NOT NULL)")
        db.execute("INSERT OR IGNORE INTO events(id,body) VALUES(?,?)", (ident, raw))


def git(*args):
    return subprocess.check_output(["git", *args], timeout=15)


def record(data, seat, run, pr, sha):
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError
    trailer = git("show", "-s", "--format=%(trailers:key=AOS-Seat-Session,valueonly)", sha).decode().strip()
    if trailer != run:
        raise state.Refused("execution trailer mismatch")
    parents = git("show", "-s", "--format=%P", sha).decode().split()
    files = git("diff-tree", "--root", "--no-commit-id", "--name-only", "--no-renames", "-r", "-z", *parents[:1], sha)
    paths = [os.fsdecode(p) for p in files.split(b"\0") if p]
    tree = hashlib.sha256(git("rev-parse", "--show-toplevel")).hexdigest()[:32]
    append(data, seat, run, "commit", dict(pr=pr, sha=sha, parents=parents, worktree=tree, paths=paths))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for mode in ("commit", "record", "landing", "confirm", "tag"):
        p = sub.add_parser(mode)
        p.add_argument("number", type=int)
        if mode == "commit":
            from aos_mail_cli import positive

            p.add_argument("--issue", action="append", type=positive, default=[])
            p.add_argument("-m", required=True)
        elif mode == "record":
            p.add_argument("sha")
        elif mode == "confirm":
            p.add_argument("method", choices=["merge", "squash", "rebase"])
        elif mode == "landing":
            p.add_argument("sha")
            p.add_argument("head")
            p.add_argument("target")
        else:
            p.add_argument("action")
            p.add_argument("comment", type=int)
            p.add_argument("head")
    a = ap.parse_args()
    if not enabled() or a.number < 1:
        raise state.Refused('set AOS_TELEMETRY="shadow" and supply a positive number')
    from aos_binding import resolve

    data = state.read()
    s, e = resolve(data, write=True)
    seat, run = s["id"], e["id"]
    if a.cmd in ("commit", "record"):
        if s.get("scope", {}).get("pr", a.number) != a.number and a.number not in s.get("prs", []):
            raise state.Refused("wrong PR")
        if (
            e.get("worktree")
            and Path(e["worktree"]).resolve() != Path(git("rev-parse", "--show-toplevel").decode().strip()).resolve()
        ):
            raise state.Refused("wrong worktree")
    if a.cmd == "commit":
        if re.search(r"(?im)^\s*AOS-Seat-Session\s*:", a.m) or not re.fullmatch("e-[a-zA-Z0-9-]+", run):
            raise state.Refused("invalid or duplicate trailer")
        from aos_mail_store import check

        import aos_effects

        check(("commit",), pr=a.number, issues=a.issue)
        # An unborn branch has no HEAD yet.
        key = "-"
        if data.get("roots"):
            parent = subprocess.run(["git", "rev-parse", "--verify", "--quiet", "HEAD"], capture_output=True, text=True)
            if parent.returncode not in (0, 1):
                raise ValueError("cannot resolve commit parent")
            parent = parent.stdout.strip()
            key = aos_effects.begin("commit", str(a.number), parent or "unborn", a.m, a.number)
        rc = subprocess.call(["git", "commit", "-m", a.m, "--trailer", f"AOS-Seat-Session: {run}"])
        if rc:
            return rc
        if key != "-":
            aos_effects.finish(key, git("rev-parse", "HEAD").decode().strip())
        try:
            record(data, seat, run, a.number, git("rev-parse", "HEAD").decode().strip())
        except Exception:
            print("telemetry: commit succeeded, retry record with its SHA", file=sys.stderr)
    elif a.cmd == "record":
        record(data, seat, run, a.number, a.sha)
    elif a.cmd == "confirm":
        result = json.loads(
            subprocess.check_output(
                [
                    "gh",
                    "pr",
                    "view",
                    str(a.number),
                    "--repo",
                    data["repository"],
                    "--json",
                    "state,mergeCommit,headRefOid,baseRefName",
                ],
                timeout=15,
            )
        )
        if result["state"] != "MERGED":
            raise state.Refused("PR has not landed")
        sha, head = result["mergeCommit"]["oid"], result["headRefOid"]
        if not all(re.fullmatch("[a-f0-9]{40}", v) for v in (head, sha)):
            raise ValueError
        append(
            data,
            seat,
            run,
            "landing",
            dict(pr=a.number, head=head, sha=sha, target=result["baseRefName"], method=a.method),
        )
    elif a.cmd == "landing":
        if not all(re.fullmatch("[a-f0-9]{40}", v) for v in (a.head, a.sha)):
            raise ValueError
        append(data, seat, run, "landing", dict(pr=a.number, head=a.head, sha=a.sha, target=a.target, method="merge"))
    else:
        append(data, seat, run, "tag", dict(number=a.number, action=a.action, comment=a.comment, head=a.head))


if __name__ == "__main__":
    import aos_env

    with aos_env.invocation("events"):
        try:
            sys.exit(main())
        except state.Refused as exc:
            print("REFUSED|" + str(exc), file=sys.stderr)
            sys.exit(1)
        except Exception:
            print("INSTRUMENT|telemetry observation unavailable", file=sys.stderr)
            sys.exit(2)
