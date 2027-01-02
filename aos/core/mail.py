"""Mail routing and closure on the writer's current snapshot."""

from dataclasses import dataclass
import json
import re
import time

from . import claims, router
from .store import Failure, uid

MENTION = re.compile(r"(?<![\w@])@[a-zA-Z0-9_-]+-\d+\b")
REFERENCE = re.compile(r"([md]\d+)(?:@([1-9]\d*))?")
ADDRESS = re.compile(
    r"(?:pr|issue):(?:[\w.-]+/[\w.-]+#)?[1-9]\d*|board:[\w-]+|lane:[\w-]+(?:/[\w-]+)?|@[\w-]+-\d+"
)


def address(text, board="main"):
    if not ADDRESS.fullmatch(text):
        raise Failure("USAGE", message=f"Invalid address {text}")
    if text.startswith("lane:") and "/" not in text:
        return "lane:" + board + "/" + text[5:]
    return text


def reference(text):
    match = REFERENCE.fullmatch(text)
    if not match or (text.startswith("d") and not match[2]):
        raise Failure(
            "USAGE",
            message=f"Expected an explicit message or pinned directive ID, got {text}",
        )
    return match[1], int(match[2] or 1)


def label(number, rev, kind=None):
    if kind == "directive":
        return f"d{number}@{rev}"
    return f"m{number}" + (f"@{rev}" if rev > 1 else "")


def topic_key(db, actor, addr):
    if not addr.startswith("@"):
        return addr
    other = db.execute("SELECT id FROM seats WHERE alias=?", (addr,)).fetchone()
    if not other:
        raise Failure("USAGE", message=f"Unknown recipient {addr}")
    return "dm:" + ":".join(sorted([actor, other[0]]))


def link(db, topic, board, lane):
    if topic.startswith("dm:"):
        left, right = topic.split(":")[1:]
        db.execute(
            "INSERT OR IGNORE INTO topics(id,address,left_seat,right_seat) VALUES(?,?,?,?)",
            (topic, topic, left, right),
        )
    else:
        db.execute(
            "INSERT OR IGNORE INTO topics(id,address) VALUES(?,?)", (topic, topic)
        )
        db.execute(
            "INSERT OR IGNORE INTO topic_links VALUES(?,?,?)", (topic, board, lane)
        )


def find(db, text, seat):
    key, rev = reference(text)
    row = db.execute(
        """SELECT m.*,p.author,p.root,p.parent,p.kind,p.visibility,p.expired,p.expires,p.closed_at FROM messages m JOIN mail p
        ON m.id=p.subject AND p.rev=m.rev WHERE m.number=?""",
        (int(key[1:]),),
    ).fetchone()
    if (
        not row
        or (
            row["kind"] != "directive"
            and (
                row["expired"]
                or (not row["closed_at"] and row["expires"] <= time.time())
            )
        )
        or key.startswith("d") != (row["kind"] == "directive")
        or (row["topic"].startswith("dm:") and seat not in row["topic"].split(":")[1:])
    ):
        raise Failure("USAGE", message="Unknown message")
    return row


@dataclass(frozen=True)
class Post:
    addr: str
    title: str
    kind: str
    mentions: tuple
    board: str
    lane: str
    visibility: str
    expires: float
    parent: str | None = None
    edit: str | None = None


def fixture_post(topic, kind="send", mentions=()):
    return Post(
        topic, "fixture", kind, mentions, "", "", "local", time.time() + 30 * 86400
    )


def open_items(
    tx, subject, rev, topic, recipients, expires, *, opened=None, predecessor=None
):
    now = time.time() if opened is None else opened
    router.open_batch(
        tx, [(subject, rev, topic, None, recipients)], now, expires, predecessor
    )


def notice(tx, recipient, title, *, urgent=False, reason="stranded"):
    if not recipient:
        return
    key = uid()
    topic = "system:" + recipient
    now = time.time()
    expires = now + getattr(tx.routing, "open_days", 30) * 86400
    event = tx.event("inbox.sent", key, topic=topic, system=True)
    tx.db.execute(
        "INSERT INTO messages VALUES(?,?,?,1)", (key, tx.allocate_number(), topic)
    )
    tx.db.execute(
        "INSERT INTO revisions VALUES(?,1,NULL,?,?,?)",
        (key, event["id"], event["type"], event["seq"]),
    )
    tx.db.execute(
        "INSERT INTO mail(subject,rev,author,title,kind,root,parent,created,expires,visibility,expired) VALUES(?,1,'system',?,'notice',?,NULL,?,?,'local',0)",
        (key, title, key, now, expires),
    )
    open_items(tx, key, 1, topic, {recipient: {reason if urgent else "system"}}, expires)
    if urgent:
        tx.wake_targets.add(recipient)
    return key


