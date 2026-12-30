"""The report owns ordering and output. Contributors share a read snapshot."""

from dataclasses import dataclass, replace
import time
lazy from aos.core import topics, polling, reports
lazy from . import broker_report
from aos.core.store import Failure
from aos.sdk import Request, ResultPlan


HINTS = {
    "pr": "pr:<N>",
    "issue": "issue:<N>",
    "board": "board:<name>",
    "lane": "lane:<name>",
    "seat": "@<alias>",
}


@dataclass(frozen=True)
class Report(Request):
    address: str = ""
    lanes: tuple = ()
    leads: tuple = ("director", "coordinator")
    review: tuple = ()
    accounts: tuple = ()
    repos: tuple = ()
    freshness: float = 120
    grace: float = 120
    compact: bool = False
    handoff: bool = False
    budget: int = 65536


def prepare(request, snapshot, layers, seat):
    project = layers["project"]
    addr = topics.resolve(project, request.address)
    lanes = project["boards"].get(addr.removeprefix("board:"), {}).get("lanes", ())
    return replace(
        request,
        address=addr,
        lanes=tuple(lanes),
        leads=tuple(project["routing"][key] for key in ("board", "lane")),
        review=(project["review"]["required"], project["review"]["independent"]),
        accounts=tuple((role, spec["account"]) for role, spec in layers["runtime"]["roles"].items()
                       if spec.get("account")),
        repos=topics.repositories(project),
        grace=layers["machine"]["listener_grace"],
        freshness=2 * layers["machine"]["poll_seconds"],
        budget=project["read_budget"],
    )


def parse(words, board="main"):
    if words == ["--help"]:
        from aos.arguments import argument_parser

        parser = argument_parser(prog="aos report")
        parser.add_argument("address", help="board:<name>, lane:<name>, pr:<n>, issue:<n> or @<alias>")
        parser.add_argument("--verbose", action="store_true", help="Include settled board or lane work")
        parser.add_argument("--handoff", action="store_true", help="Include board handoff details")
        parser.parse_args(words)
    handoff = len(words) == 2 and words[1] == "--handoff"
    if handoff and not words[0].startswith("board:"):
        raise Failure("USAGE", message="--handoff needs a board address, such as board:main")
    group = bool(words and words[0].startswith(("board:", "lane:")))
    verbose = group and len(words) == 2 and words[1] == "--verbose"
    if not handoff and not verbose and len(words) != 1:
        raise Failure(
            "USAGE",
            message="aos report <address>\nAddresses: board:<name>, lane:<name>, "
            "pr:<n>, issue:<n>, @<alias>. With several repos: pr:<owner>/<repo>#<n>.",
            next="aos report board:" + board,
        )
    return Report(prepare=prepare, address=words[0], handoff=handoff, compact=group and not (verbose or handoff))


def work(snapshot, req, providers):
    omitted = {}
    assignments, obligations, seats = snapshot.coordination(
        req.address, req.grace, req.leads, omitted if req.compact else None)
    lines = ["Lanes · " + ", ".join(req.lanes)] if req.lanes else []
    if req.address.startswith("board:"):
        lines.extend(snapshot.unreachable(req.address[6:]))
    for name, rows, groups in (
        ("Assignments and claims by topic" if req.compact else "Assignments and claims",
         assignments, (("assignments", "completed assignment scope"), ("withdrawn", "withdrawn assignment scope"))),
        ("Open obligations and questions", obligations, ()),
        ("Seats and waits", seats, (("seats", "retired seat"),)),
    ):
        counts = [(omitted[key], label) for key, label in groups if key in omitted]
        lines.append(name + " · " + str(len(rows) + sum(hidden for hidden, _ in counts)))
        lines.extend(rows)
        for hidden, label in counts:
            lines.append(reports.CompactCount(f"{hidden} {label}{'s' if hidden != 1 else ''} · aos report {req.address} --verbose"))
    return lines


def remote(snapshot, req, providers):
    slot = "forge" if req.address.startswith("pr:") else "tracker"
    if slot not in providers:
        return ["Gap · missing " + slot + " provider"]
    facts = snapshot.facts(req.address)
    lines = []
    head = next((v.get("head") for k, v in facts if k == "state"), None)
    for kind, values in facts:
        if kind in ("review", "check") and (not head or head != values.get("head")):
            continue
        if kind in ("state", "review", "check"):
            lines.append(
                kind
                + " · "
                + " · ".join(f"{key}={value}" for key, value in values.items() if key not in ("closing", "closing_complete", "default_branch", "description"))
            )
        elif kind == "ambiguous":
            lines.append("Inspect ambiguous marker · " + values["remote_id"])
    if not any(k == "state" for k, v in facts):
        lines.append("Gap · " + providers[slot] + " state unavailable")
    return lines


