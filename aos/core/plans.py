"""Apply bounded proposals. Only core operations can mutate state."""

from . import sync, router, mail, seats, views, waits, board, actions, claims
lazy from . import topics
from .store import Failure


def inbox(tx, actor, **options):
    return views.compact(tx.db, actor, accountable=tx.routing.assignment_role, **options)


def resume(tx, actor, role, assignment, parent, protocol, board_id, lane):
    alias = seats.start(tx, role, assignment, parent)
    if isinstance(alias, Failure):
        return alias
    if not assignment and not tx.token.check(tx.db)["parent"]:
        tx.db.execute(
            "INSERT OR IGNORE INTO memberships VALUES(?,?,?)", (actor, board_id, lane)
        )
    page = inbox(tx, actor, present=True, starting=True)
    note = seats.link(tx)
    page.lines[:0] = [f"{alias} · local · execution {tx.token.execution}", *([note] if note else []), protocol]
    page.tail += f"\nafter compaction or restart run `aos seat start {role}` again"
    return page


def untold(tx, actor, seat):
    """A seat on an unreachable machine does not learn that it lost its work."""
    row = tx.db.execute("SELECT id,alias,instance FROM presence WHERE id=?", (seat,)).fetchone()
    away = row and row["id"] != actor and claims.away(row["instance"], tx.machine_id)
    return f" · {away.name} · {away} · {row['alias']} may still work and has not been told" if away else ""


def assignment(tx, actor, *args):
    source = args[-1]
    note = untold(tx, actor, seats.lookup(tx.db, source)["id"]) if source else ""
    return f"local · {seats.assign(tx, *args)} pending{note}"


def release(tx, actor, key):
    row = tx.db.execute("SELECT claimant FROM assignments WHERE id=?", (key,)).fetchone()
    note = untold(tx, actor, row[0]) if row else ""
    seats.release(tx, key)
    return f"local · {key} pending{note}"


def complete(tx, actor, key):
    seats.complete(tx, key)
    return f"local · {key} done"


def withdraw(tx, actor, key, reason):
    seats.withdraw(tx, key, reason)
    return f"local · {key} withdrawn"


def retire(tx, actor, alias):
    note = untold(tx, actor, seats.lookup(tx.db, alias)["id"]) if alias else ""
    seats.retire(tx, alias)
    return "local · retired · another session can inspect outstanding work with --seat" + note


def claim_work(tx, actor, topic, board_id, lane, role):
    current = (
        tx.db.execute("SELECT role FROM seats WHERE id=?", (actor,)).fetchone()[0]
        or role
    )
    existing = tx.db.execute(
        """SELECT a.id FROM assignments a JOIN assignment_scopes s ON s.assignment=a.id
       WHERE a.claimant=? AND a.status='claimed' AND s.topic=? AND a.board=? AND (a.lane=? OR ?='') AND a.role=? ORDER BY a.lane LIMIT 1""",
        (actor, topic, board_id, lane, lane, current),
    ).fetchone()
    key = (
        existing[0]
        if existing
        else seats.assign(tx, (topic,), current, board_id, lane, "", None)
    )
    result = seats.start(tx, current, key)
    if isinstance(result, Failure):
        raise result
    return f"local · {key} claimed by {result}"


def link_issues(tx, actor, topic, issues, board_id):
    mail.link(tx.db, topic, board_id, "")
    for issue in issues:
        mail.link(tx.db, issue, board_id, "")
        tx.db.execute("INSERT OR IGNORE INTO issue_links VALUES(?,?)", (topic, issue))
    tx.db.execute(
        """INSERT OR IGNORE INTO topic_links
        SELECT ?,board,lane FROM linked_topics WHERE board=? AND lane!=''
          AND topic IN (SELECT issue FROM issue_links WHERE pr=?)""",
        (topic, board_id, topic),
    )
    return actions.evidence(tx, actor, topic, "", "links", ", ".join(issues))


APPLY = {
    "sync.resolved": (sync.resolve, 1),
    "topic.linked": (
        lambda tx, actor, topic, board_id: mail.link(tx.db, topic, board_id, ""),
        2,
    ),
    "action.reserved": (actions.reserve, 3),
    "action.started": (actions.start, 3),
    "action.released": (actions.release, 1),
    "action.finished": (actions.finish, 5),
    "work.claimed": (claim_work, 4),
    "issues.linked": (link_issues, 3),
    "workflow.recorded": (actions.evidence, 5),
    "source.subscribed": (lambda tx, actor, s: topics.subscribe(tx, s), 1),
    "seat.started": (resume, 6),
    "board.initialized": (board.initialize, 1),
    "board.directed": (board.publish, 1),
    "seat.taken_over": (inbox, 0),
    "seat.retired": (retire, 1),
    "assignment.done": (complete, 1),
    "assignment.created": (assignment, 6),
    "assignment.released": (release, 1),
    "assignment.withdrawn": (withdraw, 2),
    "mail.posted": (
        lambda tx, actor, post, publication: mail.publish(
            tx, post, publication.subject, publication.files
        ),
        1,
    ),
    "mail.acked": (lambda tx, actor, ids: mail.ack(tx, ids), 1),
    "mail.followed": (lambda tx, actor, *args: mail.follow(tx, *args), 4),
    "mail.presented": (lambda tx, actor: inbox(tx, actor, present=True), 0),
    "wait.armed": (lambda tx, actor, *args: waits.arm(tx, tx.token, *args), 5),
    "inbox.acked": (router.ack, 2),
    "assignment.claimed": (seats.claim, 1),
}


def preview(db, call, plan):
    return board.controls(db, call, plan.scope)


def apply(tx, plan, destination=None, call=None):
    if plan.scope:
        board.controls(tx.db, call, plan.scope, None if plan.foreground else tx)
    if plan.messages != (() if destination is None else (destination,)):
        raise Failure("CONFLICT")
    result = plan.result
    for event in plan.events:
        if not isinstance(event, tuple) or not event or not isinstance(event[0], str):
            raise Failure("USAGE")
        action, arity = APPLY.get(event[0], (None, -1))
        if len(event) != arity + 1:
            raise Failure("USAGE")
        args = event[1:]
        if event[0] in ("mail.posted", "board.directed"):
            if not plan.publication or not plan.publication.files:
                raise Failure("USAGE")
            args += (plan.publication,)
        value = action(tx, tx.actor, *args)
        if value is not None:
            result = value
    return result
