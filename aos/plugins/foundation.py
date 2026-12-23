"""M1 command declarations. Only the offline fleet uses Fixture."""

import json
import re

from aos.arguments import argument_parser
from aos.sdk import ResultPlan
from aos.core.store import Failure


def empty(words):
    if words:
        raise Failure("USAGE")
    return ()


def attachment_id(words):
    if len(words) != 1 or not re.fullmatch(r"[0-9a-fA-F]{32}", words[0]):
        raise Failure("USAGE")
    return (words[0].lower(),)


def filters(words, *, logs=False, summary=False):
    import math
    import time

    now = time.time()
    def instant(value):
        if re.fullmatch(r"[0-9]+[mhd]", value):
            return now - int(value[:-1]) * {"m": 60, "h": 3600, "d": 86400}[value[-1]]
        stamp = float(value)
        if not math.isfinite(stamp):
            raise ValueError
        return stamp

    parser = argument_parser(exit_on_error=False)
    extra = ("level",) if logs else ("topic", "type", "cursor", "until")
    names = ("seat", "call", "limit", "since", *extra)
    if summary:
        names = ("seat", "topic", "since", "until")
        parser.add_argument("--by", choices="command seat role lane pr issue hour day".split())
    for name in names:
        parser.add_argument(
            "--" + name,
            type={
                "limit": int,
                "cursor": json.loads,
                "since": instant,
                "until": instant,
            }.get(name, str),
        )
    args = parser.parse_args(words)
    if summary:
        if args.since is None:
            args.since = now - 86400
        if args.until is None:
            args.until = now
        if not -62135596800 <= args.since < args.until < 253402300800:
            raise Failure("USAGE", message="Use --since before --until within the UTC calendar.")
    if logs and args.call is not None:
        if not re.fullmatch("[0-9a-f]{32}", args.call):
            raise Failure("USAGE", message="Expected a 32-character lowercase hex call ID.")
        if args.seat is not None or args.since is not None:
            raise Failure("USAGE", message="--call selects one call. Remove --seat and --since.")
    return tuple((k, v) for k, v in vars(args).items() if v is not None)


def status_options(words):
    if words == ["--help"]:
        argument_parser(prog="aos events status", description="Show retained history and gaps.").parse_args(words)
    return empty(words)


def trace_options(words):
    from argparse import RawDescriptionHelpFormatter

    parser = argument_parser(
        prog="aos seat trace", allow_abbrev=False, exit_on_error=False,
        description="Show how an agent session loaded its context and used its tools.\n"
                    "Reads the local transcript only. It never wakes or changes the seat.",
        epilog="""\
Columns: call number, time since the start, tool, output size, command.
  ┌ │ └     calls of one parallel batch
  ▸aos      an AOS call. Long commands are shortened, but their AOS calls stay visible.
  35.2K     characters of output. For a skill, the text that it loaded.
  [saved]   output over the harness limit. The agent saw a preview and a file path.
  [cut]     the harness cut the output of this call or of its batch
  [exit 1]  or [error]: the call failed. [aos failed]: an AOS command in it failed.
Notes name calls by number. A range after a call is the part that it read.
A text page has at most 12,000 characters. The last line gives the command for the next page.""")
    parser.formatter_class = lambda prog: RawDescriptionHelpFormatter(prog, width=100)
    parser.add_argument("alias", nargs="?", metavar="@alias", help="newest session of this seat (default: your own session)")
    parser.add_argument("--session", metavar="ID", help="harness session or subagent ID, with or without a seat")
    parser.add_argument("--from", dest="first", type=int, default=1, metavar="N", help="start at call N")
    parser.add_argument("--limit", type=int, metavar="N", help="show at most N calls")
    parser.add_argument("--output", action="store_true", help="add one line of output per call")
    args = parser.parse_args(words)
    if args.alias and args.session:
        raise Failure("USAGE", message="Use @alias or --session, not both.", next="aos seat trace --help")
    if args.first < 1 or (args.limit is not None and args.limit < 1):
        raise Failure("USAGE", message="--from and --limit start at 1.", next="aos seat trace --help")
    return (vars(args),)


def export_options(words):
    parser = argument_parser(prog="aos events export", allow_abbrev=False, exit_on_error=False)
    parser.add_argument("--protocol", required=True, choices=["aos/0.10"])
    parser.add_argument("--probe", action="store_true", help="Return identity without reading a checkpoint")
    args = parser.parse_args(words)
    return args.protocol, args.probe


def config_options(words):
    parser = argument_parser(prog="aos config", allow_abbrev=False, exit_on_error=False,
                             description="Show the settings that files set, below the file name, and count the defaults.")
    parser.add_argument("prefix", nargs="*",
                        help="show every setting at or below this path, such as runtime.roles.reviewer")
    parser.add_argument("--verbose", action="store_true", help="show every setting, also the defaults")
    return tuple(parser.parse_args(words).prefix)


def settings(services, prefixes):
    from aos.host import config

    # Redact first. A path below a secret must not reach its value.
    return config.select(config.printable(services.layers), prefixes)


READS = {
    "events export": (export_options, lambda services, args: services.export(*args)),
    "config": (config_options, settings),
    "events status": (status_options, lambda services, args: services.history()),
    "events log": (lambda words: filters(words, logs=True), lambda services, args: services.logs(args)),
    "events summary": (lambda words: filters(words, summary=True), lambda services, args: services.summary(args)),
    "events read": (filters, lambda services, args: services.events(args)),
    "seat trace": (trace_options, lambda services, args: services.trace(*args)),
    "inbox attachment": (attachment_id, lambda services, args: services.attachment(*args)),
}


def advice(call, result):
    return ()


class Reads:
    def __init__(self, noun, *paths):
        self.id, self.paths = noun, paths

    def register(self, r):
        for path in self.paths:
            parse, read = READS[path]
            r.command(
                path,
                "read",
                lambda call, snapshot: ResultPlan(call.args),
                parse=parse,
                render=read,
                description="Show tool calls and context for one session." if path == "seat trace" else None,
            )


class Fixture:
    id = "fixture"

    def register(self, r):
        for path in ("snapshot", "send", "ack", "claim"):
            path = "fixture " + path
            r.command(
                path,
                "read" if path.endswith("snapshot") else "write",
                self.plan,
                destination=(lambda call: call.args[0])
                if path == "fixture send"
                else None,
            )
            for phase in ("before", "after"):
                r.hook(path, phase, advice)

    @staticmethod
    def plan(call, snapshot):
        if call.path == "fixture snapshot":
            return ResultPlan((snapshot.counter(call.seat),))
        if call.path == "fixture send":
            return ResultPlan(messages=(call.args[0],))
        kind = {"fixture ack": "inbox.acked", "fixture claim": "assignment.claimed"}[
            call.path
        ]
        return ResultPlan(events=((kind, *call.args),))


PLUGINS = (
    Reads("config", "config"),
    Reads("events", "events summary", "events export", "events log", "events read", "events status"),
    Reads("inbox", "inbox attachment"),
    Reads("seat", "seat trace"),
    Fixture(),
)
