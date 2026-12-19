"""Pure recommendations over a repository snapshot. No claims or forge writes."""

from collections import Counter, defaultdict
from hashlib import sha256
from json import dumps

from aos.observe import trace

from . import landing

STALL = 30 * 60
_READY_TESTS = {"passed", "not-required"}


def _attention(row, priority, summary, action, recipient=None):
    decision = {
        "priority": priority,
        "summary": summary,
        "next": action,
        "recipient": recipient,
    }
    # Time passing alone must not defeat suppression between reminders.
    key = dumps([row["pr"], row["head"], row["target"], decision], sort_keys=True)
    decision["id"] = sha256(key.encode()).hexdigest()[:20]
    row["attention"].append(decision)


def _deadline(row, at):
    if row["next_at"] is None or at < row["next_at"]:
        row["next_at"] = at


def _review(row, scheduler, delayed, routed):
    openings = row["openings"]
    final = row.get("policy", {}).get("final", {})
    ordinary = set(openings) - final.keys() - {"cold"}
    active = Counter()
    for reader, kind in row.get("active", ()):
        if row.get("availability", {}).get(reader) == "ended":
            _attention(
                row,
                0,
                f"{reader} ended during {kind} review",
                "Inspect unpublished work before replacing the reader",
                scheduler,
            )
        else:
            active[kind] += 1
    pending = {
        k: n - active[k]
        for k, n in openings.items()
        if n > active[k] and (not ordinary or k in ordinary)
    }
    if not pending:
        return
    if not ordinary and delayed:
        row["concerns"].append("Defer final review and expensive validation")
        return

    returning = {
        r["agent"]
        for r in row.get("history", ())
        if r.get("action") == "verdict" and r.get("coverage") == "declared"
    }
    busy = {a for a, _ in row.get("active", ())}
    while pending:
        kind = min(pending)
        cold = kind == "cold" or final.get(kind, {}).get("phase") == "cold"
        kinds = sorted(
            k
            for k in pending
            if (k == "cold" or final.get(k, {}).get("phase") == "cold") == cold
        )
        candidates = []
        if not cold:
            for c in row.get("candidates", ()):
                agent = c["agent"]
                if (
                    agent in busy
                    or agent in (row.get("author"), row["owner"], "unknown")
                    or not c.get("qualified")
                    or kind not in c["kinds"]
                ):
                    continue
                status = row.get("availability", {}).get(
                    agent, c.get("availability", "unknown")
                )
                load = c.get("load", 0) + routed[agent]
                if status != "available" or load >= c.get("capacity", 1):
                    row["concerns"].append(
                        f"{agent} {status if status != 'available' else 'busy'}"
                    )
                    continue
                scope = [
                    k
                    for k in kinds
                    if k in c["kinds"]
                    and agent not in row.get("approved", {}).get(k, ())
                ]
                if kind in scope:
                    candidates.append(
                        (-len(scope), agent not in returning, load, agent, scope)
                    )
        recipient = scheduler
        if candidates:
            _, _, _, recipient, kinds = min(candidates)
            busy.add(recipient)
            routed[recipient] += 1
            verb = "Resume" if recipient in returning else "Route to"
            instruction = f"{verb} {recipient}"
        else:
            instruction = (
                "Start a fresh qualified session"
                if cold
                else "Find a qualified reviewer"
            )
        if (
            row.get("native_approvals")
            or row.get("head_review_comments")
            or row.get("discussion_comments")
        ):
            instruction = (
                "Verify external reviews against the head and policy. "
                "Plain comments grant no credit. Record any accepted merge exception "
                'with --override "<reason>". For AOS signoff · ' + instruction
            )
        count = 1 if candidates else min(pending[k] for k in kinds)
        flags = "".join(f" --kind {k}" for k in kinds) + (" --cold" if cold else "")
        _attention(
            row,
            1,
            f"{count} × {'fresh final' if cold else 'review'} {', '.join(kinds)}",
            f"{instruction} · aos pr review {row['pr']}{flags}",
            recipient,
        )
        for k in kinds:
            pending[k] -= count
            if not pending[k]:
                del pending[k]


def _scope(row, latest):
    direct = [r for r in latest if r.get("pr") == row["pr"]]
    issues = set(row.get("issues", ()))
    for r in direct:
        if r["action"] in ("plan", "group"):
            issues.update(r.get("issues", ()))
    row["issues"] = sorted(issues)
    groups = [
        r for r in latest if r["scope"] == "issues" and issues.intersection(r["issues"])
    ]
    row["lane"] = next(
        (r["lane"] for r in reversed(groups + direct) if r.get("lane")), row.get("lane")
    )
    fleet = [r for r in latest if r["scope"] == "fleet"]
    lane = [r for r in latest if r["scope"] == "lane" and r["lane"] == row["lane"]]
    return fleet + lane + groups + direct


