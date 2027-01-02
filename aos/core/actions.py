"""Reservations and inspection-only operations. No scheduler can dispatch these."""

from dataclasses import dataclass, asdict, field, replace
import json
import time
from aos.sdk import Source
from . import board, claims, mail, seats, sync
lazy from . import observed, topics, verdicts
from .store import Failure, uid


@dataclass(frozen=True)
class Action:
    kind: str
    provider: str
    board: str
    topic: str
    repo: str
    repo_id: int
    account: str
    params: dict
    # What the poll later reports for this command. See aos.core.observed. This is a
    # declaration that tests/test_echo.py checks. Nothing reads it at runtime.
    echo: str = field(kw_only=True)
    named_head: bool = False
    head: str = ""
    target: str = ""
    resource: str = ""
    inspect: str = ""
    lock: bool = False
    refresh: bool = False
    sets_head: bool = False
    verdict: str = ""
    evidence: str = ""
    scoped_head: bool = False
    role_account: bool = False
    creation_feed: Source | None = None

    def __post_init__(self):
        if self.echo not in ("state", "checks", "object", "none"):
            raise ValueError(f"Unknown echo for {self.kind}: {self.echo!r}")


@dataclass(frozen=True)
class Reservation:
    operation: str
    token: object
    generation: int | None
    bypass: bool
    action: Action
    call: object
    deadline: float
    dismissed: str = ""

    @property
    def refresh(self):
        return self.action.refresh


def outstanding(db, action, actor):
    """Find an open attempt that this action could repeat. Reviews of other seats are independent."""
    return db.execute(
        """SELECT a.id FROM actions a JOIN attempts t ON t.operation=a.id
      WHERE a.provider=? AND a.resource=? AND a.action=? AND (?=0 OR a.head=?) AND (t.status IN ('started','uncertain') OR t.quarantine)
      AND (?!='review' OR a.actor IS ?) LIMIT 1""",
        (
            action.provider,
            action.resource,
            action.kind,
            action.scoped_head,
            action.head,
            action.evidence,
            actor,
        ),
    ).fetchone()


def check_outstanding(db, action, actor):
    if prior := outstanding(db, action, actor):
        raise Failure(
            "UNCERTAIN",
            attempt=prior[0],
            message="Inspect the prior attempt before a fresh request",
            next=f"aos {action.kind} --inspect {prior[0]}",
        )


def reserve(tx, actor, action, call, deadline):
    check_outstanding(tx.db, action, actor)
    op = uid()
    generation = None
    bypass = False
    if action.lock:
        held = board.reservation(tx.db, action.board)
        if held:
            if not call.override or held["subject"] == action.topic:
                raise Failure("CONFLICT")
            generation = held["generation"]
            bypass = True
        else:
            event = tx.event("merge.reserved", action.topic, operation=op)
            generation = event["seq"]
            tx.db.execute(
                "INSERT OR REPLACE INTO merge_locks VALUES(?,?,?,?,?,?,?,?,0)",
                (
                    action.board,
                    generation,
                    actor,
                    tx.token.execution,
                    action.topic,
                    op,
                    claims.BOOT,
                    deadline,
                ),
            )
    return Reservation(op, tx.token, generation, bypass, action, call, deadline)


def release(tx, actor, r):
    tx.db.execute(
        "DELETE FROM merge_locks WHERE board=? AND generation=? AND operation=? AND dispatched=0",
        (r.action.board, r.generation, r.operation),
    )


@dataclass(frozen=True)
class ConfirmedReview:
    operation: str
    detail: dict


