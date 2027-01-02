"""Public command grammar and plans. No direct database writes."""

from dataclasses import dataclass, replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
import math
import re
import sys
import time

from aos.arguments import argument_parser
lazy from aos.core import mail, claims, views, topics as resources
from aos.core.store import Failure, uid
lazy from aos.core.board import Scope
lazy from aos.observe import settings as configuration
from aos.sdk import Request, Publication, Destination, ResultPlan


@dataclass(frozen=True)
class Arguments(Request):
    event: tuple = ()
    dispatch: dict | None = None
    config: dict | None = None
    query: str = ""
    params: tuple = ()
    sources: tuple = ()
    reading: str = ""
    steering: dict | None = None
    many: object = None


def role_roots(role, configured, checkout):
    from aos import VERSION

    roots = [checkout / ".agents/skills"] if checkout else []
    if not VERSION:
        roots.append(Path(__file__).resolve().parents[2] / "skills")

    def valid(name):
        return (
            name not in ("seat", "protocol")
            and not name.startswith("pr-")
            and re.fullmatch(r"[A-Za-z][\w-]{0,47}", name)
        )

    known = {name for name in configured if valid(name)}
    for base in roots:
        for skill in base.glob("*/SKILL.md"):
            name = skill.parent.name.removeprefix("pr-")
            if valid(name):
                known.add(name)
    if role not in known:
        raise Failure(
            "USAGE",
            message=f"Unknown role {role}. Known roles: {', '.join(sorted(known))}",
        )
    return roots


def protocol_parts(role, configured, checkout, *, legacy=True):
    roots = role_roots(role, configured, checkout)
    texts = []
    if legacy and checkout:
        from aos.host.skills import destination

        try:
            folder = checkout / destination(checkout)
            file = folder / "protocol.md"
            if file.resolve() == file and file.is_file():
                texts.append(file.read_text())
            else:
                texts.append(f"Missing {file}. Run aos setup skills update.")
        except (OSError, ValueError) as exc:
            texts.append(f"Warning: {exc}")
    elif legacy and roots:
        texts.append((roots[0] / "pr-protocol/protocol.md").read_text())
    shared = f"{role} protocol\n" + "\n".join(texts) if texts else (
        f"{role} protocol · See skills/pr-protocol/protocol.md. "
        "Check aos inbox --wait before yielding."
    )
    for base in roots:
        for name in (role, f"pr-{role}"):
            skill = base / name / "SKILL.md"
            if skill.is_file():
                return shared, skill
    return shared, None


def protocol(role, configured=(), checkout=None):
    return role_protocol(role, configured, checkout, None)[0]


def role_protocol(role, roles, checkout, readings, delegated=None):
    import aos

    if aos.remote and aos.remote.call["path"] in ("seat start", "seat protocol"):
        role_roots(role, roles, checkout)
        return aos.remote.role(role)
    facts = None
    settings, sources, runtime = (readings or {}).get("*", ({}, {}, {}))
    active = "inject" in settings.get("*", {}).get("startup", {})
    shared, skill = protocol_parts(role, roles, checkout, legacy=not active)
    text = shared
    if active:
        from aos.docs.steering import render as steering
        from aos.docs.when import Setup
        shared, facts = steering(settings, role, sources, setup=Setup(runtime, bool(delegated)))
        text = f"{role} protocol\n" + shared
        if not any(
            e["kind"] == "inject" and e.get("state") in ("delivered", "partial", "hidden")
            and (e.get("alias") == "protocol" or e.get("target") == "pr:protocol.md")
            for e in facts["entries"]
        ):
            text += "\nShared rules not included. Run `aos read pr:protocol.md`."
        facts["delegated"] = bool(delegated)
        if delegated is not None and aos.trace and aos.trace.mode != "dry-run":
            aos.trace.steering = facts
        if role in readings:
            text += "\nLegacy reads still configured. Run aos doctor."
    elif settings:
        text += "\nSteering inactive. Configure roles.*.startup.inject."
    if skill:
        path = skill.relative_to(checkout) if checkout and skill.is_relative_to(checkout) else skill
        text += f"\nIf your role instructions are missing from context, read {path}"
    if not readings or role not in readings:
        return text, "", facts

    from aos.docs.expect import reading

    guidance = shared + "\n" + skill.read_text() if skill else shared
    command, expect = reading(role, *readings[role], guidance, bool(delegated))
    if delegated is not None and aos.trace and aos.trace.mode != "dry-run":
        aos.trace.expect = expect
    return text + ("\n" + command if command else ""), command, facts


