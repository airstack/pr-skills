"""Board commands produce local plans. Publish scope, code and aliases. Keep notes local."""

from functools import partial
from dataclasses import replace
import re
import time

from aos.arguments import argument_parser
lazy from aos.core import board, topics, labels
from aos.core.store import uid, Failure
from aos.sdk import Publication, Request, ResultPlan, Destination
from .coordination import duration, render


def parse(kind, words):
    parser = argument_parser(
        prog="aos board " + kind, exit_on_error=False, allow_abbrev=False
    )
    arg = parser.add_argument
    arg("--board")
    control = kind in ("pause", "drain", "resume")
    if kind == "init":
        arg("name", nargs="?")
    else:
        if kind in ("priority", "hold", "defer"):
            arg("topic")
        if kind != "resume":
            arg("--revise", dest="revision")
        if kind == "decide":
            arg("--answers")
        if kind == "defer":
            arg(
                "--until",
                choices=("changed", "approved", "green", "merged", "closed"),
                default="changed",
            )
        if control:
            arg(
                "targets",
                nargs="*",
                metavar="SCOPE_OR_CODE",
                help="Optional lane:x or board:name, pinned ID for resume, then public code",
            )
        else:
            arg("--lane", default="")
            arg("code", nargs="?", default=kind.upper())
        arg("--private", default="")
        arg("--due", type=duration, default=86400)
    opts = parser.parse_args(words)
    if control:
        args = opts.targets
        opts.scope = (
            args.pop(0) if args and args[0].startswith(("lane:", "board:")) else None
        )
        if kind == "resume":
            opts.revision = (
                args.pop(0) if args and ("@" in args[0] or not opts.scope) else None
            )
        if len(args) > 1:
            raise Failure("USAGE")
        opts.code = args[0] if args else kind.upper()
    return Request(prepare=partial(prepare, kind, opts))


def prepare(kind, opts, request, snapshot, layers, seat):
    project = layers["project"]
    name = opts.board or getattr(opts, "name", None) or project["board"]
    scope = getattr(opts, "scope", None)
    if scope:
        scope = topics.resolve(project, scope, name)
        if scope.startswith("lane:"):
            name, opts.lane = labels.lane(scope, name)
        else:
            name = scope[6:]
        if opts.board and opts.board != name:
            raise Failure("USAGE", message="Conflicting boards")
    topics.resolve(project, "board:" + name)
    if kind == "init":
        return replace(request, plan=ResultPlan(events=(("board.initialized", name),)))
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", opts.code):
        raise Failure(
            "USAGE",
            message="Expected a short public code. Put private text in --private",
        )
    if len(opts.private) > 4096:
        raise Failure("USAGE", message="Private note exceeds 4096 characters")
    lane = getattr(opts, "lane", "")
    addr = topics.resolve(
        project,
        getattr(opts, "topic", f"lane:{name}/{lane}" if lane else "board:" + name),
        opts.board,
    )
    if hasattr(opts, "topic"):
        name = topics.board_for(project, addr, opts.board)
    if addr.startswith("@"):
        raise Failure("USAGE")
    previous = 0
    key = uid()
    revision = opts.revision
    if kind == "resume" and not revision:
        if not scope:
            raise Failure("USAGE", message="Expected a scope or pinned directive ID")
        revision = snapshot.control(scope)
    if revision:
        old = snapshot.directive(revision, seat)
        if (
            (scope and scope != old["scope"])
            or old["board"] != name
            or (kind == "resume" and old["kind"] not in ("pause", "hold", "drain", "defer", "priority"))
        ):
            raise Failure("CONFLICT")
        previous = old["rev"]
        key = old["subject"]
        lane = old["lane"]
        addr = old["scope"]
    directive = board.Directive(
        name,
        lane,
        addr,
        kind,
        opts.code,
        opts.private,
        opts.due,
        getattr(opts, "answers", None),
        getattr(opts, "until", None),
    )
    target = project["boards"].get(name, {}).get("public")
    dest = None
    if target:
        target = topics.resolve(project, target)
        src = topics.source(layers, target)
        if not target.startswith(("pr:", "issue:")):
            raise Failure("CONFIG")
        provider = src.provider if src else project["adapters"].get("forge")
        if not provider:
            raise Failure("UNAVAILABLE")
        dest = Destination(
            provider,
            src.account if src else "default",
            target,
            target.split(":")[0] + ".comment",
            purpose="directive",
            expected_author=src.account if src else "fixture",
            machine_id=layers["machine_id"],
            machine_name=layers["alias"],
            repo_id=src.repo_id if src else 0,
        )
    context = addr
    if directive.answer:
        question = snapshot.message(directive.answer, seat)
        if question["topic"].startswith(("pr:", "issue:")):
            context = question["topic"]
    body = f"{kind.upper()} {context} {opts.code}"
    if dest:
        # Render the aliases as code so GitHub does not notify matching logins.
        body += f" · `{snapshot.alias(seat)}@{layers['alias']}`"
    body = body.encode()
    pub = Publication(
        body, dest, key, previous, time.time() + layers["machine"]["open_days"] * 86400
    )
    sources = [topics.source(layers, addr)]
    if target:
        sources.append(topics.source(layers, target))
    events = tuple(("source.subscribed", s) for s in sources if s)
    scope = board.Scope(name, advice=("drain", "hold")) if kind == "plan" else None
    return replace(
        request,
        plan=ResultPlan(
            events=events + (("board.directed", directive),),
            publication=pub,
            messages=(dest,) if dest else (),
            scope=scope,
        ),
    )


class Board:
    id = "board"

    def register(self, registry):
        for kind in (
            "init",
            "plan",
            "priority",
            "hold",
            "pause",
            "drain",
            "resume",
            "decide",
            "defer",
        ):
            registry.command(
                "board " + kind,
                "write",
                lambda call, snapshot: call.args[0].plan,
                place="hub", files=(),
                parse=partial(parse, kind),
                render=render,
            )