def _freeze(row, record, now):
    kind = record["action"]
    cutoff = record["until"]
    if kind == "drain" and now < cutoff:
        row["draining"] = True
        _deadline(row, cutoff)
        _attention(
            row,
            0,
            f"Drain by {record.get('setter', 'unknown')} until {cutoff}",
            "Finish active work only. Do not start new assignments.",
        )
        row["concerns"].append(f"Draining until {cutoff}, no new assignments")
        return
    row["held"] = True
    due = record.get("review_at", cutoff)
    setter = record.get("setter")
    user = (
        record.get("user")
        or not setter
        or setter == "unknown"
        or row.get("availability", {}).get(setter) == "ended"
    )
    contact = "initiating user" if user else setter
    if now < due:
        _deadline(row, due)
    _attention(
        row,
        0,
        f"{kind} by {setter or 'unknown'} at {record['at']} · {record['scope']} · {record.get('condition', 'unspecified')} · review at {due}",
        f"Contact {contact} before resuming automation",
        None,
    )
    if now >= due:
        row["attention"][-1]["summary"] += " · review due"
        row["attention"][-1]["id"] += ":due"


def _project(source, latest, merged, now):
    row = dict(
        source,
        attention=[],
        rulings={},
        concerns=[],
        held=False,
        draining=False,
        deferred=False,
        position=None,
        queue_position=None,
        next_at=None,
        priority=1,
    )
    row["age"] = max(0, int(now - row["ready_at"]))
    records = _scope(row, latest)
    assignments = {}
    depends = set()
    for r in records:
        action = r["action"]
        if action == "queue":
            row["queue"] = r
        if action in ("plan", "group"):
            depends.update(r.get("depends", ()))
        if action in ("assign", "handoff"):
            assignments[r["role"]] = r
        if action in ("hold", "pause", "drain"):
            _freeze(row, r, now)
        if (
            action == "defer"
            and now < r["until"]
            and not merged.intersection(r.get("depends", ()))
        ):
            row["deferred"] = True
            _deadline(row, r["until"])
            _attention(
                row,
                2,
                f"Deferred · {r.get('condition', 'wait')} until {r['until']}",
                "Reconsider on condition or deadline",
                r.get("setter"),
            )
            row["attention"][-1]["deferred_until"] = r["until"]
        if action == "ruling":
            due = r["until"]
            if r.get("decision") or now >= due:
                outcome = r.get("decision", r["default"])
                row["rulings"][r["topic"]] = outcome
            else:
                _deadline(row, due)
                _attention(
                    row, 1, r["topic"], f"Default {r['default']} at {due}", r["owner"]
                )
        if "priority" in r:
            row["priority"] = r["priority"]
    row["depends"] = sorted(depends - merged)
    row["assignments"] = {role: r["owner"] for role, r in assignments.items()}
    row["owner"] = row["assignments"].get("owner", row.get("owner"))
    return row, assignments


def _monitor(row, assignments, now):
    progress = row.get("progress_at") or row["ready_at"]
    availability = row.get("availability", {})
    roles = row["assignments"]
    lead = roles.get("lead")
    director = roles.get("director")
    extended = False
    for role, r in assignments.items():
        worker = r["owner"]
        state = availability.get(worker, "unknown")
        due = r["until"]
        if progress > r["at"]:
            due = max(due, progress + STALL)
        if state != "ended" and now < due:
            _deadline(row, due)
            continue
        if state == "active" and now < due + STALL:
            extended = True
            _deadline(row, due + STALL)
            _attention(
                row,
                2,
                f"{worker} active · extended once",
                f"Inspect at {due + STALL}",
                row["owner"],
            )
            continue
        if now < due + STALL and state != "ended":
            _deadline(row, due + STALL)
        superior = (
            [row["owner"], lead, director]
            if role not in ("owner", "lead", "director")
            else {"owner": [lead, director], "lead": [director], "director": []}[role]
        )
        if now >= due + STALL and state != "ended":
            superior = [director] if role != "director" else []
        recipient = next(
            (
                a
                for a in superior
                if a and a != worker and availability.get(a) != "ended"
            ),
            None,
        )
        _attention(
            row,
            0,
            f"{role} {worker} {state} · progress due {due}",
            "Inspect unfinished work and outstanding writes before reassignment",
            recipient,
        )

    return extended


