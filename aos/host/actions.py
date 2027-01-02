"""The originating invocation owns dispatch. Recovery has only inspect rights."""

from contextlib import closing
from dataclasses import replace
import time
import json
from aos.core.actions import ConfirmedReview
lazy from aos.core import verdicts
from aos.core import mail, observed, plans, sync, claims, reports, seats, topics
from aos.core.store import Failure
from aos.sdk import ResultPlan, Outcome
from .sync import Sender


def apply_step(store, kind, *args, actor, operator=False, call=None):
    plan = ResultPlan(events=((kind, *args),))
    return store.write(
        lambda tx: plans.apply(tx, plan), actor=actor, operator=operator, call=call
    )


def inspect(store, adapter, op, policy, reader=None):
    attempt = sync.latest(store.db, op)
    row = store.db.execute("SELECT * FROM actions WHERE id=?", (op,)).fetchone()
    if not row or not attempt or row["provider"] != adapter.id:
        raise Failure("USAGE")
    if attempt.status not in ("uncertain", "started"):
        receipt = dict(attempt=op, status=attempt.status, subject=row["subject"])
        if attempt.status == "confirmed":
            prior = store.db.execute(
                "SELECT detail FROM workflow WHERE operation=? AND category='review'",
                (op,),
            ).fetchone()
            if prior:
                detail = json.loads(prior[0])
                receipt.update(
                    head=row["head"],
                    verdict=detail["verdict"],
                    url=detail["url"],
                    proof=detail["proof"],
                )
                comment_form(receipt, json.loads(attempt.intent))
        return receipt
    try:
        outcome = adapter.inspect_action(attempt)
    except Exception:
        outcome = Outcome("uncertain", "inspection unavailable")
    outcome, status, completed, ended = apply_step(
        store, "action.finished", attempt, outcome, policy, True, reader, actor=row["actor"]
    )
    return result(op, status, outcome, row["subject"], attempt, completed, ended, inspecting=True)


def result(op, status, outcome, topic, attempt, completed, notes=(), *, inspecting=False):
    receipt = dict(attempt=op, status=status, subject=topic, proof=outcome.proof)
    if notes:
        receipt["notes"] = list(notes)
    if completed:
        receipt["completed"] = completed
    intent = json.loads(attempt.intent)
    params = intent["params"]
    hint = "aos report " + topic
    if params.get("mode") == "verified":
        if status == "absent":
            hint = f"aos {intent['kind']} {topic.split('#')[-1].removeprefix('pr:')} --verified --head {intent['head']}"
        receipt.update(head=intent["head"], published=params["records"], skipped=params["skipped"],
                       other_heads=params["other_heads"], missing=params["missing"],
                       evidence_url=outcome.url, unchanged=outcome.proof.endswith(" · unchanged"))
    if status != "confirmed":
        message = f"{topic} · {status} · {outcome.proof}. Nothing queued."
        if status in ("uncertain", "stale"):
            hint = f"aos {intent['kind']} --inspect {op}"
            if inspecting and status == "uncertain":
                target = {"issue triage": "issue", "pr tests publish": "commit"}.get(intent["kind"], "PR")
                message += (f" Check the {target} on GitHub. Once you know the outcome, "
                            f"run aos inbox resolve {op} to close the attempt locally without resending.")
        raise Failure(
            {"absent": "UNAVAILABLE", "rejected": "REJECTED"}.get(status, "UNCERTAIN"),
            **receipt,
            message=message,
            next=hint,
        )
    if intent["evidence"] == "created":
        receipt.update(head=outcome.head)
    if intent["evidence"] == "ready":
        receipt.update(head=intent["head"], observed_head=outcome.observed_head or intent["head"])
    if intent["evidence"] == "review":
        receipt.update(head=intent["head"], verdict=intent["verdict"], url=outcome.url)
        comment_form(receipt, intent)
    return receipt


def comment_form(receipt, intent):
    if intent["params"].get("as_comment"):
        receipt.update(form="comment", account=intent["account"])


def preview(host, action):
    """What a dry run can say from local data about the form of a review."""
    form = getattr(host.providers.get(action.provider), "review_form", None)
    return form(action, reports.pr_author(host.store.db, action)) if form else []


def warn_receipt(receipt, warnings):
    warnings.extend(receipt.pop("notes", ()))
    if (observed := receipt.get("observed_head")) and observed != receipt["head"]:
        warnings.append(f"head moved to {observed} during ready · readiness covers {receipt['head']} only")
    if receipt.get("form") == "comment":
        warnings.append(f"Published as a review comment, because {receipt['account']} opened the PR · "
                        "AOS records changes_requested · GitHub does not enforce it")


def recover(store, adapter, op, policy, reserved=None):
    """A bounded duty may only inspect a previously dispatched attempt."""
    holder = claims.identity()
    lease = store.write(
        lambda tx: claims.acquire(tx, "inspect", op, holder, policy.lease, reserved)
    )
    if not lease:
        return
    try:
        inspect(store, adapter, op, policy)
    except Failure as exc:
        if exc.code not in ("UNCERTAIN", "REJECTED", "UNAVAILABLE"):
            raise
    finally:
        store.write(lambda tx: lease.renew(tx.db, 0))


