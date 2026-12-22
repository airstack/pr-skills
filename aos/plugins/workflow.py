"""PR, issue and broker commands. Providers own all wire formats."""

from dataclasses import replace
lazy import subprocess
from functools import partial
import re

from aos.arguments import argument_parser
lazy from aos.core import topics
lazy from aos.core.actions import Action
lazy from aos.core.board import Scope
from aos.core.store import Failure
from aos.sdk import Request, ResultPlan, Source
from . import report

READS = {"issue list", "issue view", "pr diff", "pr export", "pr tests"}
LOCAL = {"pr link-issues", "pr claim", "issue claim"}
# What the poll later reports for each command. Every registered path needs a row.
ECHO = {
    "pr create": "object",
    "pr ready": "state",
    "pr merge": "state",
    "pr review": "object",
    "pr approve": "object",
    "pr request-changes": "object",
    "pr tests publish": "checks",
    **dict.fromkeys((*READS, *LOCAL, "issue triage"), "none"),
}


def address(project, kind, value, board=None):
    text = kind + ":" + value if value.isdecimal() else value
    addr = topics.resolve(project, text, board)
    if not addr.startswith(kind + ":"):
        raise Failure("USAGE", message="Expected " + kind + " number")
    return addr


def parse(path, words, *, follow_board=None):
    if path == "pr tests publish":
        from . import test_broker
        return test_broker.parse(words, follow_board=follow_board)
    parser = argument_parser(
        prog="aos " + path, exit_on_error=False, allow_abbrev=False
    )
    arg = parser.add_argument
    arg("--board")
    if path not in READS | LOCAL:
        arg("--inspect", metavar="ATTEMPT")
        if "--inspect" in words:
            return Request(prepare=partial(prepare, path, parser.parse_args(words)))
    if path not in ("pr create", "issue list"):
        arg("number")
    if path == "pr create":
        arg("--draft", action="store_true")
        arg("--branch", required=True)
        arg("--lane", default="")
        arg("--base", default="main")
        arg("--title", required=True)
        arg("--body", default="")
    if path in (
        "pr ready",
        "pr merge",
        "pr review",
        "pr approve",
        "pr request-changes",
    ):
        arg("--head", default="")
    if path == "pr merge":
        arg("--target", default="")
        arg("--method", choices=("merge", "squash", "rebase"), default="merge")
    if path in ("pr review", "pr approve", "pr request-changes"):
        arg("--body", default="", required=path != "pr approve")
    if path == "pr review":
        arg("--approve-comment", action="store_true")
    if path == "pr link-issues":
        arg("issues", nargs="+")
    if path == "issue triage":
        arg("--label", dest="labels", action="append", required=True)
    if path.endswith(" claim"):
        arg("--lane", default="")
    return Request(prepare=partial(prepare, path, parser.parse_args(words)))


def resolve_head(value):
    if not value or re.fullmatch("[0-9a-f]{40}", value):
        return value
    if re.fullmatch("[0-9a-f]{4,39}", value):

        def git(*args):
            return subprocess.check_output(
                ["git", *args], stderr=subprocess.DEVNULL, timeout=5, text=True
            ).strip()

        try:
            # A ref with a hexadecimal name must never select a different object.
            sha = git("rev-parse", "--disambiguate=" + value)
            if (
                re.fullmatch("[0-9a-f]{40}", sha)
                and git("cat-file", "-t", sha) == "commit"
            ):
                return sha
        except (OSError, subprocess.SubprocessError):
            pass
    raise Failure(
        "USAGE", message="Expected full head SHA or unique local commit prefix"
    )