def start(tx, actor, r, sender, policy):
    a = r.action
    r.token.check(tx.db)
    tx.token = r.token
    if r.deadline <= time.monotonic():
        raise Failure("FENCED", message="Reservation expired")
    check_outstanding(tx.db, a, actor)
    if a.lock and merge_recorded(tx.db, a.topic):
        # The poll saw the merge after the preflight.
        raise Failure("CONFLICT", message=f"{a.topic} is already merged")
    if a.verdict in ("approved", "approved-comment"):
        # Check in the dispatch transaction, after the outstanding-attempt fence.
        prior = tx.db.execute(
            """SELECT w.operation,w.detail FROM workflow w JOIN actions x ON w.operation=x.id
            JOIN attempts t ON t.operation=x.id
            WHERE w.topic=? AND w.head=? AND w.actor=? AND x.provider=? AND x.resource=?
            AND json_extract(t.intent,'$.account')=? AND category='review'
            AND CASE WHEN json_valid(w.detail) THEN json_extract(w.detail,'$.verdict') END!='commented'
            ORDER BY json_extract(w.detail,'$.review_id') DESC,w.at DESC,w.rowid DESC LIMIT 1""",
            (a.topic, a.head, actor, a.provider, a.resource, a.account),
        ).fetchone()
        if prior and prior["operation"] != r.dismissed:
            detail = json.loads(prior["detail"])
            if detail["verdict"] == a.verdict:
                return ConfirmedReview(prior["operation"], detail)
    merge = a.lock
    scope = board.Scope(a.board, a.topic, pause=True, merge=merge)
    blockers, _ = board.controls(tx.db, r.call, scope, tx, own=r.operation)
    if r.bypass and any(
        b["kind"] == "merge" and b["generation"] != r.generation for b in blockers
    ):
        raise Failure("FENCED")
    if r.bypass and not any(b["kind"] == "merge" for b in blockers):
        generation = tx.event("merge.reserved", a.topic, operation=r.operation)["seq"]
        r = replace(r, generation=generation, bypass=False)
        tx.db.execute(
            "INSERT OR REPLACE INTO merge_locks VALUES(?,?,?,?,?,?,?,?,0)",
            (
                a.board,
                generation,
                actor,
                tx.token.execution,
                a.topic,
                r.operation,
                claims.BOOT,
                r.deadline,
            ),
        )
    if merge and not r.bypass:
        if not tx.db.execute(
            """UPDATE merge_locks SET dispatched=1 WHERE operation=? AND generation=?
            AND boot=? AND deadline>? AND dispatched=0""",
            (r.operation, r.generation, claims.BOOT, time.monotonic()),
        ).rowcount:
            raise Failure("FENCED")
    intent = json.dumps(
        dict(
            **asdict(a),
            type="action",
            operation=r.operation,
            seat=actor,
            project=tx.project,
        ),
        sort_keys=True,
    )
    now = time.time()
    tx.db.execute(
        "INSERT INTO actions(id,board,subject,action,provider,resource,head,target,generation,bypass,actor,created,inspect_due) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (
            r.operation,
            a.board,
            a.topic,
            a.kind,
            a.provider,
            a.resource,
            a.head,
            a.target,
            r.generation,
            r.bypass,
            actor,
            now,
            now + policy.request,
        ),
    )
    mail.link(tx.db, a.topic, a.board, "")
    ended = []
    if a.sets_head:
        ended = observed.record_head(
            tx, a.topic, a.head,
            told_seat=observed.told_seat(a, actor, operator=r.call.operator),
        )
    event = tx.event(
        "merge.requested" if merge else "action.requested",
        a.topic,
        operation=r.operation,
        head=a.head,
        target=a.target,
    )
    attempt = sync.start(
        tx,
        r.operation,
        intent,
        sender,
        time.monotonic() + policy.request,
        policy,
        cause=event["id"],
    )
    return attempt, mail.receipt_notes(ended, None if r.call.operator else actor)


def evidence(
    tx, actor, topic, head, kind, detail, category="", operation=None, **fields
):
    if category == "created" or (category == "ready" and not operation):
        observed.record_head(tx, topic, head, told_seat=None)
    event = tx.event(
        "workflow.recorded", topic, topic=topic, head=head, kind_name=kind, **fields
    )
    tx.db.execute(
        "INSERT INTO workflow VALUES(?,?,?,?,?,?,?,?,?)",
        (
            event["id"],
            topic,
            head,
            kind,
            detail,
            actor,
            event["recorded_at"],
            operation,
            category,
        ),
    )
    return f"local · {topic} · {kind} · {head} · {detail}"


def merge_recorded(db, topic):
    """Each PR has one merge record. A merged PR cannot merge again."""
    return db.execute(
        "SELECT 1 FROM workflow WHERE topic=? AND kind='pr merge'", (topic,)
    ).fetchone() is not None


def merging(db, topic):
    """A merge of this PR by a seat whose result is still unknown."""
    return db.execute(
        """SELECT 1 FROM actions a JOIN attempts t ON t.operation=a.id
           WHERE a.subject=? AND a.action='pr merge'
           AND (t.status IN ('started','uncertain') OR t.quarantine) LIMIT 1""",
        (topic,),
    ).fetchone() is not None