def closures(host, receipt, warnings, told_seat):
    """Observe only after the merge is durably confirmed and the lock is released."""
    if receipt["status"] != "confirmed":
        return receipt
    db = host.store.db
    action = db.execute("SELECT head,target,mismatched_target FROM actions WHERE id=?",
                        (receipt["attempt"],)).fetchone()
    linked, facts, _ = reports.issue_sets(db, receipt["subject"], action["head"])
    closing = set(facts.get("closing") or ())
    receipt["closing"] = facts.get("closing")
    repos = topics.repositories(host.layers["project"])
    target = action["mismatched_target"] or action["target"]
    other = facts.get("default_branch") and target != facts["default_branch"]
    observations = {issue: ("unknown", None) for issue in sorted(linked | closing)}
    if not observations:
        receipt["issues"] = {}
        return receipt
    deadline = time.monotonic() + min(host.policy.request, 5)
    pending = [i for i in observations if not reports.external_issue(i, repos)]

    def version(db, issue):
        row = db.execute("SELECT version FROM topics WHERE id=?", (issue,)).fetchone()
        return row[0] if row else None

    versions = {issue: version(db, issue) for issue in pending}
    repositories = {}
    for delay in (0, 1, 2):
        if not pending or time.monotonic() + delay >= deadline:
            break
        time.sleep(delay)
        for issue in pending:
            try:
                source = topics.source(host.layers, issue)
                reader = (
                    getattr(host.providers.get(source.provider), "issue_state", None)
                    if source
                    else None
                )
                if reader and time.monotonic() < deadline:
                    observations[issue] = reader(source, deadline, repositories)
            except (Failure, OSError, ValueError):
                observations[issue] = "unknown", None
        if other:
            break
        pending = [issue for issue in pending if observations[issue][0] == "open"]
    issues = {issue: state for issue, (state, _) in observations.items()}
    receipt["issues"] = issues
    if any(state != "unknown" for state, _ in observations.values()):
        def record(tx):
            ended = []
            updates = {}
            for issue, (state, ended_at) in observations.items():
                if state == "unknown":
                    continue
                # A poll may have closed the issue while the receipt was reading GitHub.
                if state == "open" and version(tx.db, issue) != versions[issue]:
                    continue
                ended += observed.record_head(tx, issue, "", state=state, told_seat=told_seat)
                if issue in linked:
                    updates[issue] = state, ended_at
            completed = seats.observe_endpoints(tx, updates, operation=receipt["attempt"])
            return completed, mail.receipt_notes(ended, told_seat)

        try:
            completed, notes = host.store.write(record)
            warnings.extend(notes)
            if completed:
                receipt.setdefault("completed", []).extend(completed)
        except Failure as exc:
            # The merge already committed. Inspection can repeat these reads safely.
            warnings.append(
                f"Merge confirmed · linked assignment update failed ({exc.code}). "
                f"Run aos pr merge --inspect {receipt['attempt']}"
            )
    for issue, state in issues.items():
        label = "Linked" if issue in linked else "Closing"
        if issue in linked and issue in closing:
            label = "Linked and closing"
        parts = [f"{label} {issue}"]
        if issue not in linked:
            parts.append("not linked")
        excluded = issue not in closing and facts.get("closing_complete")
        if excluded:
            parts.append("not closing")
        if other and issue in closing:
            parts.append("not expected to close")
        if external := reports.external_issue(issue, repos):
            parts.append(external)
        if state == "open":
            parts.append("still open (expected)" if excluded or other else "still open")
        else:
            parts.append("closed" if state == "closed" else "closure unknown")
        warnings.append(" · ".join(parts))
    return receipt


def merge_receipt(host, receipt, warnings, reader, *, told_seat=None):
    from aos.core import waits

    closures(host, receipt, warnings, told_seat)
    store = host.store
    if reader and receipt["status"] == "confirmed" and not waits.holds_work(
        store.db, reader, store.routing.assignment_role
    ):
        warnings.append("HOLDS nothing")