def prepare(path, opts, request, snapshot, layers, seat):
    project = layers["project"]
    name = opts.board or project["board"]
    noun = path.split()[0]
    topic = (
        address(project, noun, opts.number, opts.board)
        if hasattr(opts, "number")
        else "board:" + name
    )
    name = topics.board_for(project, topic, opts.board)
    board = project["boards"].get(name, {})
    if path in ("pr tests", "pr export"):
        return report.prepare(report.Report(address=topic), snapshot, layers, seat)
    src = topics.source(layers, topic)
    provider = (
        src.provider
        if src
        else project["adapters"].get("tracker" if noun == "issue" else "forge")
    )
    provider = provider or project["adapters"].get("forge", "")
    params = {
        k: v
        for k, v in vars(opts).items()
        if k not in ("head", "target", "number", "inspect", "board")
    }
    if path == "pr diff":
        params["read_budget"] = project["read_budget"]
    if path == "issue list":
        params["budget"] = project["read_budget"]
    if params.get("approve_comment"):
        params["body"] = (
            "Approved (comment sign-off)\n<!-- aos:review verdict=approved-comment -->\n\n"
            + params["body"]
        )
    head = resolve_head(getattr(opts, "head", ""))
    inspect = getattr(opts, "inspect", None)
    role = snapshot.role(seat) if seat and seat != "system" else None
    account = layers["runtime"]["roles"].get(role, {}).get("account")
    creation_feed = None
    if path == "pr create" and board.get("repo") and not inspect:
        creation_feed = Source(
            provider,
            board["repo"].lower(),
            board.get("repo_id", 0),
            "",
            project["account"],
            tuple(project["bots"]),
            host=layers.providers.host(provider),
            machine=layers["machine_id"],
        )
    action = Action(
        path,
        provider,
        name,
        topic,
        src.repo if src else board.get("repo", "").lower(),
        src.repo_id if src else board.get("repo_id", 0),
        account or project["account"],
        params,
        echo=ECHO[path],
        named_head=bool(head),
        head=head,
        target=getattr(opts, "target", ""),
        inspect=inspect,
        role_account=bool(account),
        creation_feed=creation_feed,
        lock=path == "pr merge",
        refresh=path == "pr merge",
        sets_head=noun == "pr" and path != "pr create",
        scoped_head=path
        in ("pr ready", "pr review", "pr approve", "pr request-changes", "pr tests publish"),
        verdict={
            "pr merge": "merged",
            "pr approve": "approved",
            "pr review": "approved-comment"
            if params.get("approve_comment")
            else "commented",
            "pr request-changes": "changes_requested",
        }.get(path, ""),
        evidence={
            "pr create": "created",
            "pr ready": "ready",
            "pr approve": "review",
            "pr review": "review",
            "pr request-changes": "review",
            "pr tests publish": "check",
        }.get(path, ""),
    )
    if path == "pr tests publish" and not inspect:
        from . import test_broker
        action = test_broker.prepare(action, snapshot, layers, seat, role)
    if path in READS:
        if provider not in layers.providers:
            raise Failure("UNAVAILABLE")
        return replace(
            request,
            plan=ResultPlan(
                result="preview" if snapshot.preview else layers.providers[provider].read(action)
            ),
        )
    if inspect:
        return replace(request, plan=ResultPlan(foreground=action))
    scope = Scope(
        name,
        topic,
        pause=True,
        merge=path == "pr merge",
        repos=topics.repositories(project) if path == "pr merge" else (),
        advice=("hold",)
        if path in ("pr ready", "pr merge")
        else ("drain",)
        if path.endswith(" claim")
        else (),
    )
    events = (("source.subscribed", src),) if src else ()
    foreground = None
    if path.endswith(" claim"):
        events += (("work.claimed", topic, name, opts.lane, "owner"),)
    elif path == "pr link-issues":
        issues = tuple(
            dict.fromkeys(address(project, "issue", i, opts.board) for i in opts.issues)
        )
        if len(issues) > 64:
            raise Failure("BUDGET", bound=64)
        events += tuple(
            ("source.subscribed", s) for i in issues if (s := topics.source(layers, i))
        )
        events += (("issues.linked", topic, issues, name),)
    else:
        if path == "pr ready":
            snapshot.preflight(scope, seat)
        foreground = action
    if path == "pr merge" or (path == "pr ready" and snapshot.preview):
        policy = project["review"]
        scope = replace(
            scope, review=(policy["required"], policy["independent"]), head=head
        )
    return replace(
        request, plan=ResultPlan(events=events, scope=scope, foreground=foreground)
    )