def observed_merge(tx, topic, head, merged_at, train):
    """Record a merge that GitHub reports and no seat made here. No seat may own the event."""
    event = tx.event(
        "workflow.recorded", topic, topic=topic, seat="system", head=head, kind_name="pr merge",
        observed=True, merged_at=merged_at, **(dict(train=train) if train else {}),
    )
    event.update(actor="system", execution=None, operator=False)
    tx.db.execute(
        "INSERT INTO workflow VALUES(?,?,?,?,?,?,?,NULL,'')",
        (event["id"], topic, head, "pr merge",
         f"merged on GitHub with {train}" if train else "merged on GitHub, not by aos",
         "system", event["recorded_at"]),
    )


def weigh(tx, operation, outcome):
    """Join what the poll and the inspection know about a train. Either can read less than the other."""
    row = tx.db.execute(
        """SELECT f.host,f.resource,f.object,json_extract(f.details,'$.held_merge') AS held
           FROM actions a JOIN facts f ON f.topic=a.subject
           WHERE a.id=? AND a.action='pr merge' AND f.kind='state' AND f.deleted=0""", (operation,)
    ).fetchone()
    if not row or row["held"] is None:
        return outcome
    if outcome.train and not row["held"]:
        tx.db.execute(
            "UPDATE facts SET details=json_set(details,'$.held_merge',?) WHERE host=? AND resource=? AND object=?",
            (outcome.train, *tuple(row)[:3]),
        )
    elif row["held"] and outcome.status == "confirmed":
        return replace(outcome, status="absent", settled=True, train=row["held"],
                       proof=f"merged through {row['held']}, not by this attempt")
    return outcome


def held_merge(tx, topic):
    """The seat's own merge did not happen. Record the merge that the poll saw meanwhile."""
    row = tx.db.execute(
        """SELECT host,resource,object,details FROM facts WHERE topic=? AND kind='state' AND deleted=0
           AND json_extract(details,'$.held_merge') IS NOT NULL""", (topic,)
    ).fetchone()
    if not row or merging(tx.db, topic):
        return
    details = json.loads(row["details"])
    train = details.pop("held_merge")
    tx.db.execute("UPDATE facts SET details=? WHERE host=? AND resource=? AND object=?",
                  (json.dumps(details), *tuple(row)[:3]))
    observed_merge(tx, topic, details["head"], details.get("merged_at"), train)


def finish(tx, actor, attempt, outcome, policy, inspect, reader):
    """Return the outcome that was stored, its status, the completed assignments and the notes."""
    if inspect:
        outcome = weigh(tx, attempt.operation, outcome)
    return outcome, *record(tx, attempt, outcome, policy, inspect, reader)