def _recommend(row, assignments, now, overlap, routed):
    if row["held"] or row["deferred"]:
        return
    extended = _monitor(row, assignments, now)
    before = len(row["attention"])
    owner = row["owner"]
    roles = row["assignments"]
    coordinator = roles.get("coordinator")
    if row.get("availability", {}).get(coordinator) == "ended":
        coordinator = None
    scheduler = coordinator or owner
    status = f"aos pr status {row['pr']}"
    if row["draft"]:
        if not assignments and not owner:
            _stall(row, now, scheduler, status)
        return
    if row["draining"] and row["openings"] and not row.get("active"):
        return
    if row.get("rechecks") and not row["conflict"] and row["tests"] != "failed":
        for check in row["rechecks"]:
            if [check["reader"], check["kind"]] not in row.get("active", ()):
                _attention(
                    row,
                    1,
                    f"Correction ready · {check['kind']}",
                    check["next"],
                    scheduler,
                )
    elif row["conflict"] or row["findings"] or row["tests"] == "failed":
        problems = []
        if row["conflict"]:
            problems.append("conflict")
        if row["findings"]:
            problems.append("changes requested")
        if row["tests"] == "failed":
            problems.append("failed tests")
        _attention(row, 0, ", ".join(problems), status, roles.get("implementer", owner))
    elif row["depends"]:
        _attention(
            row,
            2,
            f"Waiting for {row['depends']}",
            "Inspect dependencies before landing",
            scheduler,
        )
    else:
        if row["openings"] and not row["draining"]:
            _review(row, scheduler, overlap, routed)
        if len(row["attention"]) == before:
            if overlap and not row["signoff"] and not row.get("active"):
                _attention(row, 2, "Deferred for overlap", status, scheduler)
            elif not row["signoff"]:
                _attention(
                    row,
                    2 if row.get("active") else 1,
                    "Review in progress"
                    if row.get("active")
                    else "Review evidence uncertain",
                    status,
                    scheduler,
                )
            elif row["tests"] not in _READY_TESTS:
                _attention(
                    row,
                    2 if row["tests"] == "pending" else 1,
                    f"Tests {row['tests']}",
                    f"aos pr tests {row['pr']}",
                    owner,
                )
            elif row["position"] == 1 or row["queue_position"] == 1:
                request = row.get("queue")
                recipient = roles.get("landing", owner)
                if request:
                    recipient = (
                        request.get("owner")
                        if request["auto"]
                        else request.get("setter")
                    )
                    if all(
                        row.get(k) == request[k] for k in ("repo", "head", "target")
                    ):
                        status = landing.command(request)
                    else:
                        row["concerns"].append(
                            "Queued revision changed. Inspect before resubmitting."
                        )
                _attention(
                    row,
                    1,
                    "First for landing · recheck live facts",
                    status,
                    recipient,
                )
            else:
                _attention(row, 2, "Waiting for landing", status, owner)
    if row["tests"] == "missing" and not row["signoff"] and not overlap:
        _attention(row, 1, "Tests missing", f"aos pr tests {row['pr']}", owner)
    if not extended:
        _stall(row, now, scheduler, status)


def _stall(row, now, scheduler, status):
    roles = row["assignments"]
    due = (row.get("progress_at") or row["ready_at"]) + STALL
    if now < due:
        _deadline(row, due)
    elif not row["draining"] and not any(a["priority"] == 0 for a in row["attention"]):
        escalated = now >= due + STALL
        if not escalated:
            _deadline(row, due + STALL)
        recipient = (
            roles.get("director") if escalated else roles.get("lead") or scheduler
        )
        _attention(
            row,
            0,
            "Stalled · inspect progress"
            if not escalated
            else "Stalled · escalate to director or initiating user",
            status,
            recipient,
        )


def current(records):
    """Keep the last revision of each subject in actual replay order."""
    latest = {}
    for record in records:
        key = record["subject"]
        latest.pop(key, None)
        latest[key] = record
    return list(latest.values())


def schedule(rows, records, *, now: float) -> list[dict]:
    """Return all open work in priority order, retaining original readiness age."""
    latest = current(records)
    merged = {r["pr"] for r in rows if r.get("merged")}
    work = [
        _project(r, latest, merged.union(r.get("merged_dependencies", ())), now)
        for r in rows
        if not r.get("merged")
    ]
    work.sort(
        key=lambda item: (item[0]["priority"], item[0]["ready_at"], item[0]["pr"])
    )
    paths = defaultdict(lambda: defaultdict(list))
    positions = Counter()
    queued = Counter()
    routed = Counter()
    for row, assignments in work:
        target = (row.get("repo"), row["target"])
        previous = paths[target]
        overlap = sorted({n for path in row["paths"] for n in previous[path]})
        if overlap:
            row["concerns"].append(
                "Possible overlap with " + ", ".join(f"#{n}" for n in overlap)
            )
        if row["depends"]:
            row["concerns"].append(f"Dependencies unresolved {row['depends']}")
        if not (
            row["draft"]
            or row["held"]
            or row["deferred"]
            or row["depends"]
            or row["conflict"]
            or row["findings"]
            or row["tests"] not in _READY_TESTS
            or not row["signoff"]
        ):
            positions[target] += 1
            row["position"] = positions[target]
            request = row.get("queue")
            if (
                request
                and request["auto"]
                and request.get("owner")
                and request["method"] in landing.METHODS
                and request["owner"] == landing.executor(row)
                and all(
                    row.get(key) == request[key] for key in ("repo", "head", "target")
                )
            ):
                queued[target] += 1
                row["queue_position"] = queued[target]
                trace.event(
                    "scheduler.queue_position",
                    pr=row["pr"],
                    queue_position=row["queue_position"],
                )
        _recommend(row, assignments, now, overlap, routed)
        row["attention"].sort(key=lambda a: a["priority"])
        row["concerns"] = list(dict.fromkeys(row["concerns"]))
        if not (row["depends"] or row["held"] or row["deferred"]):
            for path in row["paths"]:
                previous[path].append(row["pr"])
    return [row for row, _ in work]