def settle_merge_notices(tx, seat, topic, operation):
    # Notice delivery uses system:<seat>. Match the literal PR prefix in the title.
    closed = tx.db.execute(
        """UPDATE obligations AS o SET closed='acted' FROM mail AS m
        WHERE o.seat=? AND o.closed IS NULL AND o.expires>? AND o.needs_response=0
          AND m.subject=o.subject AND m.rev=o.rev AND m.kind='notice'
          AND m.author='system' AND instr(m.title,?)=1
        RETURNING event,subject,rev""",
        (seat, time.time(), f"{topic} · "),
    ).fetchall()
    for event, subject, rev in closed:
        tx.event(
            "inbox.closed",
            subject,
            rev,
            seat=seat,
            topic=topic,
            cause=event,
            reason="acted",
            operation=operation,
        )


def publish(tx, post, subject, files):
    db = tx.db
    parent = find(db, post.parent, tx.actor) if post.parent else None
    topic = parent["topic"] if parent else topic_key(db, tx.actor, post.addr)
    if parent and topic.startswith("system:"):
        raise Failure("USAGE", message="System notices cannot be replied to")
    if parent and topic != post.addr:
        raise Failure("CONFLICT")
    link(db, topic, post.board, post.lane)
    previous = 0
    if post.edit:
        old = find(db, post.edit, tx.actor)
        if (
            old["id"] != subject
            or old["rev"] != reference(post.edit)[1]
            or old["kind"] == "directive"
            or old["author"] != tx.actor
            or topic != old["topic"]
        ):
            raise Failure("CONFLICT")
        previous = old["rev"]
        db.execute(
            "UPDATE obligations SET closed=? WHERE subject=? AND closed IS NULL",
            (tx.routing.superseded, subject),
        )
    receipt = router.message(
        tx, subject, previous, topic, files, post=post, parent=parent
    )
    rev = receipt["rev"]
    now = time.time()
    root = old["root"] if post.edit else parent["root"] if parent else subject
    db.execute(
        "INSERT INTO mail(subject,rev,author,title,kind,root,parent,created,expires,visibility,expired) VALUES(?,?,?,?,?,?,?,?,?,?,0)",
        (
            subject,
            rev,
            tx.actor,
            post.title,
            post.kind,
            root,
            old["parent"] if post.edit else parent["id"] if parent else None,
            now,
            post.expires,
            post.visibility,
        ),
    )
    if parent:
        db.execute(
            """UPDATE obligations SET answered=?,closed=? WHERE seat=? AND subject=? AND rev=?
             AND closed IS NULL AND expires>? AND needs_response""",
            (subject, tx.routing.answered, tx.actor, parent["id"], parent["rev"], now),
        )
        router.answered(tx, parent["id"], parent["rev"], subject)
    number = db.execute(
        "SELECT number FROM messages WHERE id=?", (subject,)
    ).fetchone()[0]
    # The sender learns what happened to each recipient. None marks an item that should wake it.
    for seat, wakes, claimed, thread in db.execute(
        f"""SELECT o.seat,o.urgent OR o.needs_response,
             {claims.t3_sql("t.provider")} AND EXISTS(SELECT 1 FROM assignments a JOIN assignment_scopes x ON x.assignment=a.id
                    WHERE a.claimant=o.seat AND a.status='claimed' AND x.topic=?),t.thread
           FROM obligations o LEFT JOIN threads t ON t.seat=o.seat
           WHERE o.subject=? AND o.rev=? AND o.closed IS NULL ORDER BY o.seq""",
        (topic, subject, rev),
    ):
        if (wakes or claimed) and thread and not post.edit:
            tx.wake_targets.add(seat)
        tx.told[seat] = "an edit sends no wake" if post.edit else None if wakes or claimed else "for information only"
    receipt["auto_retired"] = [
        alias
        for (alias,) in db.execute(
            """SELECT s.alias FROM obligations o JOIN seats s ON s.id=o.seat
               WHERE o.subject=? AND o.rev=? AND o.closed IS NULL
                 AND s.auto_memberships IS NOT NULL ORDER BY s.number""",
            (subject, rev),
        )
    ]
    receipt.update(
        label=label(number, rev),
        visibility=post.visibility,
    )
    return receipt


