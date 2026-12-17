"""Fleet adapter API 1. Keep this callable from a Python 3.10 stdlib interpreter."""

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
    parser.add_argument("command", choices=["status", "events"])
    parser.add_argument("--api", type=int, required=True)
    parser.add_argument("--ended-after", type=float)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--max-bytes", type=int)
    parser.add_argument("--after", type=int)
    args = parser.parse_args(argv)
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
        or args.after < 0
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
    if args.api != 1:
        return 1, {"api": None, "error": "unsupported_api", "supported": [1]}
    try:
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
    return 2, {"api": 1, "error": error}


def dump(result):
    return json.dumps(result, separators=(",", ":"), allow_nan=False)