def duration(value):
    match = re.fullmatch(r"(-?(?:\d+(?:\.\d+)?|\.\d+))(ms|s|m|h)?", value)
    if not match:
        raise Failure("USAGE", message="Use seconds, ms, m or h")
    seconds = (
        float(match[1]) * {None: 1, "ms": 0.001, "s": 1, "m": 60, "h": 3600}[match[2]]
    )
    if not math.isfinite(seconds):
        raise Failure("USAGE")
    return seconds


def prepare(path, opts, request, snapshot, layers, seat):
    project = layers["project"]
    if len(getattr(opts, "addresses", ())) > 1:
        return prepare_many(path, opts, request, snapshot, layers, seat)
    board = getattr(opts, "board", None) or project["board"]
    lane = getattr(opts, "lane", None) or ""
    if path == "seat takeover":
        from aos.core.seats import snapshot as capture
        role = snapshot.role_for_alias(opts.alias)
        return replace(request, dispatch=capture(layers, role),
                       config=configuration.describe(layers, role, start=False))
    if path == "seat start":
        from aos.core.seats import snapshot as capture
        request = replace(request, dispatch=capture(layers, opts.role, opts.return_to),
                          config=configuration.describe(layers, opts.role, request.steering))
        if opts.assignment:
            board, lane = snapshot.assignment_scope(opts.assignment, board, opts.role)
        return replace(
            request,
            plan=ResultPlan(
                events=(request.event + (board, lane),),
                scope=Scope(
                    board,
                    pause=bool(opts.assignment),
                    claim_lane=lane if opts.assignment else None,
                    advice=("drain",) if opts.assignment else (),
                ),
            ),
        )
    if path == "board assign":
        topics = tuple(
            dict.fromkeys(resources.resolve(project, x, opts.board) for x in opts.address)
        )
        if len(topics) == 1 and topics[0].startswith("lane:"):
            target_board, target_lane = topics[0][5:].split("/")
            if (opts.board and board != target_board) or (lane and lane != target_lane):
                raise Failure("USAGE", message="Conflicting lane scope")
            board, lane = target_board, target_lane
        elif not all(t.startswith(("pr:", "issue:")) for t in topics):
            raise Failure("USAGE")
        else:
            if not opts.board and len(topics) > 1:
                repos = sorted({t.split(":", 1)[1].split("#")[0] for t in topics if "#" in t})
                if len(repos) > 1:
                    raise Failure(
                        "USAGE",
                        message=f"Assignment spans repositories {', '.join(repos)}. "
                        "Create separate assignments with --board for each repository.",
                    )
            board = resources.board_for(project, topics[0], opts.board)
            for topic in topics[1:]:
                resources.board_for(project, topic, board)
        events = tuple(
            ("source.subscribed", s)
            for x in topics
            if (s := resources.source(layers, x))
        )
        event = (
            "assignment.created",
            topics,
            opts.role,
            board,
            lane,
            opts.brief,
            opts.source,
        )
        return replace(
            request,
            plan=ResultPlan(
                events=events + (event,), scope=Scope(board, advice=("drain",))
            ),
        )
    if path == "inbox read":
        if len(opts.target) > 1 and not all(map(mail.REFERENCE.fullmatch, opts.target)):
            raise Failure("USAGE", message="Give one address, or one or more message IDs")
        target = " ".join(opts.target)
        return replace(
            request,
            params=(
                resources.resolve(project, target, board) if ":" in target else target,
                opts.after,
                opts.budget if opts.budget is not None else project["read_budget"],
                board,
                opts.seat,
            ),
        )
    if path == "inbox --wait":
        return replace(
            request,
            event=(
                "wait.armed",
                layers["runtime"]["roles"],
                opts.timeout,
                opts.batch_window,
                opts.takeover,
                claims.identity(),
            ),
        )
    if path in ("inbox follow", "inbox unfollow"):
        topic = resources.resolve(project, opts.address, opts.board)
        board = resources.board_for(project, topic, opts.board)
        return replace(
            request,
            sources=(resources.source(layers, topic),)
            if path == "inbox follow"
            else (),
            event=("mail.followed", topic, getattr(opts, "until", None), board, lane),
        )
    kind = path.split()[1]
    parent = opts.address if kind == "reply" else None
    edit = opts.address if kind == "edit" else None
    old = snapshot.message(opts.address, seat) if parent or edit else None
    if edit:
        if old["kind"] == "directive":
            raise Failure("USAGE", message="Revise through board --revise")
        kind = old["kind"]
    addr = old["topic"] if old else resources.resolve(project, opts.address, getattr(opts, "board", None))
    if addr.startswith("board:"):
        board = addr[6:]
    if addr.startswith("lane:"):
        board, lane = addr[5:].split("/")
    remote = addr.startswith(("pr:", "issue:"))
    public = opts.public or (
        not opts.local
        and (
            old["visibility"].startswith("public") or old["visibility"] == "import"
            if old
            else project["visibility"].get(addr.split(":")[0]) == "public"
        )
    )
    dest = None
    visibility = "local " + ("DM" if addr.startswith(("@", "dm:")) else addr)
    if public:
        import aos
        if aos.remote and aos.remote.context:
            raise Failure("REJECTED", message="Queued mail cannot be public")
        if addr.startswith(("@", "dm:", "system:")):
            raise Failure("USAGE", message="Direct mail is local only")
        target = addr if remote else project["boards"].get(board, {}).get("public")
        if not target or not mail.address(target, board).startswith(("pr:", "issue:")):
            raise Failure("USAGE", message="No configured public destination")
        target = resources.resolve(project, target, board)
        source = resources.source(layers, target)
        forge = source.provider if source else project["adapters"].get("forge")
        if not forge:
            raise Failure("UNAVAILABLE", message="No forge configured")
        dest = Destination(
            forge,
            source.account if source else "default",
            target,
            target.split(":")[0] + ".comment",
            escape_mentions=True,
            prefix=opts.title if opts.body_file else "",
            machine_id=layers["machine_id"],
            machine_name=layers["alias"],
            expected_author=source.account if source else "fixture",
            repo_id=source.repo_id if source else 0,
            remote_id=snapshot.mirror(old["id"], old["rev"], target)
            if source and edit and old["visibility"].startswith("public")
            else "",
        )
        visibility = f"public {target} via {forge}"
    backing = target.split(":")[0] if public else "local"
    project = project | project["limits"].get(backing, {})
    title = opts.title
    if (
        not title.strip()
        or "\n" in title
        or "\r" in title
        or len(title.splitlines()) != 1
        or len(title) > project["subject_limit"]
    ):
        raise Failure(
            "USAGE",
            message=f"Subject {len(title)} characters, allowed {project['subject_limit']} on one line · attach via --body-file",
        )
    if getattr(opts, "body", None) is not None:
        data, limit = opts.body, len(opts.body)
    elif opts.body_file:
        limit = min(project["file_limit"], 1 << 20)
        try:
            if opts.body_file == "-":
                data = sys.stdin.buffer.read(limit + 1)
            else:
                with Path(opts.body_file).open("rb") as f:
                    data = f.read(limit + 1)
        except OSError as error:
            raise Failure("USAGE", message=f"Cannot read --body-file {opts.body_file} · {error.strerror}") from None
    else:
        data = title.encode()
        limit = min(project["body_limit"], 1 << 20)
    if len(data) > limit:
        raise Failure(
            "USAGE",
            message=f"Body {len(data)} bytes, allowed {limit} · attach via --body-file",
        )
    mentions = tuple(sorted(set(mail.MENTION.findall(title + " " + data.decode()))))
    if len(mentions) > 256:
        raise Failure(
            "BUDGET",
            message=f"{len(mentions)} different mentions, allowed 256",
            next="Mention fewer seats",
            bound=256,
        )
    expires = time.time() + layers["machine"]["open_days"] * 86400
    import aos
    if aos.remote and aos.remote.context:
        title = f"{title} · {aos.remote.label()}"
    post = mail.Post(
        addr, title, kind, mentions, board, lane, visibility, expires, parent, edit
    )
    if edit and mail.reference(edit)[1] != old["rev"]:
        raise Failure("SUPERSEDED", current=mail.label(old["number"], old["rev"]))
    pub = Publication(
        data, dest, old["id"] if edit else uid(), old["rev"] if edit else 0, expires
    )
    source = resources.source(layers, dest.target if dest else addr)
    events = (("source.subscribed", source),) if source else ()
    plan = ResultPlan(
        events=events + (("mail.posted", post),),
        messages=(dest,) if dest else (),
        publication=pub,
    )
    return replace(request, plan=plan)


