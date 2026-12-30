"""One recipient resolver for posted and imported messages. The handler and all routing see the same transaction."""

from collections import defaultdict
import time
from . import claims
from .store import Failure


def recipients(tx, topic, post, parent=None):
    paths = defaultdict(set)
    db, actor, policy = tx.db, tx.actor, tx.routing

    def include(seat, reason, accountable=False):
        paths[seat].update(policy.reasons(post.kind, reason, accountable))

    if topic.startswith("dm:"):
        for seat in topic.split(":")[1:]:
            if seat != actor or topic == f"dm:{actor}:{actor}":
                include(seat, "direct", True)
        return paths
    for (seat,) in db.execute(
        "SELECT DISTINCT seat FROM subscriptions WHERE topic=? LIMIT 257", (topic,)
    ):
        include(seat, "follow")
    for seat, role, assignment in db.execute(
        """SELECT a.claimant,a.role,a.id FROM assignment_scopes s JOIN assignments a ON a.id=s.assignment
         WHERE s.topic=? AND a.status='claimed' LIMIT 257""",
        (topic,),
    ):
        accountable = policy.scope_roles.get(
            topic.split(":")[0], policy.assignment_role
        )
        include(seat, "assignment:" + assignment, role == accountable)
    if role := policy.scope_roles.get(topic.split(":")[0]):
        for (seat,) in db.execute(
            "SELECT id FROM seats WHERE role=? AND retired IS NULL LIMIT 257",
            (role,),
        ):
            include(seat, "scope", True)
    for alias in post.mentions:
        row = db.execute("SELECT id FROM seats WHERE alias=?", (alias,)).fetchone()
        if row:
            include(row[0], "mention", True)
    if parent and not parent["author"].startswith(("remote:", "system")):
        include(parent["author"], "answer" if parent["kind"] == "ask" else "reply")
    paths.pop(actor, None)

    # Only incidental copies are optional. Preserve answers to askers and
    # any concurrent route through a scope, subscription or assignment.
    for seat, reasons in list(paths.items()):
        if reasons <= {("mention", "ack"), ("reply", "ack")} and finished_away(tx, seat):
            del paths[seat]
    return paths


def finished_away(tx, seat):
    from .waits import has_work

    # A dormant thread can still wake for a re-review or a new request.
    if reachable(tx, seat, allow_dormant=True) or has_work(tx.db, seat):
        return False
    return finished(tx, seat)


def finished(tx, seat):
    # Delegated reviewers can finish a review without a board assignment.
    return tx.db.execute(
        """SELECT 1 FROM seats WHERE id=:seat AND role NOT IN (:director,:coordinator)
           AND (EXISTS (SELECT 1 FROM assignments WHERE claimant=:seat AND status='done')
                OR EXISTS (SELECT 1 FROM workflow WHERE actor=:seat AND category='review'))""",
        dict(seat=seat, director=tx.routing.scope_roles["board"],
             coordinator=tx.routing.scope_roles["lane"]),
    ).fetchone() is not None


def route_batch(tx, events, post, parent=None):
    cache = {}
    now = time.time()
    groups = []
    for event in events:
        topic = event["topic"]
        if topic not in cache:
            cache[topic] = recipients(tx, topic, post, parent)
        groups.append(
            (event["subject"], event["rev"], topic, event["id"], cache[topic])
        )
    return open_batch(tx, groups, now, post.expires)


