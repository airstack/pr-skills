"""Managed API 1 and scoped API 2. Keep this callable from a Python 3.10 stdlib interpreter."""

import argparse
import json
import math
import sqlite3
from pathlib import Path

from .projection import Pending, status


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def parse(argv):
    parser = Parser(add_help=False, allow_abbrev=False)
    parser.add_argument("command", choices=["status", "events", "state"])
    parser.add_argument("--api", type=int, required=True)
    parser.add_argument("--ended-after", type=float)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--max-bytes", type=int)
    parser.add_argument("--after", type=int)
    parser.add_argument("--source")
    parser.add_argument("--generation")
    parser.add_argument("--through", type=int)
    parser.add_argument("--scan", type=int)
    args = parser.parse_args(argv)
    if args.api == 2 and args.ended_after is not None:
        raise ValueError()
    if args.command == "status" or args.api != 2:
        if (
            any(
                v is not None
                for v in (args.source, args.generation, args.through, args.scan)
            )
            or args.command == "state"
        ):
            raise ValueError()
    elif (
        not args.source
        or not args.generation
        or (args.through is not None and not 0 <= args.through < 2**63)
        or (
            args.scan is not None
            and not 1 <= args.scan <= (5 if args.command == "events" else 8)
        )
        or (args.after and args.scan and args.through is None)
    ):
        raise ValueError()
    if args.command == "status":
        if any(
            value is not None for value in (args.limit, args.max_bytes, args.after)
        ) or (args.ended_after is not None and not math.isfinite(args.ended_after)):
            raise ValueError()
    elif (
        args.ended_after is not None
        or args.limit is None
        or not 1 <= args.limit <= 256
        or args.max_bytes is None
        or args.max_bytes < 1
        or args.after is None
        or not 0 <= args.after < 2**63
    ):
        raise ValueError()
    return args


def outbox(after, max_bytes):
    # Prunable diagnostics have neither API 1 sequence continuity nor evidence bodies.
    result = {
        "api": 1,
        "outbox": False,
        "events": [],
        "anchor": {"seq": after, "id": None} if after else None,
        "has_more": False,
    }
    if len(dump(result)) + 1 > max_bytes:
        return 2, {"api": 1, "error": "row_too_large"}
    return 0, result


def respond(argv):
    try:
        args = parse(argv)
    except ValueError:
        return 1, {"api": None, "error": "bad_arguments"}
    if args.api not in (1, 2):
        return 1, {"api": None, "error": "unsupported_api", "supported": [1, 2]}
    try:
        if args.api == 2:
            from .feeds import respond as scoped

            return scoped(args)
        if args.command == "events":
            return outbox(args.after, args.max_bytes)
        return 0, status(Path.cwd(), args.ended_after)
    except Pending:
        error = "pending_migration"
    except (ValueError, KeyError, TypeError, AttributeError, OverflowError):
        error = "invalid_state"
    except (sqlite3.Error, OSError):
        error = "state_unreadable"
    except Exception:  # noqa: BLE001 - isolate all failures at the API boundary
        error = "internal_error"
    return 2, {"api": args.api, "error": error}


def dump(result):
    return json.dumps(result, separators=(",", ":"), allow_nan=False)