def several_seats(opts):
    """Refuse a wrong list before any write. One address keeps its old rules."""
    if len(opts.addresses) == 1:
        return
    seat = re.compile(r"@[\w-]+-\d+").fullmatch
    if wrong := [x for x in opts.addresses if not seat(x)]:
        raise Failure("USAGE", message=f"A list takes seats only, not {', '.join(wrong)} · nothing sent",
                      next='aos inbox send @owner-1 @owner-2 "<subject>"')
    if seat(opts.title):
        raise Failure("USAGE", message="No subject · the last word must be the subject · nothing sent",
                      next='aos inbox send @owner-1 @owner-2 "<subject>"')
    if opts.public or opts.board or opts.lane:
        raise Failure("USAGE", message="A list of seats is local. Remove --public, --board and --lane · nothing sent")


def prepare_many(path, opts, request, snapshot, layers, seat):
    from aos.host import many

    known = snapshot.recipients(dict.fromkeys(opts.addresses))
    if unknown := [alias for alias in dict.fromkeys(opts.addresses) if alias not in known]:
        raise Failure("USAGE", message=f"Unknown {', '.join(unknown)} · nothing sent", next="aos seat list")
    known = {alias: row for alias, row in known.items() if row[0] != seat}
    if not known:
        raise many.nothing("you are the only recipient")
    if len(known) > 256:
        raise Failure("USAGE", message=f"{len(known)} seats, allowed 256 · nothing sent")
    posts, body = [], None
    for alias, (key, retired) in known.items():
        if retired:
            continue
        one = SimpleNamespace(**vars(opts) | dict(address=alias, addresses=(alias,), body=body))
        plan = prepare(path, one, request, snapshot, layers, seat).plan
        # The same text reads the file or stdin only once.
        body = plan.publication.body
        # Only the listed seats get the text. A mention would get a copy of every message.
        event, post = plan.events[-1]
        posts.append((key, alias, replace(plan, events=(*plan.events[:-1], (event, replace(post, mentions=()))))))
    retired = tuple(alias for alias, (_, gone) in known.items() if gone)
    if not posts:
        raise many.nothing(f"all {len(retired)} seats are retired")
    options = tuple(x for name in ("body_file", "local", "verbose") if (value := getattr(opts, name))
                    for x in (("--body-file", value) if name == "body_file" else ("--" + name,)))
    return replace(request, many=many.Many(tuple(posts), retired, path.split()[1], opts.title, options, opts.verbose))