def open_batch(tx, groups, opened, expires, predecessor=None, *, due=None):
    expires = (
        min(expires, opened + getattr(tx.routing, "obligation_days", 30) * 86400)
        if opened is not None and expires is not None
        else expires
    )
    counts = {}
    rows = []
    closures = []
    for subject, rev, topic, cause, targets in groups:
        tx.recipients += len(targets)
        if tx.recipients > 256:
            raise Failure("BUDGET", bound=256)
        for seat, reasons in targets.items():
            event = tx.event(
                "inbox.opened", subject, rev, seat=seat, topic=topic, cause=cause
            )
            pairs = [(r, "ack") if isinstance(r, str) else r for r in reasons]
            urgent = bool(tx.routing and any(r in tx.routing.urgent for r, c in pairs))
            closures.extend((event["id"], r, c) for r, c in pairs)
            rows.append(
                (
                    seat,
                    subject,
                    rev,
                    event["id"],
                    event["seq"],
                    opened,
                    opened if due is None else due,
                    expires,
                    urgent,
                    predecessor,
                    any(c == tx.routing.reply for r, c in pairs),
                )
            )
            counts[seat] = counts.get(seat, 0) + 1
    if rows:
        tx.db.executemany(
            """INSERT INTO obligations(seat,subject,rev,event,seq,opened,due,expires,urgent,predecessor,needs_response)
                  VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            rows,
        )
        tx.db.executemany("INSERT INTO obligation_reasons VALUES(?,?,?)", closures)
        tx.db.executemany(
            "UPDATE seats SET counter=counter+? WHERE id=?",
            [(count, seat) for seat, count in counts.items()],
        )
    return len(rows)


def message(tx, subject, previous, topic, files, post, parent=None):
    db = tx.db
    if previous:
        if not db.execute(
            "UPDATE messages SET rev=rev+1 WHERE id=? AND rev=?", (subject, previous)
        ).rowcount:
            raise Failure("CONFLICT")
    else:
        number = tx.allocate_number()
        db.execute("INSERT INTO messages VALUES(?,?,?,1)", (subject, number, topic))
    rev = previous + 1
    event = tx.event(
        "inbox.revised" if previous else "inbox.sent",
        subject,
        rev,
        topic=topic,
        body_hash=files[0].digest,
        attachment_hashes=[f.digest for f in files[1:]],
    )
    for i, f in enumerate(files):
        db.execute(
            "INSERT INTO files(id,name,subject,rev,kind,digest,size,retired) VALUES(?,?,?,?,?,?,?,NULL)",
            (
                f.id,
                f.name,
                subject,
                rev,
                "attachment" if i else "body",
                f.digest,
                f.size,
            ),
        )
    db.execute(
        "INSERT INTO revisions VALUES(?,?,?,?,?,?)",
        (subject, rev, files[0].id, event["id"], event["type"], event["seq"]),
    )
    if post.kind == "directive":
        # Board state commits independently of notice fan-out.
        return dict(
            subject=subject, rev=rev, event=event["id"], gap=False, broadcast=True
        )
    count = route_batch(tx, [event], post, parent)
    pending = []
    if topic.startswith(("issue:", "pr:")):
        pending = [
            r[0]
            for r in db.execute(
                """INSERT OR REPLACE INTO pending_mail
               SELECT a.id,?,? FROM assignment_scopes s JOIN assignments a ON a.id=s.assignment
               WHERE s.topic=? AND a.status='pending' RETURNING assignment""",
                (subject, rev, topic),
            )
        ]
    return dict(
        subject=subject,
        rev=rev,
        event=event["id"],
        recipients=count,
        gap=not count,
        pending=pending,
    )


def ack(tx, seat, subject, rev):
    key = seat, subject, rev
    row = tx.db.execute(
        "SELECT acknowledged,needs_response FROM obligations WHERE seat=? AND subject=? AND rev=?",
        key,
    ).fetchone()
    if not row:
        raise Failure("CONFLICT")
    if not row[0]:
        event = tx.event("inbox.acked", subject, rev, seat=seat)
        # `inbox read` does not set shown_at. A question stays open after the ack, but it is not unread.
        tx.db.execute(
            """UPDATE obligations SET acknowledged=?,closed=?,
               shown_at=coalesce(shown_at,(SELECT last_seen FROM seats WHERE id=seat))
               WHERE seat=? AND subject=? AND rev=?""",
            (
                event["id"],
                None if row[1] else "ack",
                *key,
            ),
        )
        tx.db.execute("UPDATE seats SET counter=counter+1 WHERE id=?", (seat,))


def answered(tx, subject, rev, answer):
    """After a board or lane lead answers, the other recipients owe no reply."""
    db, reply = tx.db, tx.routing.reply
    if not db.execute(
        """SELECT 1 FROM obligations o JOIN obligation_reasons r ON r.event=o.event
           WHERE o.seat=? AND o.subject=? AND o.rev=? AND r.reason='scope'""",
        (tx.actor, subject, rev),
    ).fetchone():
        return
    # An unread copy stays open as information.
    for (event,) in db.execute(
        """UPDATE obligations SET needs_response=0,answered=?,
             closed=CASE WHEN acknowledged IS NOT NULL THEN ? END
           WHERE subject=? AND rev=? AND closed IS NULL AND needs_response RETURNING event""",
        (answer, tx.routing.answered, subject, rev),
    ).fetchall():
        db.execute("DELETE FROM obligation_reasons WHERE event=? AND closure=?", (event, reply))
        reasons = db.execute("SELECT reason FROM obligation_reasons WHERE event=?", (event,)).fetchall()
        urgent = any(reason in tx.routing.urgent for (reason,) in reasons)
        db.execute("UPDATE obligations SET urgent=? WHERE event=?", (urgent, event))


def reachable(tx, seat, *, allow_dormant=False, candidate=False):
    """`candidate` asks whether the seat can receive something for another one now."""
    from .waits import reachability

    row = tx.db.execute("SELECT * FROM presence WHERE id=?", (seat,)).fetchone()
    # Unknown is not evidence of departure. A live waiter wins over a settled thread.
    state = reachability(row, 0, tx.machine_id)
    if state == "dormant":
        return allow_dormant
    if state == "retired":
        return allow_dormant and row["auto_memberships"] is not None
    # An outage does not prove departure, so the seat keeps its own notices.
    return state not in ("archived", "missing") and not (candidate and state == "unreachable")


def requires_action(tx, seat):
    return tx.db.execute(
        """SELECT 1 FROM assignments WHERE claimant=? AND status='claimed'
           UNION ALL SELECT 1 FROM current_obligations WHERE seat=? AND closed IS NULL
           AND needs_response AND expires>? LIMIT 1""", (seat, seat, time.time())
    ).fetchone() is not None


def replaced(tx, seat, role, board, lane):
    """An unreachable supervisor can hand off broadcast notices, never questions."""
    if role not in tx.routing.scope_roles.values() or reachable(tx, seat):
        return False
    if requires_action(tx, seat):
        return False
    peers = tx.db.execute(
        """SELECT DISTINCT s.id FROM members m JOIN seats s ON s.id=m.seat
           WHERE m.board=? AND (?='' OR m.lane=?) AND s.role=? AND s.id!=?
           AND s.retired IS NULL""", (board, lane, lane, role, seat)
    )
    return any(reachable(tx, peer, candidate=True) for (peer,) in peers)


def release_recipient(tx, author, topic):
    sender = tx.db.execute("SELECT role FROM seats WHERE id=? AND retired IS NULL", (author,)).fetchone()
    fallback = None
    if sender:
        if reachable(tx, author, candidate=True):
            return author
        if sender["role"] in tx.routing.scope_roles.values():
            if reachable(tx, author, allow_dormant=True, candidate=True):
                fallback = author
        elif requires_action(tx, author) or not finished(tx, author):
            return author
    # Prefer a live supervisor across both roles. Within each pass, prefer
    # the lane coordinator. A dormant fallback sees the alert on return.
    candidates = tx.db.execute(
        """SELECT DISTINCT s.id,s.role FROM topic_links t JOIN members m ON m.board=t.board
           JOIN seats s ON s.id=m.seat
           WHERE t.topic=:topic AND s.retired IS NULL AND
             (s.role=:board OR (s.role=:lane AND t.lane!='' AND m.lane=t.lane))
           ORDER BY s.role=:lane DESC,s.number""",
        dict(topic=topic, **tx.routing.scope_roles),
    )
    peers = [peer for peer, _ in candidates if peer != author]
    for allow_dormant in (False, True):
        for peer in peers:
            if reachable(tx, peer, allow_dormant=allow_dormant, candidate=True):
                return peer
    return fallback


def releasable_notices(tx, seat, *, require_all=False, shown_only=False):
    """Classify notices without writing so stale samples can defer supervision."""
    if not tx.routing or claims.seat_away(tx.db, seat, tx.machine_id):
        return []
    rows = tx.db.execute(
        """SELECT o.event,o.subject,o.rev,m.topic,s.role,s.alias,f.author,f.title,
                  d.board,d.lane,d.kind,q.author AS asker,
                  o.shown_at<=s.last_seen AND (s.retired IS NOT NULL OR t.availability='dormant')
                  AND (f.kind IN ('send','reply')
                  OR (f.kind='ask' AND NOT o.needs_response AND (o.answered IS NOT NULL OR f.author GLOB 'remote:*'))
                  OR (f.kind='notice' AND (NOT o.urgent OR EXISTS (
                      SELECT 1 FROM obligation_reasons r WHERE r.event=o.event AND r.reason IN ('follow-ended','pr-result')
                  )))) AS shown_fyi,
                  f.author GLOB 'remote:*' AND f.kind='ask' AND o.needs_response
                  -- A new session clears shown_at. An ack still proves that the seat saw the comment.
                  AND (o.shown_at<=s.last_seen OR o.acknowledged IS NOT NULL)
                  AND (s.retired IS NOT NULL OR t.availability='dormant')
                  -- Other roles must answer only when a comment names them. A transfer drops that
                  -- mention and cleanup can delete it, so the role below decides for them.
                  AND NOT EXISTS (SELECT 1 FROM obligations c JOIN obligation_reasons r ON r.event=c.event
                                  WHERE c.subject=o.subject AND c.rev=o.rev AND r.reason='mention')
                  AND (SELECT min(a.claimant IS s.id AND a.status='done' AND a.role=:owner) FROM obligation_reasons r
                       CROSS JOIN assignments a ON a.id=substr(r.reason,12)
                       WHERE r.event=o.event AND r.reason GLOB 'assignment:*') AS shown_comment,
                  o.needs_response,m.number,
                  (SELECT min(r.closure='ack' AND r.reason IN ('scope','mention','reply'))
                   FROM obligation_reasons r WHERE r.event=o.event) AS transferable,
                  (SELECT min(r.reason IN ('mention','reply') AND r.closure='ack')
                   FROM obligation_reasons r WHERE r.event=o.event) AS incidental
           FROM current_obligations o JOIN seats s ON s.id=o.seat
           LEFT JOIN threads t ON t.seat=s.id
           JOIN messages m ON m.id=o.subject
           JOIN mail f ON f.subject=o.subject AND f.rev=o.rev
           LEFT JOIN directives d ON d.subject=o.subject AND d.rev=o.rev
           LEFT JOIN mail q ON q.subject=d.answer AND q.rev=d.answer_rev
           WHERE o.seat=:seat AND o.closed IS NULL AND o.expires>:now""",
        dict(seat=seat, now=time.time(), owner=tx.routing.assignment_role),
    ).fetchall()
    if not rows or any(row["needs_response"] and not row["shown_comment"] for row in rows) or tx.db.execute(
        "SELECT 1 FROM assignments WHERE claimant=? AND status='claimed' LIMIT 1", (seat,)
    ).fetchone():
        return []
    # A displayed FYI needs no reply. Release it without claiming an explicit
    # acknowledgment or sending a delivery failure back to its author.
    shown = [(row, None) for row in rows if row["shown_fyi"]]
    if shown_only:
        # The seat is about to wake, so it can still answer its questions.
        return shown
    # A GitHub comment has no known sender when people and agents share an account.
    # The seat saw it and finished the assignment that received it. A released assignment
    # keeps the question for its next claimant. Tell the seat's own supervisor.
    comments = [row for row in rows if row["shown_comment"]]
    if comments:
        from .seats import supervisor

        parent = supervisor(tx, seat)
        deliverable = parent and reachable(tx, parent, allow_dormant=True, candidate=True)
        comments = [(row, parent) for row in comments] if deliverable else []
    remaining = [row for row in rows if not row["shown_fyi"] and not row["shown_comment"]]
    stale = shown + comments + stale_notices(tx, seat, remaining)
    if require_all and len(stale) != len(rows):
        return []
    return stale


def stale_notices(tx, seat, rows):
    if not rows:
        return []
    supervisor = rows[0]["role"] in tx.routing.scope_roles.values()
    if supervisor:
        scopes = defaultdict(list)
        for row in rows:
            if row["board"] and row["asker"] != seat:
                scopes[row["board"], row["lane"]].append(row)
            elif row["transferable"] and row["topic"].startswith(("board:", "lane:")):
                # Board and lane addresses are canonical board:B and lane:B/L.
                board, _, lane = row["topic"].partition(":")[2].partition("/")
                scopes[board, lane].append(row)
        stale = []
        for (board, lane), notices in scopes.items():
            if replaced(tx, seat, rows[0]["role"], board, lane):
                stale.extend((row, None) for row in notices)
    else:
        if not all(r["incidental"] or (r["kind"] in ("plan", "decide") and r["asker"] != seat)
                   for r in rows):
            return []
        if reachable(tx, seat) or not finished(tx, seat):
            return []
        # Keep the original obligation if nobody can receive the failure notice.
        stale = []
        recipients = {}
        for row in rows:
            key = row["author"], row["topic"]
            if key not in recipients:
                recipients[key] = release_recipient(tx, *key)
            if recipient := recipients[key]:
                stale.append((row, recipient))
    return stale


def settle_notices(tx, seat, *, shown_only=False):
    """Release stale copies before they can block retirement or signal stranded work."""
    from . import mail, waits

    stale = releasable_notices(tx, seat, shown_only=shown_only)
    if stale:
        tx.db.executemany("UPDATE obligations SET closed='released' WHERE event=?",
                          [(row["event"],) for row, _ in stale])
        for row, recipient in stale:
            if recipient:
                kind, label = "released:", ""
                if row["shown_comment"]:
                    kind, label = "seen:", f"seen, no reply · m{row['number']} · "
                mail.news(tx, recipient, row["topic"], kind + row["event"],
                          f"{row['alias']} · {label}{row['title']}", wake=False)
            tx.event("inbox.closed", row["subject"], row["rev"], seat=seat,
                     topic=row["topic"], cause=row["event"], reason="released")
        tx.db.execute("UPDATE seats SET counter=counter+1 WHERE id=?", (seat,))
        waits.clear_if_finished(tx, seat)
        return True


def directive_page(tx, limit=48):
    db = tx.db
    page = db.execute(
        """SELECT p.*,d.board,d.lane,d.scope,d.kind,d.author,q.author AS asker,m.rev,f.created,f.expires,r.event
        FROM directive_pages p JOIN messages m ON m.id=p.subject
        JOIN directives d ON d.subject=m.id AND d.rev=m.rev
        LEFT JOIN mail q ON q.subject=d.answer AND q.rev=d.answer_rev
        JOIN mail f ON f.subject=m.id AND f.rev=m.rev
        JOIN revisions r ON r.subject=m.id AND r.rev=m.rev
        ORDER BY p.rowid LIMIT 1"""
    ).fetchone()
    if not page:
        return
    key, rev = page["subject"], page["rev"]
    # A control changes board state for every member. Only supervisors and
    # seats with current work in its scope need an urgent acknowledgement.
    # Plans and decisions also reach the asker and reachable members who finished work.
    # UNION ALL lets SQLite probe each link index without sorting the board history.
    rows = db.execute(
        """WITH work(seat,topic) AS (
               SELECT a.claimant,x.topic FROM assignments a JOIN assignment_scopes x ON x.assignment=a.id
               WHERE a.status='claimed' AND a.board=:board AND (:lane='' OR a.lane=:lane)
               UNION ALL SELECT seat,topic FROM subscriptions
               UNION ALL SELECT o.seat,m.topic FROM obligations o JOIN messages m ON m.id=o.subject AND m.rev=o.rev
                         WHERE o.closed IS NULL AND o.expires>:now
           ), links AS (
               SELECT * FROM topic_links UNION ALL SELECT * FROM label_links
           )
           SELECT s.rowid,s.id,s.role,
               (s.id IS :asker OR s.role IN (:director,:coordinator) OR EXISTS (
                   SELECT 1 FROM work w WHERE w.seat=s.id AND (w.topic=:scope OR (:wide AND EXISTS (
                       SELECT 1 FROM links t WHERE t.topic=w.topic AND t.board=:board
                         AND (:lane='' OR t.lane=:lane)
                   )))
               )) AS required,
               EXISTS (SELECT 1 FROM assignments a WHERE a.claimant=s.id AND a.status='done'
                       AND a.board=:board AND (:lane='' OR a.lane=:lane)) AS finished
           FROM seats s
           WHERE s.rowid>:cursor AND s.rowid<=:last AND s.retired IS NULL AND s.id!=:author
           AND EXISTS(SELECT 1 FROM members b WHERE b.seat=s.id AND b.board=:board
                      AND (:lane='' OR b.lane=:lane))
           AND CASE WHEN :kind IN ('plan','decide')
                    THEN s.role IS NOT 'operator' OR s.id IS :asker
                    ELSE required END
           ORDER BY s.rowid LIMIT :limit""",
        dict(
            page,
            limit=limit,
            now=time.time(),
            wide=page["scope"].startswith(("board:", "lane:")),
            director=tx.routing.scope_roles["board"],
            coordinator=tx.routing.scope_roles["lane"],
        ),
    ).fetchall()
    # Former members and the new author may also have old notices.
    # Close those by revision, independently of the recipient cursor.
    closed = 0
    if rev > 1:
        closed = db.execute(
            """UPDATE obligations SET closed=? WHERE rowid IN (
               SELECT rowid FROM obligations WHERE subject=? AND rev<?
               AND closed IS NULL LIMIT ?)""",
            (tx.routing.superseded, key, rev, limit),
        ).rowcount
    if page["expires"] > time.time():
        targets = {
            row["id"]: tuple(tx.routing.reasons("directive", "directive", False))
            for row in rows
            if (row["required"] or not row["finished"] or reachable(tx, row["id"]))
            and (row["id"] == page["asker"] or not replaced(
                tx, row["id"], row["role"], page["board"], page["lane"]
            ))
        }
        open_batch(
            tx,
            [(key, rev, page["scope"], page["event"], targets)],
            page["created"],
            page["expires"],
            due=page["due"],
        )
    cursor = rows[-1]["rowid"] if len(rows) == limit else page["last"]
    if cursor == page["last"] and closed < limit:
        db.execute("DELETE FROM directive_pages WHERE subject=?", (key,))
    else:
        db.execute(
            "UPDATE directive_pages SET cursor=? WHERE subject=?",
            (cursor, key),
        )


def deliver_directives(store, pages=1):
    """A committed notice cursor survives interruption, including writer exhaustion."""
    for _ in range(pages):
        if not store.db.execute("SELECT 1 FROM directive_pages LIMIT 1").fetchone():
            return
        try:
            store.write(directive_page)
        except Failure as exc:
            if exc.code not in ("BUDGET", "STATE_BUSY", "STORAGE", "STATE_FULL"):
                raise
            return