def record(tx, attempt, outcome, policy, inspect, reader):
    """`reader` is the seat whose receipt reports this result. Recovery has none."""
    db = tx.db
    status = sync.record(
        tx,
        attempt,
        outcome,
        policy,
        inspect=inspect,
        finished=claims.gone(attempt.sender) if inspect else False,
    )
    op = attempt.operation
    completed, ended = [], []
    if status == "stale":
        return status, completed, ended
    if status in ("started", "uncertain"):
        db.execute(
            "UPDATE actions SET inspect_due=?+min(30*(1<<min(inspections,7)),3600),inspections=inspections+1 WHERE id=?",
            (time.time(), op),
        )
        return "uncertain", completed, ended
    if inspect:
        db.execute(
            "UPDATE attempts SET quarantine=0 WHERE operation=? AND number=?",
            (op, attempt.number),
        )
    row = db.execute("SELECT * FROM actions WHERE id=?", (op,)).fetchone()
    db.execute(
        "DELETE FROM merge_locks WHERE board=? AND operation=? AND generation=? AND dispatched=1",
        (row["board"], op, row["generation"]),
    )
    if (
        status == "confirmed"
        and not db.execute("SELECT 1 FROM workflow WHERE operation=?", (op,)).fetchone()
    ):
        topic = row["subject"]
        detail = outcome.proof
        data = json.loads(attempt.intent)
        if outcome.observed_target and outcome.observed_target not in (
            "unknown",
            row["target"],
        ):
            tx.event(
                "action.target_mismatch",
                topic,
                operation=op,
                expected=row["target"],
                observed=outcome.observed_target,
            )
            db.execute(
                "UPDATE actions SET mismatched_target=? WHERE id=?",
                (outcome.observed_target, op),
            )
        if row["action"] in ("pr ready", "pr merge"):
            # Patch only confirmed fields. Keep poll age and coverage unchanged.
            # A later poll can legitimately return to the same draft version.
            patch = dict(draft=False)
            if row["action"] == "pr merge":
                patch.update(state="closed", merged=True, held_merge=None)
            db.execute(
                """UPDATE facts SET details=json_patch(details,?),version=?
                   WHERE topic=? AND provider=? AND resource=? AND kind='state' AND deleted=0""",
                (json.dumps(patch), op, topic, row["provider"], row["resource"]),
            )
        if data["evidence"] == "ready" and outcome.observed_head:
            current = db.execute("SELECT head FROM topics WHERE id=?", (topic,)).fetchone()
            if current and current[0] == row["head"]:
                # Not the head the seat named, so it is news to the seat too.
                ended += observed.record_head(
                    tx, topic, outcome.observed_head, told_seat=None
                )
        if data["evidence"] == "created":
            topic = detail
            if feed := data["creation_feed"]:
                topics.subscribe(tx, Source(**(feed | {"topic": topic})), created=True)
        mail.link(db, topic, row["board"], data["params"].get("lane", ""))
        checks = []
        if data["evidence"] == "check":
            params = data["params"]
            checks = params.get("checks") or [
                dict(context=params["context"], state=data["verdict"])
            ]
        for check in checks or [None]:
            fields = {}
            if check:
                fields.update(context=check["context"], state=(
                    "failure" if check["state"] == "error" else check["state"]
                ))
            elif data["evidence"] == "review":
                fields["verdict"] = data["verdict"]
            if fields:
                detail = json.dumps(dict(
                    verdict=check["state"] if check else data["verdict"],
                    proof=outcome.proof, url=outcome.url, review_id=outcome.review_id,
                    **(check or {"context": None}),
                ))
            if row["action"] != "pr merge" or not merge_recorded(db, topic):
                evidence(tx, row["actor"], topic, row["head"], row["action"],
                         detail, data["evidence"], op, **fields)
        if data["evidence"] == "review" and verdicts.superseded(
            db, topic, row["actor"], outcome.review_id
        ):
            return status, completed, mail.receipt_notes(ended, reader)
        if data["evidence"] == "review" and data["verdict"] in ("approved", "approved-comment"):
            # A reader's work ends at its approval on the head it reviewed.
            for assignment in db.execute(
                """SELECT a.* FROM assignments a JOIN assignment_scopes x ON x.assignment=a.id
                   WHERE x.topic=? AND a.claimant=? AND a.status='claimed'
                   AND a.role IN ('reviewer','security-reviewer')""",
                (topic, row["actor"]),
            ).fetchall():
                seats.finish(
                    tx, assignment, topic=topic, reason="approved", operation=op,
                    cause=sync.confirmation(db, op),
                )
                completed.append(assignment["id"])
        if verdict := data["verdict"]:
            current = db.execute(
                "SELECT head FROM topics WHERE id=?", (topic,)
            ).fetchone()[0]
            # A confirmed merge ends the PR even if another head was cached during dispatch.
            if current and current != row["head"] and not data["lock"]:
                return status, completed, mail.receipt_notes(ended, reader)
            told = reader if reader == row["actor"] else None
            if data["lock"]:
                followers = {
                    r[0]
                    for r in db.execute(
                        "SELECT seat FROM subscriptions WHERE topic=?", (topic,)
                    )
                }
                ended += mail.observe(tx, topic, row["head"], verdict, told_seat=told)
                mail.settle_merge_notices(tx, row["actor"], topic, op)
                for seat in (
                    verdicts.owners(db, topic, tx.routing.assignment_role)
                    - followers
                    - {row["actor"]}
                ):
                    mail.notice(tx, seat, f"{topic} · {verdict} · {row['head']}")
                completed += seats.observe_endpoints(tx, {topic: (verdict, time.time())}, operation=op)
            elif checks:
                for check in checks:
                    state = check["state"]
                    if state == "pending":
                        verdicts.pending(tx, topic, row["head"], row["actor"])
                    elif state == "success":
                        ended += verdicts.checked(
                            tx, topic, row["head"], row["actor"], told_seat=told
                        )
                    else:
                        ended += verdicts.notify(
                            tx, topic, row["head"], state, row["actor"], told_seat=told
                        )
            else:
                # A verdict that completed the seat's review ends its follow too.
                ended += verdicts.notify(
                    tx, topic, row["head"], verdict, row["actor"],
                    told_seat=told, keep=not completed,
                )
    elif status != "confirmed" and row["action"] == "pr merge":
        held_merge(tx, row["subject"])
    return status, completed, mail.receipt_notes(ended, reader)