def health(snapshot, req, providers):
    feeds, rows, uncertain = snapshot.health(req.address, providers)
    now = time.time()
    lines = []
    until = snapshot.rate_limit()
    if until and any(f["host"] == "github.com" for f in feeds):
        lines.append(polling.notice(until))
    healthy = 0
    for f in feeds:
        age = now - f["observed"] if f["observed"] else None
        if (req.compact and f["coverage"] == "complete" and (f["complete"] or 0) > 0
                and f["complete"] == f["cursor"] and f["failures"] == 0 and not f["error"]
                and age is not None and age >= 0 and (f["idle"] or age <= req.freshness)):
            healthy += 1
            continue
        due = max(f["due"], f["observed"] + f["rest"]) if f["idle"] else f["due"]
        lines.append(
            f"{f['topic']} · coverage {f['coverage']} · last complete {f['complete'] or 'none'} · next poll {max(0, int(due - now))}s"
            + (f" · age {age:.0f}s" if age is not None else "")
            + (" · idle, finished and unfollowed" if f["idle"] else
               " · stale" if age is None or age > req.freshness else "")
            + (
                " · source-down · " + (f["error"] or "unknown error")
                if f["failures"]
                else " · " + f["error"]
                if f["error"]
                else ""
            )
        )
    if healthy:
        lines.append(reports.CompactCount(f"{healthy} healthy source{'s' if healthy != 1 else ''} · aos report {req.address} --verbose"))
    if not feeds and req.address.startswith(("pr:", "issue:")):
        lines.append("Gap · no source subscription")
    stuck = []
    for row in rows:
        if reason := row["reason"]:
            target = row["target"]
            stuck.append(
                f"{row['id']} · {target} · {int(now - row['created'])}s old · {row['attempts']} attempts · stuck · {reason}"
            )
    lines.append(
        f"Unsynced backlog  {len(rows)} messages · {len(stuck)} stuck · oldest {int(now - rows[0]['created']) if rows else 0}s · {sum(r['status'] in ('started', 'uncertain') for r in rows)} uncertain"
    )
    lines.extend(stuck)
    lines.append("Uncertain foreground attempts · " + (", ".join(uncertain) or "none"))
    return lines


class Reports:
    id = "report"

    def register(self, registry):
        registry.hints.update(HINTS)

        def handle(call, snapshot):
            req = call.args[0]
            if snapshot.structured and req.compact:
                req = replace(req, compact=False)
            kind = "seat" if req.address.startswith("@") else req.address.split(":")[0]
            high = snapshot.high()
            if req.handoff:
                now = time.time()
                return ResultPlan(result=(snapshot.handoff(req, now), high, req.budget))
            lines = [req.address + f" · local snapshot {high}"]
            for name, fn in registry.sections[kind].items():
                try:
                    section = fn(snapshot, req, registry.providers)
                    lines.extend([name, *section])
                except (Failure, OSError):
                    lines.append("Gap · " + name + " unavailable")
            if kind == "pr":
                first, *rest = lines
                reports.requests_first(rest)
                lines = [first, *rest]
            return ResultPlan(result=(lines, high, req.budget, req.compact))

        registry.command("report", "read", handle, group=True,
                         place="hub", files=(),
                         parse=lambda words: parse(words, registry.default_board), render=render)
        from . import memory
        registry.command("report session", "read", memory.run,
                         place="hub", files=(),
                         parse=lambda words: memory.parse("report session", words))
        registry.local["report session"] = memory.run
        for kind in HINTS:
            registry.section(kind, "Source health and sync", health)


class CoordinationSections:
    id = "coordination-reports"

    def register(self, registry):
        for kind in HINTS:
            registry.section(kind, "Coordination", work)
            registry.section(
                kind,
                "Workflow",
                lambda snapshot, req, providers: snapshot.workflow(
                    req.address, req.review, req.repos, req.accounts, broker_report.labels, compact=req.compact
                ),
            )


class ProviderSections:
    id = "provider-reports"

    def register(self, registry):
        for kind in ("pr", "issue"):
            registry.section(kind, "Provider facts", remote)


def render(services, result):
    lines, high, budget, *compact = result
    draft = lines if isinstance(lines, dict) else None
    if draft is not None:
        lines = []
    end = len(lines)
    history = services.history(high)
    lines.append(
        "History gaps · "
        + ("unavailable" if history.get("unavailable") else str(history["gaps"]))
    )
    if count := history.get("maintenance_failures"):
        lines.append(
            f"Recorded maintenance failures · {count} · aos events read --type maintenance.failed"
        )
    if draft is not None:
        from .handoff import render_draft
        return render_draft(services, draft, high, budget, lines)
    text = "\n".join(lines)
    if len(text.encode()) > budget:
        suffix = "\nReport truncated"
        if compact and compact[0]:
            # Put history and compact counts before the detail rows that may be cut.
            details = sorted(lines[1:end], key=lambda line: not isinstance(line, reports.CompactCount))
            text = "\n".join([lines[0], *lines[end:], *details])
            budget = max(0, budget - len(suffix.encode()))
        return text.encode()[:budget].decode(errors="ignore") + suffix
    return text


PLUGINS = (Reports(), ProviderSections(), CoordinationSections())