def ack(tx, ids):
    done = []
    stale = []
    invalid = []
    for value in dict.fromkeys(ids):
        try:
            key, rev = reference(value)
        except Failure:
            invalid.append(value)
            continue
        row = tx.db.execute(
            """SELECT m.id,m.rev,p.kind,o.acknowledged,o.closed,o.expires,o.due,p.author FROM messages m
            JOIN mail p ON p.subject=m.id AND p.rev=m.rev
            JOIN obligations o ON m.id=o.subject AND o.seat=? AND o.rev IN (?,m.rev) WHERE m.number=? ORDER BY o.rev DESC LIMIT 1""",
            (tx.actor, rev, int(key[1:])),
        ).fetchone()
        if not row or key.startswith("d") != (row["kind"] == "directive"):
            invalid.append(value)
        elif row["rev"] != rev:
            stale.append(label(int(key[1:]), row["rev"], row["kind"]))
        elif row["closed"] == "expired" or row["expires"] <= time.time():
            invalid.append(value)
        else:
            if not row["acknowledged"] and not row["closed"]:
                router.ack(tx, tx.actor, row["id"], rev)
                if (
                    row["kind"] == "directive"
                    and row["due"] is not None
                    and row["due"] < time.time()
                ):
                    tx.event("directive.late_ack", row["id"], rev)
                    notice(tx, row["author"], f"Late acknowledgement for {value}")
            done.append(value)
    if done:
        tx.db.execute(
            "UPDATE seats SET gap=NULL WHERE id=? AND gap IS NOT NULL", (tx.actor,)
        )
    if stale or invalid:
        return Failure(
            "SUPERSEDED" if stale else "USAGE",
            message="local ack · current "
            + ", ".join(stale)
            + " · invalid: "
            + ", ".join(invalid),
            acknowledged=done,
            current=stale,
        )
    return "local · acknowledged " + " ".join(done)


def expire(tx, now):
    messages = expire_messages(tx, now, 32)
    obligations = expire_obligations(tx, now, 64)
    return messages or obligations


def expire_messages(tx, now, limit):
    db = tx.db
    rows = db.execute(
        "SELECT subject,rev FROM mail WHERE expired=0 AND closed_at IS NULL AND expires<=? LIMIT ?",
        (now, limit),
    ).fetchall()
    for key, rev in rows:
        db.execute("DELETE FROM pending_mail WHERE subject=? AND rev=?", (key, rev))
        db.execute(
            "UPDATE mail SET expired=1,closed_at=? WHERE subject=? AND rev=?",
            (now, key, rev),
        )
        db.execute(
            """UPDATE outbox SET stop='expired' WHERE subject=? AND rev=? AND status NOT IN ('confirmed','rejected') AND stop IS NOT 'resolved'""",
            (key, rev),
        )
        db.execute(
            "UPDATE obligations SET expires=min(expires,?) WHERE subject=? AND rev=? AND closed IS NULL",
            (now, key, rev),
        )
        tx.event("expired", key, rev)
    return len(rows) == limit


def expire_obligations(tx, now, limit):
    db = tx.db
    due = db.execute(
        """SELECT event,seat,subject,rev FROM obligations
        WHERE closed IS NULL AND expires<=? LIMIT ?""",
        (now, limit),
    ).fetchall()
    for event, seat, key, rev in due:
        db.execute("UPDATE obligations SET closed='expired' WHERE event=?", (event,))
        tx.event("expired", key, rev, seat=seat, cause=event)
    if due:
        from . import waits
        for seat in {row[1] for row in due}:
            waits.clear_if_finished(tx, seat)
    return len(due) == limit


# A seat can still answer a question that came just before the end.
ENDED_SECONDS = 3600


