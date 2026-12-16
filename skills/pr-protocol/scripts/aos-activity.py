#!/usr/bin/env python3
"""Operational fleet activity (#104). Run operator commands from the primary checkout."""

import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

import aos_activity as log
import aos_activity_readers as readers
import aos_activity_report as reports
import aos_binding
import aos_env
import aos_mail_store as mail
import aos_state as state


def parse():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("start", "stop", "status", "recover", "read", "ack", "emit", "prune", "retire"):
        p = sub.add_parser(name, allow_abbrev=False)
        if name == "read":
            p.add_argument("--limit", type=int, default=10)
            p.add_argument("--compact", action="store_true")
        if name == "ack":
            p.add_argument("mark")
        if name == "emit":
            p.add_argument("status", choices=log.STATES)
            p.add_argument("--key", required=True)
            subject = p.add_mutually_exclusive_group()
            subject.add_argument("--pr", type=int)
            subject.add_argument("--issue", type=int)
        if name == "status":
            p.add_argument("--offset", type=int, default=0)
        if name in ("retire", "recover", "prune"):
            p.add_argument("--generation", required=name != "prune")
        if name == "retire":
            p.add_argument("--seat", required=True)
            p.add_argument("--scope", required=True)
            p.add_argument("--cursor", type=int, required=True)
            p.add_argument("--confirm-handoff", action="store_true")
        if name == "prune":
            p.add_argument("--days", type=int, required=True)
            p.add_argument("--apply", action="store_true")
            p.add_argument("--through", type=int)
        if name == "recover":
            p.add_argument("--reconciled", action="store_true")
    reports.add_commands(sub)
    return parser.parse_args()


def publish(data, action):
    data["activity"].update(lastAction=action, changedAt=time.time())
    state.save(state.path(), data)
    mail.sync_directory(state.path().parent)


def activate(data, args):
    binding = data.get("activity")
    recovery = args.cmd == "recover"
    if recovery:
        previous = binding["generation"] if binding else "unbound"
        if not args.reconciled or args.generation != previous:
            raise state.Refused("confirm prior generation and reconcile before recovery")
        if os.path.lexists(log.path()):
            raise state.Refused("preserve the old database outside the live path before recovery")
    if recovery or binding is None:
        data["activity"] = dict(generation=state.key("log"), enabled=True)
        with log.database(data, create=True) as db:
            if recovery:
                log.gap(db)
        publish(data, args.cmd)
    elif not log.enabled(data):
        with log.database(data) as db:
            log.gap(db)
        binding["enabled"] = True
        publish(data, args.cmd)


def progress(db, seat, run, args):
    if not log.token(args.key):
        raise state.Refused("use a short progress key")
    fields = {}
    for k in ("issue", "pr"):
        n = getattr(args, k)
        if n is not None:
            if not log.number(n) or n not in mail.targets(seat, k):
                raise state.Refused("unassigned subject")
            fields[k] = n
    seq = log.append(db, seat, run, "progress", [seat["id"], run["id"], args.key], status=args.status, **fields)
    return dict(seq=seq)


def execute(data, args):
    cmd = args.cmd
    if cmd in ("start", "recover"):
        activate(data, args)
    elif cmd == "stop" and log.enabled(data):
        data["activity"]["enabled"] = False
        publish(data, args.cmd)
    mode = "capture" if log.enabled(data) else "off"
    if "activity" not in data:
        if os.path.lexists(log.path()):
            raise ValueError("orphan database")
        if cmd in ("status", "stop"):
            return dict(schema=1, mode=mode, health="uninitialized", fleet=data["fleet"], primary=data["primary"])
        raise state.Refused("activity not initialized")
    if cmd in ("emit", "read", "ack"):
        if not log.enabled(data):
            raise state.Refused("capture off")
        seat, run = aos_binding.resolve(data, write=True)
    with log.database(data, write=cmd in ("emit", "read", "ack", "retire", "prune")) as db:
        result = {}
        if cmd == "emit":
            result = progress(db, seat, run, args)
        elif cmd in ("read", "ack"):
            if cmd == "read" and not 1 <= args.limit <= 100:
                raise state.Refused("page limit must be 1 to 100")
            result = readers.consume(db, data, seat, run, args)
        elif cmd == "retire":
            result = readers.retire(db, args)
        elif cmd == "prune":
            if not 0 < args.days <= 365000:
                raise state.Refused("positive retention days required")
            result = readers.prune(db, args)
        elif cmd in ("summary", "export"):
            result = reports.report(db, args)
        if cmd == "retire" or (cmd == "prune" and args.apply):
            db.execute(
                """INSERT INTO management VALUES(?,?,1)
                       ON CONFLICT(action) DO UPDATE SET total=total+1,lastAt=excluded.lastAt""",
                (cmd, time.time()),
            )
        if cmd in ("status", "summary"):
            offset = getattr(args, "offset", 0)
            if not 0 <= offset < 2**63:
                raise state.Refused("invalid offset")
            result.update(readers.backlog(db, offset))
        if cmd == "status":
            result["management"] = [dict(row) for row in db.execute("SELECT * FROM management ORDER BY action")]
            result["lastModeAction"] = data["activity"].get("lastAction")
            result["modeChangedAt"] = data["activity"].get("changedAt")
            result.update(keys=db.execute("SELECT COUNT(*) FROM seen").fetchone()[0], bytes=log.path().stat().st_size)
        m = log.metadata(db)
        marker = os.path.lexists(log.path().with_suffix(".gap"))
        return {
            **m,
            "mode": mode,
            "primary": data["primary"],
            "health": "gap" if marker or m["gaps"] else "ok",
            "gapMarker": marker,
            **result,
        }


def main():
    args = parse()
    try:
        if args.cmd in ("start", "stop", "recover", "prune", "retire"):
            here = Path.cwd()
            if aos_env.primary_root(here) != aos_env.checkout_root(here):
                raise state.Refused("run operator changes in primary checkout")
        with mail.locked() as data:
            result = execute(data, args)
        if getattr(args, "compact", False):
            readers.compact(result)
        else:
            print(json.dumps(result, separators=(",", ":"), allow_nan=False))
        return 0
    except state.Refused as e:
        print("REFUSED|" + str(e), file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, sqlite3.Error, RuntimeError):
        print("INSTRUMENT|activity unavailable: check authority, permissions, locks and database", file=sys.stderr)
        return 2


if __name__ == "__main__":
    with aos_env.invocation("activity"):
        sys.exit(main())