def run(host, call, action, apply, warnings):
    """Return the receipt and, only for a fresh dispatch, its bound seat token."""
    store, policy = host.store, host.policy
    adapter = host.providers.get(action.provider)
    if not adapter:
        raise Failure("UNAVAILABLE", message="Provider unavailable. Nothing queued.")
    if action.inspect:
        row = store.db.execute(
            "SELECT action FROM actions WHERE id=?", (action.inspect,)
        ).fetchone()
        if not row or row[0] != action.kind:
            raise Failure("USAGE")
        reader = None if call.operator else call.seat
        receipt = inspect(store, adapter, action.inspect, policy, reader)
        warn_receipt(receipt, warnings)
        if action.lock:
            merge_receipt(host, receipt, warnings, reader)
        return receipt, None
    if action.kind not in getattr(adapter, "actions", ()):
        raise Failure(
            "UNSUPPORTED",
            message="Provider lacks the requested action or atomic SHA support",
        )
    if action.kind == "pr approve" and (
        check := getattr(adapter, "check_approval", None)
    ):
        check(action, reports.pr_author(store.db, action))
    initial = adapter.candidate(action)
    for field in ("head", "target", "resource"):
        if getattr(action, field) and getattr(action, field) != initial[field]:
            if field == "head" and action.params.get("mode") == "verified":
                raise Failure("CONFLICT", message="Expected head changed. Refresh before retrying",
                              moved=initial[field])
            raise Failure(
                "CONFLICT", message=f"Expected {field} changed. Refresh before retrying"
            )
    action = replace(action, **initial)
    if action.lock:
        warnings.extend(reports.issue_lines(
            store.db, action.topic, action.head, topics.repositories(host.layers["project"]),
            preflight=True, target=action.target,
        ))
        previous = store.db.execute(
            "SELECT head FROM topics WHERE id=?", (action.topic,)
        ).fetchone()
        if previous and previous[0] and previous[0] != action.head:
            warnings.append(
                f"head changed since evidence (approval/tests are for {previous[0]})"
            )
    if action.lock or action.kind == "pr ready":
        project = host.layers["project"]
        test_hint = None
        if action.kind == "pr ready" and not host.layers["runtime"]["test_broker"]["backfill"]:
            target = action.topic if "#" in action.topic else action.topic.removeprefix("pr:")
            board = f" --board {action.board}" if action.board != project["board"] else ""
            test_hint = (f"Next: aos pr tests publish {target}{board} --head {action.head} "
                         "(add --verified or --state STATE)")
        warnings.extend(
            reports.missing(
                store.db, action.topic, action.head, require_ready=action.kind != "pr ready",
                test_hint=test_hint, **project["review"],
            )
        )
        reports.requests_first(warnings)
    deadline = time.monotonic() + policy.lease
    r = store.write(
        lambda tx: apply(tx, foreground=(action, deadline)),
        actor=call.seat,
        operator=call.operator,
        call=call.correlation,
    )
    if action.evidence == "review":
        # Only the reservation knows the operation, and the seat of a session's first command.
        body = verdicts.stamp(action.verdict, r.token.seat, r.operation, action.params["body"],
                              native=not action.params.get("as_comment"))
        r = replace(r, action=replace(action, params=dict(action.params, body=body)))
    context = dict(actor=r.token.seat, operator=call.operator, call=call.correlation)
    attempt = None
    # What the dispatch transaction already did. A failure must still name it.
    notes = []
    noted = lambda: {"notes": notes} if notes else {}
    try:
        with closing(Sender(adapter)) as sender:
            if r.refresh and adapter.candidate(action, deadline=r.deadline) != initial:
                raise Failure(
                    "CONFLICT",
                    message="Candidate identity, head or target changed before dispatch",
                )
            started = apply_step(
                store, "action.started", r, sender.identity, policy, **context
            )
            if isinstance(started, ConfirmedReview):
                verify = getattr(adapter, "review_active", None)
                if not verify or verify(action, started.detail, r.deadline):
                    warnings.append("Already confirmed at this head")
                    return dict(
                        attempt=started.operation,
                        status="confirmed",
                        subject=action.topic,
                        head=action.head,
                        verdict=action.verdict,
                        url=started.detail["url"],
                        proof=started.detail["proof"],
                    ), None
                # Repeat the dispatch fences, bypassing only the dismissed operation.
                started = apply_step(
                    store,
                    "action.started",
                    replace(r, dismissed=started.operation),
                    sender.identity,
                    policy,
                    **context,
                )
                if isinstance(started, ConfirmedReview):
                    raise Failure(
                        "CONFLICT", message="New review recorded during verification"
                    )
            attempt, notes = started
            sync.check_send(store.db, attempt, policy, None)
            outcome = sender.push(attempt, b"")
    except Exception as exc:
        if attempt is not None:
            raise Failure(
                "UNCERTAIN",
                attempt=r.operation,
                message="Dispatch token issued. Inspect before retrying",
                next=f"aos {call.path} --inspect {r.operation}",
                **noted(),
            ) from exc
        apply_step(store, "action.released", r, **context)
        raise
    try:
        outcome, status, completed, ended = apply_step(
            store, "action.finished", attempt, outcome, policy, False,
            None if call.operator else r.token.seat, **context
        )
    except Failure as exc:
        raise Failure(
            "UNCERTAIN",
            attempt=r.operation,
            message="Dispatch started. Inspect the attempt before retrying",
            next=f"aos {call.path} --inspect {r.operation}",
            **noted(),
        ) from exc
    receipt = result(
        r.operation, status, outcome, action.topic, attempt, completed, [*notes, *ended]
    )
    warn_receipt(receipt, warnings)
    if action.lock:
        # The receipt reports issue closures even when the caller omitted --head.
        reader = None if call.operator else r.token.seat
        merge_receipt(host, receipt, warnings, reader, told_seat=reader)
    return receipt, r.token