def parse(path, words, *, roles=(), checkout=None, readings=None):
    parser = argument_parser(
        prog="aos " + path, exit_on_error=False, allow_abbrev=False,
        description=WAIT_HELP if path == "inbox --wait" else None,
    )
    arg = parser.add_argument
    if path in ("seat start", "seat protocol"):
        arg("role", nargs="?" if path == "seat protocol" else None)
        if path == "seat start":
            arg("--assignment")
            arg("--board")
            arg("--lane")
            arg("--return-to")
            arg("--delegated", action="store_true")
    elif path == "seat list":
        arg("--verbose", action="store_true", help="Include all retired seats")
        arg("--refresh", action="store_true", help="Request a detached refresh of idle threads")
    elif path == "seat takeover":
        arg("alias")
    elif path == "seat retire":
        arg("alias", nargs="?")
    elif path == "board assign":
        arg("address", nargs="+")
        arg("--role", required=True)
        arg("--from", dest="source")
        arg("--brief", default="")
    elif path == "inbox resolve":
        arg("operation")
    elif path in ("board release", "board complete", "board withdraw"):
        arg("assignment")
        if path == "board withdraw":
            arg("--reason", required=True)
    elif path in ("inbox", "inbox list", "inbox read"):
        arg("--seat")
        if path == "inbox read":
            arg("target", nargs="*")
            arg("--after")
            arg("--budget", type=int)
    elif path == "inbox --wait":
        arg("--timeout", type=duration)
        arg("--batch-window", type=duration)
        arg("--takeover", action="store_true")
    elif path in ("inbox follow", "inbox unfollow"):
        arg("address")
        if path == "inbox follow":
            arg(
                "--until",
                choices=("merged", "closed", "green", "approved", "changed"),
                required=True,
            )
    elif path == "ack":
        arg("ids", nargs="+")
    elif path in ("inbox send", "inbox ask", "inbox reply", "inbox edit"):
        several = path in ("inbox send", "inbox ask")
        arg("address", nargs="+" if several else None, help="Several seats get one message each" if several else None)
        arg("title")
        arg("--body-file")
        if several:
            arg("--verbose", action="store_true", help="With several seats: one line for each")
        group = parser.add_mutually_exclusive_group()
        group.add_argument("--local", action="store_true")
        group.add_argument("--public", action="store_true")
    if path in (
        "board assign",
        "inbox send",
        "inbox ask",
        "inbox follow",
        "inbox unfollow",
    ):
        arg("--board")
        arg("--lane")
    if path in ("inbox send", "inbox ask"):
        # Options can stand between the addresses and the subject.
        opts = parser.parse_intermixed_args(words)
        opts.addresses, opts.address = tuple(opts.address), opts.address[0]
        several_seats(opts)
    else:
        opts = parser.parse_args(words)
    if path == "board assign":
        role_roots(opts.role, roles, checkout)
    if path == "seat start":
        if opts.delegated and opts.role in ("reviewer", "security-reviewer"):
            raise Failure(
                "USAGE",
                message="An independent review needs its own session.",
                next=f"Tell your parent to start the {opts.role} in a separate session.",
            )
        text, command, facts = role_protocol(opts.role, roles, checkout, readings, opts.delegated)
        if opts.delegated:
            if opts.assignment or opts.return_to:
                raise Failure("USAGE")
            return Arguments(
                params=(opts.role,), steering=facts, protocol="You share your parent's seat. Do not run `aos seat retire`.\n"
                + text
            )
        return Arguments(
            reading=command, steering=facts,
            event=("seat.started", opts.role, opts.assignment, opts.return_to, text),
            child=bool(opts.return_to),
            prepare=partial(prepare, path, opts),
        )
    if path == "seat protocol":
        return Arguments(query="protocol", params=(opts.role, roles, checkout, readings))
    if path == "seat takeover":
        return Arguments(event=("seat.taken_over",), takeover=opts.alias, prepare=partial(prepare, path, opts))
    if path == "seat retire":
        return Arguments(event=("seat.retired", opts.alias))
    if path == "seat list":
        return Arguments(query="roster", params=(not opts.verbose,), refresh_threads=opts.refresh)
    if path == "inbox resolve":
        return Arguments(event=("sync.resolved", opts.operation))
    if path == "board complete":
        return Arguments(event=("assignment.done", opts.assignment))
    if path == "board withdraw":
        reason = " ".join(opts.reason.split())
        if not reason:
            raise Failure("USAGE", message="Give a reason")
        return Arguments(event=("assignment.withdrawn", opts.assignment, reason))
    if path == "board release":
        return Arguments(event=("assignment.released", opts.assignment))
    if path == "ack":
        return Arguments(event=("mail.acked", tuple(opts.ids)))
    if path in ("inbox", "inbox list"):
        return Arguments(inspection=opts.seat)
    return Arguments(
        query="read" if path == "inbox read" else "",
        inspection=getattr(opts, "seat", None),
        prepare=partial(prepare, path, opts),
    )


