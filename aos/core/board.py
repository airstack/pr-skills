"""Revision-pinned directives and communication controls on the current snapshot."""

import time
from dataclasses import dataclass
from . import claims, mail, router
lazy from . import polling
from .store import Failure


@dataclass(frozen=True)
class Scope:
    board: str
    topic: str = ""
    pause: bool = False
    merge: bool = False
    advice: tuple = ()
    review: tuple = ()
    head: str = ""
    claim_lane: str | None = None
    repos: tuple = ()


@dataclass(frozen=True)
class Directive:
    board: str
    lane: str
    scope: str
    kind: str
    code: str
    private: str
    due: float
    answer: str | None = None
    follow: str | None = None


def reservation(db, board):
    return db.execute(
        """SELECT l.*,s.alias, a.status FROM merge_locks l JOIN seats s ON s.id=l.holder
      LEFT JOIN attempts a ON a.operation=l.operation
      WHERE l.board=? AND (l.dispatched OR (l.boot=? AND l.deadline>? AND l.execution=s.execution AND s.retired IS NULL))""",
        (board, claims.BOOT, time.monotonic()),
    ).fetchone()


def controls(db, call, scope, tx=None, own=None):
    if not scope:
        return [], []
    blocked = []
    warnings = []
    linked = (
        {
            r[0]
            for r in db.execute(polling.SCOPES.format("?"), (scope.topic, scope.topic))
        } - {scope.topic}
        if "hold" in scope.advice
        else set()
    )
    for row in db.execute(
        """SELECT d.*,s.alias,EXISTS(SELECT 1 FROM members b WHERE b.seat=? AND b.board=d.board AND (d.lane='' OR b.lane=d.lane)) AS bound
        FROM active_directives d JOIN seats s ON s.id=d.author WHERE d.board=? AND d.kind IN ('hold','pause','drain')""",
        (call.seat, scope.board),
    ):
        kind = row["kind"]
        ref = mail.label(row["number"], row["rev"], "directive")
        bound = row["bound"] or (
            scope.claim_lane is not None and row["lane"] in ("", scope.claim_lane)
        )
        if kind == "pause" and scope.pause and bound:
            blocked.append(
                dict(
                    kind="pause",
                    scope=row["scope"],
                    holder=row["alias"],
                    notice=row["code"],
                    generation=row["rev"],
                    subject=ref,
                    attempt=None,
                    status="active",
                    override_allowed=True,
                )
            )
        if (
            kind in scope.advice
            and (kind != "drain" or not row["lane"] or bound)
            and (
                kind != "hold"
                or not scope.topic
                or scope.topic == row["scope"]
                or row["scope"] in linked
            )
        ):
            suffix = " (linked)" if row["scope"] in linked else ""
            warnings.append(f"{kind} {ref} · {row['scope']}{suffix} · {row['code']}")
    if scope.review and tx is None and (not scope.merge or call.dry_run):
        from .reports import missing, issue_lines

        head = scope.head
        if not head and call.dry_run:
            row = db.execute(
                "SELECT head FROM topics WHERE id=?", (scope.topic,)
            ).fetchone()
            if row and row[0]:
                head = row[0]
                warnings.append("Using observed head " + head)
        warnings.extend(missing(db, scope.topic, head, *scope.review))
        if scope.merge:
            warnings.extend(issue_lines(db, scope.topic, head, scope.repos, preflight=True))
    if scope.merge:
        warnings.append("Target retargeting remains possible after preflight")
    if (
        scope.merge
        and (lock := reservation(db, scope.board))
        and lock["operation"] != own
    ):
        blocked.append(
            dict(
                kind="merge",
                scope="board:" + scope.board,
                holder=lock["alias"],
                generation=lock["generation"],
                subject=lock["subject"],
                attempt=lock["operation"] if lock["dispatched"] else None,
                status=lock["status"] or "reserved",
                override_allowed=lock["subject"] != scope.topic,
            )
        )
    if (
        blocked
        and not call.dry_run
        and (not call.override or not all(b["override_allowed"] for b in blocked))
    ):
        b = next((x for x in blocked if not x["override_allowed"]), blocked[0])
        hint = (
            "use --override for a distinct action"
            if b["override_allowed"]
            else "--override cannot repeat this action"
        )
        if b["kind"] == "pause":
            hint = f"{b['notice']} · {hint}"
        raise Failure(
            "PAUSED" if b["kind"] == "pause" else "MERGE_LOCKED",
            **b,
            blockers=blocked,
            message=f"{b['kind']} held by {b['holder']} on {b['scope']} for {b['subject']} · {hint}",
            next=f"aos {call.path} --inspect {b['attempt']}"
            if b["attempt"] and not b["override_allowed"]
            else "aos report " + b["scope"],
        )
    if tx:
        for b in blocked:
            event = tx.event(
                "control.overridden", b["subject"], command=call.path, control=b
            )
            tx.db.execute(
                "INSERT INTO overrides VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    event["id"],
                    call.path,
                    b["kind"],
                    b["scope"],
                    b["holder"],
                    b["generation"],
                    b["subject"],
                    b["attempt"],
                    tx.actor,
                    call.operator,
                ),
            )
    return blocked, warnings