def handle(call, snapshot):
    return call.args[0].plan


def tests_snapshot(handler, call, snapshot):
    plan = handler(call, snapshot)
    topic = call.args[0].address
    head, failed = snapshot.failed_checks(topic)
    from . import broker_report

    plan.result[0].extend(broker_report.reruns(snapshot.facts(topic), head))
    return replace(plan, result=(plan.result, topic, head, failed, call.dry_run))


def render_tests(services, result):
    body, topic, head, failed, preview = result
    source = topics.source(services.layers, topic)
    lines = [f"Test details · head {head or 'unknown'}"]
    if failed and not preview:
        provider = services.layers.providers[source.provider] if source else None
        read = getattr(provider, "test_details", None)
        if read:
            lines.extend(read(source.repo, head, failed))
        else:
            lines.extend(row["url"] for row in failed if row.get("url"))
    body[0][:0] = lines
    return report.render(services, body)


def render_issues(services, result):
    if not isinstance(result, dict):
        return result
    data = result.copy()
    first = data.pop("_first", data["total"])
    reason = data.pop("_reason", "")
    if services.structured:
        return data
    count = str(first) if first == data["total"] else f"{first}→{data['total']}"
    status = "complete" if data["complete"] else "partial · " + reason
    lines = [f"issue list · {data['repo']} · board:{data['board']} · "
             f"{data['listed']} of {count} open issues · {status}"]
    for row in data["issues"]:
        lines.append(" · ".join([f"#{row['number']}", row["title"], *row["labels"]]))
    if "next" in data:
        lines.append("Continue with: " + data["next"])
    return "\n".join(lines)


def export(services, result):
    body = report.render(services, result)
    return "# Private PR report\n\n" + "\n".join(
        "    " + line for line in body.splitlines()
    )


def publication(services, result):
    from . import test_broker
    return test_broker.render(services, result)


def backfill(call, receipt, layers):
    action = call.args[0].plan.foreground
    if not layers["runtime"]["test_broker"]["backfill"] or action.params.get("draft"):
        return None
    topic = receipt["proof"] if call.path == "pr create" else receipt["subject"]
    number = topic.split("#")[-1].removeprefix("pr:")
    return number, "--verified", "--head", receipt["head"], "--backfill"


class Commands:
    def __init__(self, owner, paths):
        self.id, self.paths = owner, paths

    def register(self, registry):
        if self.id == "test-broker":
            for trigger in ("pr create", "pr ready", "pr approve", "pr request-changes"):
                registry.follow(trigger, backfill)
        for path in self.paths:
            if path not in ECHO:
                raise ValueError("No echo declared for " + path)
            handler = handle
            render = {"issue list": render_issues, "pr tests publish": publication}.get(path)
            if path in ("pr export", "pr tests"):
                handler = registry.commands["report"][2]
                if path == "pr tests":
                    handler = partial(tests_snapshot, handler)
                    render = render_tests
                else:
                    render = export
            registry.command(
                path,
                "read" if path in READS else "write",
                handler,
                parse=partial(parse, path),
                render=render,
                group=path == "pr tests",
            )


PLUGINS = (
    Commands(
        "pr",
        [
            "pr " + v
            for v in (
                "create",
                "claim",
                "ready",
                "merge",
                "review",
                "approve",
                "request-changes",
                "diff",
                "tests",
                "link-issues",
                "export",
            )
        ],
    ),
    Commands("issue", ["issue " + v for v in ("list", "view", "triage", "claim")]),
    Commands("test-broker", ["pr tests publish"]),
)