def handle(call, snapshot):
    request = call.args[0]
    if call.path in ("inbox", "inbox list"):
        if request.inspection:
            page = snapshot.query("compact", call.seat)
            page.inspect = request.inspection
            return ResultPlan(result=page)
        return ResultPlan(events=(("mail.presented",),))
    if request.query == "protocol":
        role, roles, checkout, readings = request.params
        role = role or snapshot.role(call.seat)
        import aos
        if aos.remote and not aos.remote.call.get("role"):
            return ResultPlan(result=role)
        if not role:
            raise Failure("USAGE", message="Specify a role for an unbound seat")
        text, _, facts = role_protocol(role, roles, checkout, readings)
        return ResultPlan(result=dict(text=text, steering=facts) if facts else text)
    if request.query:
        return ResultPlan(
            result=snapshot.query(request.query, call.seat, *request.params)
        )
    if request.plan:
        return request.plan
    return ResultPlan(
        events=tuple(("source.subscribed", s) for s in request.sources if s)
        + (request.event,)
    )


def render(services, result):
    if isinstance(result, dict) and "steering" in result:
        return result if services.structured else result["text"]
    if isinstance(result, views.Roster):
        return result.rows if services.structured else result.render()
    if isinstance(result, views.Page):
        return services.page(result)
    if isinstance(result, dict) and "label" in result:
        text = f"{result['label']} · saved · {result['visibility']}"
        if "operation" in result:
            text += f" · {result['status']} · sync {result['operation']}"
        if result["gap"]:
            text += " · no local recipients"
        if result.get("pending"):
            text += (
                " · pending "
                + ", ".join(result["pending"])
                + " will receive it on claim"
            )
        outcomes = " · ".join(result.get("wakes", ()))
        for alias in result.get("auto_retired") or ():
            # One entry for each recipient: mark the alias in its own result.
            outcomes, found = re.subn(re.escape(alias) + r"(?![\w-])", alias + " (auto-retired)", outcomes, count=1)
            if not found:
                text += f" · {alias} (auto-retired)"
        if outcomes:
            text += " · " + outcomes
        return text
    return result


