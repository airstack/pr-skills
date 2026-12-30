"""Optional seat context and local workspace commands."""

from functools import partial
from aos.arguments import argument_parser
lazy from aos.memory import commands, workspaces


def parse(path, words):
    parser = argument_parser(prog="aos " + path, exit_on_error=False, allow_abbrev=False)
    arg = parser.add_argument
    if path == "report session":
        arg("--since", type=commands.utc)
        arg("--until", type=commands.utc)
        arg("--offset", type=int, default=0)
    elif path in ("memory write", "memory delete"):
        arg("name")
        arg("--if-revision", required=path == "memory delete")
        if path == "memory write":
            arg("--type", choices=commands.files.TYPES)
            arg("--description")
            arg("--body-file", default="-")
        parser.set_defaults(delete=path == "memory delete")
    else:
        if path == "memory read":
            arg("name", nargs="?")
            arg("--resume", type=int, metavar="LINE")
        selector = parser.add_mutually_exclusive_group()
        selector.add_argument("--seat")
        selector.add_argument("--scope", choices=["project"])
        arg("--type", choices=commands.files.TYPES)
        arg("--offset", type=int, default=0)
    return parser.parse_args(words)


def startup(host, instance):
    return workspaces.startup(host, instance)


def run(host, path, opts, instance, flags):
    return commands.execute(host, path, opts, instance, flags)


class Memory:
    id = "memory"

    def register(self, registry):
        registry.contexts["memory"] = startup
        for path in ("memory", "memory list", "memory read", "memory write", "memory delete"):
            mode = "write" if path in ("memory write", "memory delete") else "read"
            registry.command(path, mode, run, place="hub", files=("body_file",) if path == "memory write" else (), group=path == "memory", parse=partial(parse, path))
            registry.local[path] = run