def initialize(tx, actor, board):
    tx.db.execute(
        "INSERT OR IGNORE INTO boards VALUES(?,?,?)", (board, actor, time.time())
    )
    tx.db.execute("INSERT OR IGNORE INTO memberships VALUES(?,?,'')", (actor, board))
    mail.link(tx.db, "board:" + board, board, "")
    tx.event("board.initialized", board)
    return "local · board:" + board


def publish(tx, actor, d, pub):
    db = tx.db
    subject = pub.subject
    rev = pub.previous + 1
    if pub.previous:
        old = db.execute(
            "SELECT * FROM active_directives WHERE subject=? AND rev=?",
            (subject, pub.previous),
        ).fetchone()
        if (
            not old
            or old["board"] != d.board
            or old["scope"] != d.scope
            or d.kind not in (old["kind"], "resume")
        ):
            raise Failure("SUPERSEDED")
    elif (
        d.kind in ("hold", "pause", "drain", "priority", "plan")
        and db.execute(
            "SELECT 1 FROM active_directives WHERE board=? AND scope=? AND kind=?",
            (d.board, d.scope, d.kind),
        ).fetchone()
    ):
        raise Failure(
            "CONFLICT",
            message="Directive already active. Use --revise with the pinned ID",
        )
    answer = None
    question = d.answer
    if pub.previous and old["answer"] and not question:
        number = db.execute(
            "SELECT number FROM messages WHERE id=?", (old["answer"],)
        ).fetchone()[0]
        question = f"m{number}@{old['answer_rev']}"
    if question:
        answer = mail.find(db, question, actor)
        if (
            answer["kind"] != "ask"
            or answer["topic"].startswith("dm:")
            or answer["rev"] != mail.reference(question)[1]
        ):
            raise Failure("CONFLICT", message="Expected current non-private question")
        if not db.execute(
            "SELECT 1 FROM linked_topics WHERE topic=? AND board=?",
            (answer["topic"], d.board),
        ).fetchone():
            raise Failure("CONFLICT", message="Question belongs to a different board")
        conflict = db.execute(
            """SELECT number,rev FROM active_directives
               WHERE answer=? AND answer_rev=? AND subject!=?""",
            (answer["id"], answer["rev"], subject),
        ).fetchone()
        if conflict:
            ref = mail.label(*conflict, "directive")
            raise Failure(
                "CONFLICT", message=f"Already decided by {ref}. Use --revise {ref}"
            )
        if (
            pub.previous
            and old["answer"]
            and (old["answer"], old["answer_rev"]) != (answer["id"], answer["rev"])
        ):
            raise Failure(
                "CONFLICT", message="Revise the decision for the same question"
            )
        db.execute(
            "DELETE FROM pending_mail WHERE subject=? AND rev=?",
            (answer["id"], answer["rev"]),
        )
        db.execute(
            "UPDATE obligations SET closed='decided',answered=? WHERE subject=? AND rev=? AND closed IS NULL",
            (subject, answer["id"], answer["rev"]),
        )
        db.execute(
            """UPDATE seats SET counter=counter+1 WHERE id IN
               (SELECT seat FROM obligations WHERE subject=? AND rev=? AND answered=?)""",
            (answer["id"], answer["rev"], subject),
        )
    mail.link(db, d.scope, d.board, d.lane)
    if pub.previous and old["kind"] == "defer":
        # A revision or resume ends only this directive's follow. The
        # original author may also be following the same topic directly.
        removed = db.execute(
            "DELETE FROM subscriptions WHERE topic=? AND seat=? AND directive=?",
            (old["scope"], old["author"], subject),
        ).rowcount
        if removed and old["author"] != tx.actor:
            mail.wake_news(tx, old["author"], ended=(old["scope"], "removed"))
    if d.follow:
        mail.follow(tx, d.scope, d.follow, d.board, d.lane, directive=subject)
    now = time.time()
    summary = f"{d.kind} {d.code}"
    if d.follow:
        summary += f" · deferred until {d.follow}"
        if d.follow == "green":
            summary += " · after a pass: aos pr tests publish on the current head in the same context"
    title = summary + (" · " + d.private if d.private else "")
    if answer:
        title += f" · answers m{answer['number']}@{answer['rev']}"
    visibility = (
        f"public directive {pub.destination.target}" if pub.destination else "local"
    )
    post = mail.Post(
        d.scope, title, "directive", (), d.board, d.lane, visibility, pub.expires
    )
    receipt = router.message(tx, subject, pub.previous, d.scope, pub.files, post=post)
    db.execute(
        "INSERT INTO mail(subject,rev,author,title,kind,root,parent,created,expires,visibility,expired) VALUES(?,?,?,?,'directive',?,NULL,?,?,?,0)",
        (subject, rev, actor, title, subject, now, pub.expires, visibility),
    )
    db.execute(
        "INSERT OR REPLACE INTO directive_pages SELECT ?,0,max(rowid),? FROM seats",
        (subject, now + d.due),
    )
    event = tx.event(
        {"decide": "board.decided", "resume": "board.resumed"}.get(
            d.kind, "board.directed"
        ),
        subject,
        rev,
        topic=d.scope,
        code=d.code,
    )
    db.execute(
        "INSERT INTO directives VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (
            subject,
            rev,
            d.board,
            d.lane,
            d.scope,
            d.kind,
            d.code,
            actor,
            answer["id"] if answer else None,
            answer["rev"] if answer else None,
            event["id"],
        ),
    )
    if d.kind in ("hold", "defer"):
        # Members receive the urgent directive. Other followers see only its public code.
        for (seat,) in db.execute(
            """SELECT DISTINCT s.seat FROM subscriptions s JOIN seats p ON p.id=s.seat
               WHERE s.topic=? AND s.seat!=? AND p.retired IS NULL AND NOT EXISTS (
                 SELECT 1 FROM members b WHERE b.seat=s.seat AND b.board=?
                 AND (?='' OR b.lane=?))""",
            (d.scope, actor, d.board, d.lane, d.lane),
        ):
            mail.news(tx, seat, d.scope, d.kind, summary, wake=True)
    number = db.execute(
        "SELECT number FROM messages WHERE id=?", (subject,)
    ).fetchone()[0]
    receipt.update(label=mail.label(number, rev, "directive"), visibility=visibility)
    return receipt