def end_questions(tx, now, limit):
    """A GitHub comment from before the end of its PR or issue asks for no reply any more.

    An acknowledged copy closes. An unread copy stays open as information. Each one still accepts a reply.
    """
    db = tx.db
    due = db.execute(
        """SELECT o.event,o.seat FROM obligations o CROSS JOIN messages m ON m.id=o.subject
           CROSS JOIN topics t ON t.id=m.topic CROSS JOIN mail p ON p.subject=o.subject AND p.rev=o.rev
           WHERE o.closed IS NULL AND o.needs_response AND t.ended_at<=?
           AND p.visibility='import' AND p.kind='ask' AND p.created<=t.ended_at LIMIT ?""",
        (now - ENDED_SECONDS, limit),
    ).fetchall()
    for event, _ in due:
        db.execute("DELETE FROM obligation_reasons WHERE event=? AND closure=?", (event, tx.routing.reply))
        db.execute(
            """UPDATE obligations SET needs_response=0,urgent=0,
               closed=CASE WHEN acknowledged IS NOT NULL THEN 'ack' END WHERE event=?""", (event,),
        )
    if due:
        from . import waits
        for seat in {row[1] for row in due}:
            waits.clear_if_finished(tx, seat)
    return len(due) == limit


def follow(tx, topic, condition, board, lane, *, directive=""):
    if topic.startswith("@"):
        raise Failure("USAGE", message="Direct topics cannot be followed")
    if condition:
        link(tx.db, topic, board, lane)
        tx.db.execute(
            """INSERT OR REPLACE INTO subscriptions
             SELECT id,?,?,version,? FROM topics WHERE id=?""",
            (tx.actor, condition, directive, topic),
        )
    else:
        tx.db.execute(
            "DELETE FROM subscriptions WHERE topic=? AND seat=? AND directive=''", (topic, tx.actor)
        )
    tx.event("inbox.followed" if condition else "inbox.unfollowed", topic)
    if condition:
        return f"local · following {topic} until {condition}"
    return f"local · {topic} · unfollowed"


def followers(tx, topic, verdict, *, head_changed=False):
    """Decide once per seat, including any independent deferral follows."""
    actionable = verdict in (
        "merged", "closed", "changes_requested", "merge conflict", "failure", "error"
    )
    owner_action = head_changed or verdict in ("approved", "approved-comment")
    return {
        seat: bool(actionable or matches or (owner_action and claimant))
        for seat, matches, claimant in tx.db.execute(
            """SELECT s.seat, max(s.condition IN ('changed',?)), EXISTS (
                SELECT 1 FROM assignments a JOIN assignment_scopes x ON x.assignment=a.id
                WHERE x.topic=s.topic AND a.status='claimed' AND a.claimant=s.seat AND a.role=?
            ) FROM subscriptions s JOIN seats p ON p.id=s.seat
            WHERE s.topic=? AND p.retired IS NULL GROUP BY s.seat""",
            (verdict, tx.routing.assignment_role, topic),
        )
    }


def news(tx, seat, topic, kind, summary, *, wake):
    # Coalesce by kind. A quiet replacement must preserve an unseen wake.
    tx.db.execute(
        """INSERT OR REPLACE INTO news(seat,topic,kind,summary,wake)
           VALUES(?,?,?,?,? OR EXISTS(
             SELECT 1 FROM news WHERE seat=? AND topic=? AND kind=? AND wake AND NOT presented
           ))""",
        (seat, topic, kind, summary, wake, seat, topic, kind),
    )
    if wake:
        tx.db.execute("UPDATE seats SET counter=counter+1 WHERE id=?", (seat,))


def saved_cursor(text):
    """The saved cursor. A damaged one is empty, so the poll starts a full scan."""
    # A real cursor has under 1 KB. A write transaction has no time to parse a huge one.
    if text and len(text) > 8192:
        return {}
    try:
        saved = json.loads(text or "{}")
    except (ValueError, RecursionError):
        return {}
    return saved if isinstance(saved, dict) else {}


def earlier_count(saved):
    count = saved.get("earlier")
    return count if type(count) is int and 0 <= count < 10**9 else 0


