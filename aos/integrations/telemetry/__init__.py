"""The telemetry plugin. pr-telemetry reads the transcripts. AOS adds what it knows about the seat.

Every command loads this module, so it holds declarations only.
"""

lazy from aos.arguments import argument_parser
lazy from aos.core.store import Failure
lazy from aos.sdk import ResultPlan

# `catalog.session_model` finds this one.
SESSION_MODEL = "aos.integrations.telemetry.transcripts:model"


def options(words):
    from argparse import RawDescriptionHelpFormatter

    parser = argument_parser(
        prog="aos seat trace", allow_abbrev=False, exit_on_error=False,
        description="Show how an agent session loaded its context and used its tools.\n"
                    "Needs pr-telemetry, which reads the local transcript. It never wakes or changes the seat.",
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


class Telemetry:
    id = "telemetry"

    def register(self, r):
        r.command(
            "seat trace",
            "read",
            lambda call, snapshot: ResultPlan(call.args),
            parse=options,
            render=lambda services, args: services.trace(*args),
            description="Show tool calls and context for one session.",
        )


PLUGINS = (Telemetry(),)