def lift_deferral(tx, subject, topic, head, condition, verdict):
    """Record a local resume revision without creating a new ack or public post."""
    db = tx.db
    old = db.execute(
        "SELECT * FROM active_directives WHERE subject=? AND scope=? AND kind='defer'",
        (subject, topic),
    ).fetchone()
    if not old:
        return
    rev = old["rev"] + 1
    event = tx.event(
        "board.resumed", subject, rev, cause=old["event"], topic=topic,
        code=old["code"], condition=condition, verdict=verdict, head=head,
    )
    db.execute("DELETE FROM directive_pages WHERE subject=?", (subject,))
    db.execute(
        "UPDATE obligations SET closed=? WHERE subject=? AND closed IS NULL",
        (tx.routing.superseded, subject),
    )
    db.execute("UPDATE messages SET rev=? WHERE id=?", (rev, subject))
    db.execute(
        "INSERT INTO revisions VALUES(?,?,NULL,?,?,?)",
        (subject, rev, event["id"], event["type"], event["seq"]),
    )
    db.execute(
        """INSERT INTO directives VALUES(?,?,?,?,?,'resume',?,?,NULL,NULL,?)""",
        (subject, rev, old["board"], old["lane"], topic, old["code"], old["author"], event["id"]),
    )
    now = time.time()
    db.execute(
        """INSERT INTO mail(subject,rev,author,title,kind,root,created,expires,visibility,closed_at)
           VALUES(?,?,'system',?,'directive',?,?,?,'local',?)""",
        (subject, rev, f"resume {old['code']} · {verdict}", subject, now, now, now),
    )
    return old["code"]