def tell_earlier(tx, topic, seats):
    """Leave each claimant one quiet line. Its first inbox view removes the line."""
    count = max((earlier_count(saved_cursor(text)) for (text,) in tx.db.execute(
        "SELECT f.cursor FROM feeds f JOIN sources s ON s.id=f.id WHERE f.topic=? AND s.complete>0",
        (topic,))), default=0)
    if not count:
        return
    kind, _, name = topic.partition(":")
    repo, _, number = name.partition("#")
    text = (f"{count} earlier comment{'s' if count != 1 else ''} · "
            f"gh {kind} view {number} --repo {repo} --comments")
    for seat in seats:
        news(tx, seat, topic, "earlier", text, wake=False)


def observe(tx, topic, head, verdict, *, told_seat=None):
    """The first poll establishes a baseline. A confirmed local merge is an event."""
    previous = tx.db.execute(
        "SELECT head,verdict FROM topics WHERE id=?", (topic,)
    ).fetchone()
    if not previous or tuple(previous) == (head, verdict):
        return []
    version = tx.db.execute(
        """UPDATE topics SET head=?,verdict=?,version=version+1
           WHERE id=? RETURNING version""",
        (head, verdict, topic),
    ).fetchone()[0]
    tx.event("topic.changed", topic)
    # A local create or ready can pin the head before the first state poll.
    # A terminal first observation is still the event a follower waits for.
    if None in previous and verdict not in ("merged", "closed"):
        tx.db.execute(
            "UPDATE subscriptions SET baseline=? WHERE topic=?", (version, topic)
        )
        return []
    for seat, wake in followers(
        tx, topic, verdict, head_changed=previous["head"] != head
    ).items():
        # The told seat's quiet line has its own kind. It must not replace an
        # unread line about an earlier change.
        kind = f"told:{head}" if seat == told_seat else verdict
        news(tx, seat, topic, kind, f"{head} · {verdict}", wake=wake and seat != told_seat)
    return complete_follows(
        tx, topic, head, verdict, version, told_seat=told_seat,
        keep=verdict not in ("merged", "closed"),
    )


def receipt_notes(ended, seat):
    """What a command's receipt says about the rows that `complete_follows` returned."""
    return sorted(
        {f"follow ended: {condition}" for who, condition, code in ended if who == seat and not code}
        | {f"deferral lifted: {code}" for _, _, code in ended if code}
    )


def wake_news(tx, seat, *, ended=None):
    """Leave NEWS for a listener or a later sample if the route isn't ready."""
    from . import waits

    row = tx.db.execute("SELECT * FROM presence WHERE id=?", (seat,)).fetchone()
    if not row or not claims.t3(row["provider"]) or (row["retired"] and row["auto_memberships"] is None):
        return
    if ended:
        topic, outcome = ended
        # Preserve the existing NEWS line, including its head. A separate follow
        # on the same topic can remain open after this one ends.
        kind = "follow-ended:" + outcome
        if not tx.db.execute(
            """UPDATE OR REPLACE news SET kind=? WHERE seat=? AND topic=? AND kind=?
               AND wake AND NOT presented""", (kind, seat, topic, outcome)
        ).rowcount:
            news(tx, seat, topic, kind, f"Follow ended · {outcome}", wake=True)
    if waits.can_wake(row, tx.routing.listener_grace, tx.machine_id):
        waits.queue_unread(tx, row)


def complete_follows(tx, topic, head, verdict, version=None, *, told_seat=None, keep=True):
    """Return (seat, condition, lifted deferral code) for each follow that ended."""
    # The told seat is not woken, so its 'changed' follow stays open unless keep=False.
    completed = tx.db.execute(
        """DELETE FROM subscriptions WHERE topic=? AND (? IS NULL OR baseline<?)
           AND (condition IN ('changed',?) OR ? IN ('merged','closed','deleted'))
           AND NOT (seat IS ? AND condition='changed' AND directive='')
           RETURNING directive,condition,seat""",
        (topic, version, version, verdict, verdict, told_seat if keep else None),
    ).fetchall()
    ended = []
    for subject, condition, seat in completed:
        code = None
        if subject:
            from . import board

            code = board.lift_deferral(tx, subject, topic, head, condition, verdict)
        if code or not subject:
            # The merge receipt names the terminal result even for a changed follow.
            if seat == told_seat and verdict in ("merged", "closed"):
                condition = verdict
            ended.append((seat, condition, code))
    for seat in {who for who, _, _ in ended} - {told_seat}:
        wake_news(tx, seat, ended=(topic, verdict))
    return ended