WAIT_HELP = "Block until mail or news arrives."


class Commands:
    def __init__(self, noun, paths):
        self.id = noun
        self.paths = paths

    def register(self, r):
        for path in self.paths:
            mode = (
                "read"
                if path in ("seat protocol", "seat list", "inbox read")
                else "wait"
                if path == "inbox --wait"
                else "write"
            )
            r.command(
                path,
                mode,
                handle,
                place="hub", files=("body_file",) if path in ("inbox send", "inbox reply", "inbox ask", "inbox edit") else (),
                parse=partial(parse, path, roles=r.roles, checkout=r.checkout, readings=r.readings),
                group=path == "inbox",
                description=WAIT_HELP if mode == "wait" else None,
                render=render,
            )


PLUGINS = (
    Commands(
        "seat",
        ["seat " + p for p in ("start", "protocol", "list", "takeover", "retire")],
    ),
    Commands("board", ["board assign", "board release", "board complete", "board withdraw"]),
    Commands("ack", ["ack"]),
    Commands(
        "inbox",
        ["inbox"]
        + [
            "inbox " + p
            for p in (
                "list",
                "read",
                "--wait",
                "send",
                "ask",
                "reply",
                "edit",
                "follow",
                "unfollow",
                "resolve",
            )
        ],
    ),
)
