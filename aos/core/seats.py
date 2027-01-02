"""Execution history is append-only. Only the current token can coordinate."""

import json
import re
import math
from pathlib import Path
import time
from dataclasses import dataclass, replace
from .store import Failure, uid
from . import claims, mail, scrub
lazy from . import machines, sync


RETIREMENT_NOTICE = "Retired · inspect outstanding work"


def urgent_status(db, token):
    now = time.time()
    rows = db.execute(
        """WITH urgent AS (
             SELECT m.number,o.rev,p.kind,o.needs_response,o.event,o.due,o.seq,count(*) OVER () AS total
             FROM obligations o JOIN messages m ON m.id=o.subject AND m.rev=o.rev
             JOIN mail p ON p.subject=o.subject AND p.rev=o.rev
             JOIN seats s ON s.id=o.seat
             WHERE o.seat=? AND s.execution=? AND s.retired IS NULL
               AND o.urgent=1 AND o.closed IS NULL AND o.expires>? AND p.expires>?
             ORDER BY o.due,o.seq LIMIT 3)
           SELECT number,rev,kind,needs_response,total,
             (SELECT group_concat(reason) FROM obligation_reasons WHERE event=urgent.event)
           FROM urgent ORDER BY due,seq""",
        (token.seat, token.execution, now, now),
    )
    items = []
    for number, rev, kind, required, total, reasons in rows:
        reasons = (reasons or "").split(",")
        if kind == "directive":
            items.append(f"directive d{number}@{rev}")
            continue
        if required:
            name = "question"
        elif "pr-result" in reasons:
            name = "PR"
        elif "follow-ended" in reasons:
            name = "follow"
        elif "stranded" in reasons:
            name = "stranded"
        elif "answer" in reasons:
            name = "answer"
        else:
            name = "DM" if "direct" in reasons else "mention"
        items.append(f"{name} m{number}" + (f"@{rev}" if rev > 1 else ""))
    if items:
        if total > len(items):
            items.append(f"+{total - len(items)} more")
        return ", ".join(items) + " · run aos inbox to read"


def fenced(db, seat, generation=None):
    row = db.execute(
        """SELECT s.alias,s.parent,s.role,s.retired,s.retired_through,s.gap,r.alias AS retired_by FROM seats s
           LEFT JOIN seats r ON r.id=s.retired_by WHERE s.id=?""",
        (seat,),
    ).fetchone()
    if row and (
        row["retired"] is not None
        or (generation and generation <= row["retired_through"])
    ):
        reason = f"Retired by {row['retired_by']}" if row["retired_by"] else "Retired"
        prior = db.execute(
            """SELECT s.role,s.alias FROM executions retired
               JOIN executions e ON e.instance=retired.instance AND e.id<retired.id
               JOIN seats s ON s.execution=e.id AND s.id=e.seat
               WHERE retired.seat=? AND retired.generation=?
                 AND s.retired IS NULL AND s.role IS NOT NULL
               ORDER BY e.id DESC LIMIT 1""",
            (seat, generation),
        ).fetchone()
        hint = (
            f"Run aos seat start {prior['role']} to resume {prior['alias']}."
            if prior
            else f"Run aos seat start {row['role'] or '<role>'} for a new seat."
        )
        if row["retired"] and row["gap"]:
            hint = f"{hint} {row['gap']}"
        return f"FENCED — {row['alias']} · {reason}. {hint}"
    if row and row["parent"]:
        return "FENCED — send a handoff note to your parent with any session-only state, then stop."
    alias = row["alias"] if row else seat
    return (
        f"FENCED — tell the user about the duplicate session on {alias}, then stop. "
        f"In the intended session run aos seat takeover {alias}."
    )


@dataclass(frozen=True)
class Token:
    seat: str
    execution: int
    generation: int

    def check(self, db):
        row = db.execute(
            "SELECT * FROM seats WHERE id=? AND execution=? AND generation=? AND retired IS NULL",
            (self.seat, self.execution, self.generation),
        ).fetchone()
        if not row:
            raise Failure(
                "FENCED",
                message=fenced(db, self.seat, self.generation),
            )
        return row


def previous(db, instance, *, restart=False):
    # --return-to marks the first call only. Prefer an exact instance so a
    # harness with distinct parent and child markers keeps both identities.
    keys = [instance.key]
    if not instance.child:
        keys.append(replace(instance, child=True).key)
    fallback = None
    for key in keys:
        row = db.execute(
            """SELECT e.seat,e.id,e.generation,s.retired_through,s.execution,s.auto_memberships
               FROM executions e JOIN seats s ON s.id=e.seat
               WHERE e.instance=?
               ORDER BY e.id DESC LIMIT 1""",
            (key,),
        ).fetchone()
        if not row:
            continue
        if instance.thread and row["auto_memberships"] is not None and row["execution"] == row["id"]:
            # Even the same long-lived harness may resume a settled thread.
            return None
        if row["generation"] > row["retired_through"] and row["execution"] == row["id"]:
            return Token(row["seat"], row["id"], row["generation"])
        # Check the other key before rejecting an unmarked child. Preserve
        # the exact key's fence if neither binding is current.
        fallback = fallback or row
    if fallback:
        if fallback["generation"] <= fallback["retired_through"]:
            if restart:
                return None
            raise Failure(
                "FENCED", message=fenced(db, fallback["seat"], fallback["generation"])
            )
        return Token(fallback["seat"], fallback["id"], fallback["generation"])


def shared_parent(db, instance):
    if not instance.child:
        try:
            token = previous(db, instance)
            return token.check(db)["alias"] if token else None
        except Failure as exc:
            if exc.code != "FENCED":
                raise
            return None

    row = child_parent(db, instance)
    return row["alias"] if row else None


def child_parent(db, instance):
    if not instance.child:
        return None
    # A native agent can run inside a marked child thread. Prefer that
    # thread's execution before looking for an unmarked primary.
    for child in (True, False):
        parent = replace(instance, child=child, agent="")
        row = db.execute(
            """SELECT s.* FROM executions e JOIN seats s ON s.execution=e.id
               WHERE e.instance=? AND s.retired IS NULL""",
            (parent.key,),
        ).fetchone()
        if row:
            return row


def lookup(db, alias):
    row = db.execute("SELECT * FROM seats WHERE alias=?", (alias,)).fetchone()
    if not row:
        raise Failure("USAGE", message=f"Unknown seat {alias}")
    return row


def gone(instance, machine):
    """Whether a seat's process has ended. `machine` is the store's own machine, never the caller's."""
    try:
        owner, process, *_ = json.loads(instance)
        if not machine or owner != machine and not claims.serving(machine):
            return False
        boot, namespace, pid, ticks = process.split("/")
        if not (boot and namespace and pid.isdecimal() and ticks.isdecimal()):
            return False
        return claims.gone(process) if owner == machine else machines.gone(machine, owner, process)
    except (ValueError, IndexError, KeyError, TypeError, AttributeError):
        return False


def supervisor(tx, seat):
    return tx.db.execute(
        """SELECT CASE WHEN s.role IS NOT NULL THEN coalesce(
              (SELECT p.id FROM seats p WHERE p.id=s.parent
               AND (p.retired IS NULL OR p.auto_memberships IS NOT NULL)),
              (SELECT id FROM seats WHERE role=? AND id!=?
               AND (retired IS NULL OR auto_memberships IS NOT NULL)
               ORDER BY retired IS NOT NULL,number LIMIT 1)) END
           FROM seats s WHERE id=?""",
        (tx.routing.supervisor if tx.routing else None, seat, seat),
    ).fetchone()[0]


STALL = {
    "deaf": "open work, no waiter",
    "stalled": "claimed work, no waiter · check progress",
    "gone": "harness process ended, no waiter · check progress",
}
UNKNOWN = "claimed work · state unknown · check T3"
UNCERTAIN = ("wake uncertain · no automatic wakes until AOS settles it or the seat acts · "
             "check the thread before resending")
# The text before v0.10.47. Its open notices must survive an upgrade.
OLD_UNCERTAIN = "wake uncertain · check the thread before resending"


def alert_prefix(alias, stranded):
    # System mail records the recipient only. The title is the only link to
    # the affected seat, including on older releases. Include the delimiter.
    return f"{'STRANDED ' if stranded else ''}{alias} · "


def state_alert(tx, row, reason, *, stranded=False, **options):
    alert(tx, row["id"], alert_prefix(row["alias"], stranded) + reason, urgent=stranded, **options)


def clear_alerts(tx, seat, *, end_unknown=False, force=False):
    """Close resolved warnings even if the supervisor has since changed."""
    db = tx.db
    row = db.execute("SELECT alias,deaf_since,last_seen FROM seats WHERE id=?", (seat,)).fetchone()
    # Retirement and replacement also sweep pre-upgrade notices whose
    # marker was already reset. A good sample cannot end an unknown-state
    # warning because its lease lasts until the seat's next command.
    if not (force or row["deaf_since"] is not None or end_unknown and db.execute(
        "SELECT 1 FROM leases WHERE kind='unknown' AND key=?", (f"{seat}/{row['last_seen']}",)
    ).fetchone()):
        return
    # A sample or command can leave a wake in doubt. Keep its notice until
    # the matching hold clears, even across a restart on the same thread.
    held = db.execute(
        "SELECT 1 FROM threads WHERE seat=? AND wake_error='uncertain'", (seat,)
    ).fetchone()
    if not held:
        db.execute("UPDATE seats SET deaf_since=NULL WHERE id=?", (seat,))
    urgent = alert_prefix(row["alias"], True)
    plain = alert_prefix(row["alias"], False)
    closed = db.execute(
        """UPDATE obligations AS o SET closed='acted' FROM mail AS m
           WHERE o.closed IS NULL AND o.expires>? AND o.needs_response=0
             AND m.subject=o.subject AND m.rev=o.rev AND m.kind='notice' AND m.author='system'
             AND ((instr(m.title,?)=1 AND m.title IS NOT ? AND m.title IS NOT ?)
                  OR instr(m.title,?)=1 OR instr(m.title,?)=1 OR m.title=?)
           RETURNING event,subject,rev,seat""",
        (time.time(), urgent, urgent + UNCERTAIN if held else None,
         urgent + OLD_UNCERTAIN if held else None,
         plain + STALL["deaf"], plain + STALL["stalled"], plain + UNKNOWN if end_unknown else None),
    ).fetchall()
    for event, subject, rev, recipient in closed:
        tx.event("inbox.closed", subject, rev, seat=recipient, topic="system:" + recipient,
                 cause=event, reason="acted")


def alert(tx, seat, text, *, urgent=False, child_hint=None, action=None):
    parent = supervisor(tx, seat)
    if parent:
        # Only a direct parent sees the child's thread hint. Others get the plain action.
        if child_hint and tx.db.execute(
            "SELECT 1 FROM seats WHERE id=? AND parent=?", (seat, parent)
        ).fetchone():
            action = child_hint
            if claims.serving(tx.machine_id):
                child, reader = (tx.db.execute("SELECT alias,instance FROM presence WHERE id=?", (key,)).fetchone()
                                 for key in (seat, parent))
                if claims.machine_of(child["instance"]) != claims.machine_of(reader["instance"]):
                    action = f"aos inbox send {child['alias']}"
        if action:
            text += " · " + action
        mail.notice(tx, parent, text, urgent=urgent)
    else:
        tx.db.execute("UPDATE seats SET gap=? WHERE id=?", (text, seat))


def invalidate(tx, seat, execution):
    db = tx.db
    wait = db.execute(
        "DELETE FROM waits WHERE seat=? AND execution=? RETURNING generation",
        (seat, execution),
    ).fetchone()
    if wait:
        tx.event(
            "wait.ended", seat, wait[0], seat=seat,
            outcome="fenced", wait_execution=execution,
        )
    db.execute(
        "DELETE FROM merge_locks WHERE execution=? AND dispatched=0", (execution,)
    )
    # Previously started requests can still reach the provider. Expiry allows
    # inspection, never a resend based solely on execution replacement.
    db.execute(
        "UPDATE attempts SET until=0 WHERE execution=? AND status='started'",
        (execution,),
    )


def routed(db, instance, machine, *, restart=False):
    # A new harness process has no exact binding. A start after explicit
    # retirement can return to an earlier seat on this route.
    routes = [instance.route]
    if not instance.child and not instance.agent:
        routes.append(replace(instance, child=True).route)
    for route in routes:
        row = db.execute(
            """SELECT s.*,e.instance,e.route FROM executions e JOIN seats s ON s.execution=e.id
               WHERE e.route=? AND (?=0 OR s.retired IS NULL OR s.auto_memberships IS NOT NULL)
               ORDER BY e.id DESC LIMIT 1""",
            (route, restart),
        ).fetchone()
        if not row:
            continue
        # --return-to may be absent on later turns. Never take a live
        # child's seat on the strength of a shared parent thread.
        if route != instance.route and row["auto_memberships"] is None and not gone(row["instance"], machine):
            continue
        if row["retired"] is not None and row["auto_memberships"] is None:
            raise Failure("FENCED", message=fenced(db, row["id"], row["generation"]))
        return row


def value(text):
    if (isinstance(text, str) and re.fullmatch(r"[!-~]{1,128}", text)
            and not text.startswith(("/", "~", ".", "\\")) and "://" not in text
            and not re.match(r"[a-zA-Z]:[\\/]", text) and scrub(text) == text):
        return text
    return "invalid"


def configured(settings):
    result = {k: value(settings[k]) for k in ("model", "effort") if k in settings}
    if isinstance(settings.get("models"), list):
        result["models"] = list(map(value, settings["models"]))
    if isinstance(settings.get("options"), dict):
        options = result["options"] = {}
        for key, item in settings["options"].items():
            if len(options) == 16:
                break
            if (not isinstance(key, str) or not re.fullmatch("[a-zA-Z0-9_.-]{1,80}", key)
                    or re.search("token|secret|password|credential|api.?key", key, re.I)):
                continue
            if type(item) in (bool, int) or (type(item) is float and math.isfinite(item)):
                options[key] = item
            else:
                options[key] = item if value(item) != "invalid" else "…"
    return result


def snapshot(layers, role, parent=None, *, delegated=False):
    try:
        import os
        from aos.adapters.harness import AGENT_KEY

        settings = configured(layers["runtime"]["roles"].get(role, {}))
        sources = {}
        for key in settings:
            prefix = f"runtime.roles.{role}.{key}"
            for name, path in layers["sources"].items():
                if name == prefix or name.startswith(prefix + "."):
                    layer = Path(path).stem
                    if layer in ("runtime", "runtime.local"):
                        sources[key] = layer
                        if layer == "runtime.local":
                            break
        settings["sources"] = sources
        result = dict(role=value(role), configured=settings, delegated=delegated)
        if parent and re.fullmatch(r"@[A-Za-z0-9_.-]{1,80}", parent):
            result["parent"] = parent
        agent = os.environ.get(AGENT_KEY, "")
        if re.fullmatch(r"[A-Za-z0-9_-]{1,64}", agent) and scrub(agent) == agent:
            result["agent"] = agent
        return result
    except Exception:
        return None


def bind(tx, instance, target=None, *, restart=False, started=None, dispatch=None):
    db = tx.db
    old = previous(db, instance, restart=restart)
    if old and not target:
        old.check(db)
        return old
    if target:
        row = lookup(db, target)
        if old and old.execution == row["execution"] and not row["retired"]:
            return old
    else:
        row = routed(db, instance, tx.machine_id, restart=restart)
        if row and row["route"] != instance.route:
            instance = replace(instance, child=True)
    resumed = row and not target and (
        row["auto_memberships"] is not None or gone(row["instance"], tx.machine_id)
    )
    same_session = (
        resumed and instance.native and json.loads(row["instance"])[2:3] == [instance.native]
    )
    now = time.time()
    if row:
        seat = row["id"]
        generation = row["generation"] + 1
        invalidate(tx, seat, row["execution"])
        if row["auto_memberships"] is not None:
            db.executemany(
                "INSERT INTO memberships VALUES(?,?,?)",
                [(seat, board, lane) for board, lane in json.loads(row["auto_memberships"])],
            )
        # A new session needs a fresh presentation. A new turn in the
        # same session keeps its unread state, including completed follows.
        if not same_session:
            db.execute(
                "UPDATE obligations SET shown_at=NULL WHERE seat=? AND closed IS NULL",
                (seat,),
            )
            db.execute("UPDATE news SET presented=0 WHERE seat=?", (seat,))
    else:
        seat = "s" + uid()
        number = tx.allocate_number()
        generation = 1
        db.execute(
            "INSERT INTO seats(id,alias,number,last_seen) VALUES(?,?,?,?)",
            (seat, f"@seat-{number}", number, now),
        )
    if resumed:
        dispatch = None
    tx.dispatch = dispatch
    execution = db.execute(
        "INSERT INTO executions(seat,generation,instance,route,started,dispatch) VALUES(?,?,?,?,?,?)",
        (seat, generation, instance.key, instance.route, now, json.dumps(dispatch) if dispatch else None),
    ).lastrowid
    db.execute(
        """UPDATE seats SET execution=?,generation=?,last_seen=?,retired=NULL,retired_by=NULL,
                  auto_memberships=NULL,counter=counter+?,delivered=? WHERE id=?""",
        (execution, generation, now, int(bool(row)), row["delivered"] + 1 if same_session else 0, seat),
    )
    held = db.execute("""SELECT wake_error,wake_boot,wake_until FROM threads WHERE seat=? AND provider=? AND thread=?
                       AND wake_error IN ('pending','uncertain') AND wake_boot=? AND wake_until>=?""",
                      (seat, instance.thread_provider, instance.thread, claims.BOOT,
                       started if started is not None else time.monotonic())).fetchone()
    db.execute("DELETE FROM threads WHERE seat=?", (seat,))
    # Native subagents inherit the parent's environment. Only a distinct
    # harness thread gives a delegated child its own wake destination.
    if instance.thread and not instance.agent:
        db.execute(
            "INSERT INTO threads(seat,provider,thread,hint) VALUES(?,?,?,?) ON CONFLICT(provider,thread) DO NOTHING",
            (seat, *instance.thread_route, instance.wake_hint),
        )
    if held:
        db.execute("UPDATE threads SET wake_error=?,wake_boot=?,wake_until=? WHERE seat=?", (*held, seat))
    if row:
        clear_alerts(tx, seat, end_unknown=True, force=True)
    tx.actor = seat
    tx.execution = execution
    if resumed:
        tx.event("seat.resumed", seat, generation)
    elif row:
        tx.event("seat.taken_over", seat, generation, **({"dispatch": dispatch} if dispatch else {}))
        alert(
            tx,
            seat,
            f"{'Takeover' if target else 'Duplicate instance'} on {row['alias']} · execution {execution}"
            + (
                ""
                if supervisor(tx, seat)
                else f" · Tell the user. In the intended session run aos seat takeover {row['alias']}"
            ),
        )
    return Token(seat, execution, generation)


def unlinked(db, row):
    """The harness thread of an active seat that has no link to it, from its presence row."""
    if row["thread"] or not row["role"] or row["retired"] is not None:
        return

    def identity(key):
        try:
            return json.loads(key)[4:6]
        except (ValueError, TypeError):
            return []

    # A native subagent, or a session that reports to a seat of this thread, runs inside it.
    own = identity(row["instance"])
    if len(own) < 2 or own[0] or not own[1]:
        return
    parent = db.execute("SELECT instance FROM presence WHERE id=?", (row["parent"],)).fetchone()
    if not parent or identity(parent[0])[1:] != own[1:]:
        return own[1]


def holder(db, route):
    return db.execute(
        "SELECT s.id,s.alias FROM threads t JOIN seats s ON s.id=t.seat WHERE t.provider=? AND t.thread=?", route
    ).fetchone()


def missing_link(db, row):
    if route := unlinked(db, row):
        old = holder(db, route)
        return " · no thread link" + (f" · thread held by {old['alias']}" if old else "")
    return ""


def take(tx, route):
    tx.db.execute("INSERT INTO threads(seat,provider,thread,hint) VALUES(?,?,?,?)",
                  (tx.actor, *route, getattr(tx, "wake_hint", None)))


def link(tx):
    """At an explicit start, take a free thread or name the seat that holds it.

    AOS cannot know that one session replaced another. The session decides.
    """
    db = tx.db
    route = unlinked(db, db.execute("SELECT * FROM presence WHERE id=?", (tx.actor,)).fetchone())
    if not route:
        return
    old = holder(db, route)
    if not old:
        return take(tx, route)
    text = (f"This T3 thread is still linked to {old['alias']}. AOS cannot see or wake this seat. If this session "
            f"replaced it, run aos seat retire {old['alias']}. Your seat then gets the link.")
    held = db.execute(
        """SELECT a.id,group_concat(s.topic,', ') FROM assignments a LEFT JOIN assignment_scopes s ON s.assignment=a.id
           WHERE a.claimant=? AND a.status='claimed' GROUP BY a.id ORDER BY a.id""", (old["id"],)
    ).fetchall()
    if held:
        text += " Retiring releases its claims: " + ", ".join(f"{key} ({topics})" for key, topics in held) + "."
    return text + " A subagent, or a session that is not sure, leaves the link alone and asks its parent."


def start(tx, role, assignment=None, parent=None):
    db = tx.db
    seat = db.execute("SELECT * FROM seats WHERE id=?", (tx.actor,)).fetchone()
    if seat["role"] and seat["role"] != role:
        raise Failure("CONFLICT", message="Seat already has a role")
    alias = f"@{role}-{seat['number']}"
    return_to = lookup(db, parent) if parent else None
    parent_id = return_to["id"] if return_to else seat["parent"]
    if parent_id == tx.actor:
        raise Failure("CONFLICT", message="Cannot delegate to yourself")
    if assignment:
        result = claim(tx, tx.actor, assignment, role, return_to)
        if isinstance(result, Failure):
            return result
        parent_id = parent_id or result
    if not seat["role"]:
        db.execute(
            "UPDATE seats SET role=?,alias=?,started=?,parent=? WHERE id=?",
            (role, alias, time.time(), parent_id, tx.actor),
        )
        dispatch = getattr(tx, "dispatch", None)
        tx.event("seat.started", tx.actor, assignment=assignment, role=role,
                 **({"dispatch": dispatch} if dispatch else {}))
    elif parent and parent_id != seat["parent"]:
        raise Failure("CONFLICT", message="Seat already started with another parent")
    return alias


def claim(tx, seat, assignment, role=None, return_to=None):
    record = tx.db.execute(
        "SELECT * FROM assignments WHERE id=?", (assignment,)
    ).fetchone()
    if (
        return_to
        and record
        and record["status"] == "claimed"
        and record["claimant"] == return_to["id"]
    ):
        raise Failure(
            "USAGE",
            message=f"Your parent {return_to['alias']} holds {assignment}. Please omit --assignment.",
        )
    if not record or record["role"] != role:
        raise Failure("USAGE", message="Unknown assignment or wrong role")
    if record["status"] == "done":
        raise Failure("CONFLICT", message=f"{assignment} is done")
    if record["status"] == "withdrawn":
        raise Failure("CONFLICT", message=f"{assignment} is withdrawn")
    if record["status"] == "pending":
        # The creator sees this change in the next inbox snapshot. It is
        # informational, so it creates no obligation or wake of its own.
        creator = record["creator"]
        notify = creator
        if creator == seat or (return_to and return_to["id"] == creator):
            notify = None
        transition(tx, record, "claimed", seat, notify=notify)
        transfer(tx, assignment, seat)
        deliver_pending(tx, assignment, seat, role)
        return notify
    elif record["claimant"] != seat or record["status"] != "claimed":
        return Failure(
            "ALREADY_CLAIMED",
            message=f"{assignment} already claimed",
            claimant=record["claimant"],
        )


def transition(tx, row, status, claimant, *, notify=None, endpoint=None, **evidence):
    key = row["id"]
    now = time.time()
    change = tx.event(
        "assignment." + status, key, previous=row["claimant"], claimant=claimant, **evidence
    )
    tx.db.execute(
        "UPDATE assignments SET status=?,claimant=?,updated=?,event=?,endpoint=? WHERE id=?",
        (status, claimant, now, change["id"], endpoint, key),
    )
    tx.db.execute(
        "INSERT INTO assignment_changes VALUES(?,?,?,?,?,?,?)",
        (key, change["id"], now, status, row["claimant"], claimant, notify),
    )
    if row["status"] == "claimed" and (status != "claimed" or claimant != row["claimant"]):
        from . import waits
        waits.clear_if_finished(tx, row["claimant"])
    if status == "claimed" and claimant != row["claimant"]:
        for (topic,) in tx.db.execute(
            "SELECT topic FROM assignment_scopes WHERE assignment=?", (key,)
        ).fetchall():
            mail.tell_earlier(tx, topic, (claimant,))


def assign(tx, topics, role, board, lane, brief, source):
    for topic in topics:
        mail.link(tx.db, topic, board, lane)
    if source:
        owner = lookup(tx.db, source)["id"]
        rows = tx.db.execute(
            """SELECT a.* FROM assignments a JOIN assignment_scopes s ON s.assignment=a.id
             WHERE s.topic=? AND role=? AND claimant=? AND status='claimed' AND board=? AND lane=?""",
            (topics[0], role, owner, board, lane),
        ).fetchall()
        if not rows:
            raise unassigned(tx, topics, role, board, lane, source, owner)
        if len(rows) > 1:
            ids = [row["id"] for row in rows]
            raise Failure(
                "AMBIGUOUS",
                message=f"{source} holds {len(ids)} assignments for {topics[0]}: {', '.join(ids)}. Release the one to move",
                next=f"aos board release {ids[0]}",
                choices=ids,
            )
        transition(tx, rows[0], "pending", None)
        return rows[0]["id"]
    key = "a" + str(tx.allocate_number())
    now = time.time()
    event = tx.event("assignment.created", key)
    tx.db.execute(
        """INSERT INTO assignments(id,event,board,lane,role,creator,brief,status,created,updated)
                     VALUES(?,?,?,?,?,?,?,'pending',?,?)""",
        (key, event["id"], board, lane, role, tx.actor, brief, now, now),
    )
    tx.db.executemany(
        "INSERT INTO assignment_scopes VALUES(?,?)", [(key, t) for t in topics]
    )
    return key


def unassigned(tx, topics, role, board, lane, source, owner):
    def command(role, board, lane):
        words = ["aos", "board", "assign", *topics, "--role", role]
        if not topics[0].startswith("lane:"):
            if board != getattr(tx.routing, "project", {}).get("board", board):
                words += ["--board", board]
            if lane:
                words += ["--lane", lane]
        return " ".join(words)

    # A claim under another role, board or lane is easy to miss. A second
    # assignment for the same work would hide it.
    others = tx.db.execute(
        """SELECT a.* FROM assignments a JOIN assignment_scopes s ON s.assignment=a.id
           WHERE s.topic=? AND claimant=? AND status='claimed' ORDER BY a.id""",
        (topics[0], owner),
    ).fetchall()
    if not others:
        return Failure("NOT_FOUND", message=f"{source} holds no assignment for {topics[0]}",
                       next=command(role, board, lane))
    text = ", ".join(
        f"{row['id']} (role {row['role']}, board {row['board']}" + (f", lane {row['lane']}" if row["lane"] else "") + ")"
        for row in others
    )
    match = next((row for row in others if row["role"] == role), None)
    return Failure(
        "NOT_FOUND",
        message=f"{source} holds no such assignment for {topics[0]}. It holds {text}",
        next=f"{command(role, match['board'], match['lane'])} --from {source}" if match else command(role, board, lane),
    )


def release(tx, key):
    row = tx.db.execute(
        "SELECT * FROM assignments WHERE id=? AND status='claimed'", (key,)
    ).fetchone()
    if not row:
        raise Failure("CONFLICT", message="No claimed assignment")
    transition(tx, row, "pending", None)


def finish(tx, row, **evidence):
    transition(tx, row, "done", row["claimant"], **evidence)
    tx.db.execute("DELETE FROM pending_mail WHERE assignment=?", (row["id"],))


def complete(tx, key):
    row = tx.db.execute("SELECT * FROM assignments WHERE id=?", (key,)).fetchone()
    if not row:
        raise Failure("USAGE", message="Unknown assignment")
    if row["status"] == "withdrawn":
        raise Failure("CONFLICT", message=f"{key} is withdrawn")
    if row["status"] != "done":
        finish(tx, row)
    elif row["endpoint"]:
        # An explicit completion remains final even after an automatic one.
        tx.db.execute("UPDATE assignments SET endpoint=NULL WHERE id=?", (key,))


def withdraw(tx, key, reason):
    """End work that no seat holds. It stays final when its topic closes or reopens."""
    row = tx.db.execute(
        "SELECT a.*,s.alias FROM assignments a LEFT JOIN seats s ON s.id=a.claimant WHERE a.id=?", (key,)
    ).fetchone()
    if not row:
        raise Failure("USAGE", message="Unknown assignment")
    if row["status"] == "claimed":
        raise Failure(
            "CONFLICT",
            message=f"{row['alias']} holds {key}. Tell it to stop and to run aos board release {key}. Then withdraw it.",
        )
    if row["status"] != "pending":
        raise Failure("CONFLICT", message=f"{key} is {row['status']}")
    transition(tx, row, "withdrawn", None, reason=reason)
    # Reports show the brief, so the reason stays visible without the event history.
    tx.db.execute(
        "UPDATE assignments SET brief=? WHERE id=?",
        (" · ".join(filter(None, (row["brief"], "withdrawn: " + reason))), key),
    )
    tx.db.execute("DELETE FROM pending_mail WHERE assignment=?", (key,))


def reopen(tx, topic, **evidence):
    if not tx.db.execute(
        "UPDATE topics SET ended_at=NULL WHERE id=? AND ended_at IS NOT NULL", (topic,)
    ).rowcount:
        return
    rows = tx.db.execute(
        """SELECT a.*,s.retired,s.auto_memberships FROM assignment_scopes x
           JOIN assignments a ON a.id=x.assignment LEFT JOIN seats s ON s.id=a.claimant
           WHERE x.topic=? AND a.status='done' AND a.endpoint IS NOT NULL""",
        (topic,),
    ).fetchall()
    for row in rows:
        claimant = row["claimant"]
        if row["retired"] is not None and row["auto_memberships"] is None:
            claimant = None
        transition(
            tx, row, "claimed" if claimant else "pending", claimant,
            topic=topic, reason="reopened", **evidence,
        )


def observe_endpoints(tx, states, **evidence):
    """Apply the whole receipt before testing assignments that span several topics."""
    if operation := evidence.get("operation"):
        evidence["cause"] = sync.confirmation(tx.db, operation)
    closed = {}
    for topic, (state, ended_at) in states.items():
        if state == "open":
            reopen(tx, topic, **evidence)
        elif state in ("closed", "merged") and ended_at is not None:
            closed[topic] = ended_at
    completed = []
    # Keep the last closure as the trigger when a receipt closes several scopes.
    for topic in sorted(closed, key=closed.get):
        ended_at = closed[topic]
        tx.db.execute("UPDATE topics SET ended_at=? WHERE id=?", (ended_at, topic))
        rows = tx.db.execute(
            """SELECT a.* FROM assignment_scopes x JOIN assignments a ON a.id=x.assignment
               WHERE x.topic=? AND a.status IN ('pending','claimed') AND a.created<?
               AND NOT EXISTS (
                 SELECT 1 FROM assignment_scopes other JOIN topics t ON t.id=other.topic
                 WHERE other.assignment=a.id AND (t.ended_at IS NULL OR t.ended_at<=a.created)
               )""",
            (topic, ended_at),
        ).fetchall()
        for row in rows:
            finish(tx, row, endpoint=topic, topic=topic, reason="endpoint", **evidence)
            completed.append(row["id"])
    return completed


def release_notice(held, role):
    return (f"Released {', '.join(held)}. To reclaim a pending assignment, run "
            f"aos seat start {role} --assignment {held[0]}.")


def retire(tx, alias=None):
    from . import router
    from .waits import held as waits_held, live

    db = tx.db
    row = lookup(db, alias) if alias else tx.token.check(db)
    seat = row["id"]
    if row["retired"] and row["auto_memberships"] is None:
        return
    if seat != tx.actor and live(
        db.execute("SELECT * FROM waits WHERE seat=?", (seat,)).fetchone()
    ):
        raise Failure(
            "CONFLICT", message=f"{alias} has a live wait. Stop the wait first."
        )
    held = [
        key
        for (key,) in db.execute(
            "SELECT id FROM assignments WHERE claimant=? AND status='claimed' ORDER BY id",
            (seat,),
        )
    ]
    if not alias and held:
        raise Failure(
            "CONFLICT",
            message=(
                f"{row['alias']} holds {', '.join(held)}. Complete or release each assignment first. "
                "A delegated subagent shares this seat and must never retire it."
            ),
            next=f"aos board complete {held[0]} or aos board release {held[0]}",
        )
    for key in held:
        release(tx, key)
    gap = release_notice(held, row["role"]) if held else RETIREMENT_NOTICE
    invalidate(tx, seat, row["execution"])
    db.execute("DELETE FROM memberships WHERE seat=?", (seat,))
    db.execute(
        """UPDATE seats SET retired=?,retired_through=generation,retired_by=?,counter=counter+1,
           auto_memberships=NULL,gap=? WHERE id=?""",
        (time.time(), tx.actor if seat != tx.actor else None, gap, seat),
    )
    thread = db.execute("DELETE FROM threads WHERE seat=? RETURNING wake_error,provider,thread", (seat,)).fetchone()
    clear_alerts(tx, seat, end_unknown=True, force=True)
    if not thread or not waits_held(thread):
        router.settle_notices(tx, seat)
    if thread and seat != tx.actor:
        # Hand over at once. A child that starts before the actor's next start could take a free link.
        actor = db.execute("SELECT * FROM presence WHERE id=?", (tx.actor,)).fetchone()
        route = actor and unlinked(db, actor)
        if route == [thread["provider"], thread["thread"]]:
            take(tx, route)
    tx.event("seat.retired", seat)


def transfer(tx, key, recipient):
    prior = tx.db.execute(
        """SELECT previous FROM assignment_changes WHERE assignment=? AND status='pending'
          AND previous IS NOT NULL ORDER BY at DESC LIMIT 1""",
        (key,),
    ).fetchone()
    if not prior or prior[0] == recipient:
        return
    rows = tx.db.execute(
        """SELECT o.*,m.topic FROM obligations o JOIN messages m ON m.id=o.subject
       JOIN assignment_scopes s ON m.topic=s.topic WHERE s.assignment=? AND o.seat=? AND o.closed IS NULL
       AND o.expires>? AND EXISTS(SELECT 1 FROM obligation_reasons r WHERE r.event=o.event AND reason=?)""",
        (key, prior[0], time.time(), "assignment:" + key),
    ).fetchall()
    for row in rows:
        reasons = [
            tuple(r)
            for r in tx.db.execute(
                "SELECT reason,closure FROM obligation_reasons WHERE event=? AND (reason=? OR closure=?)",
                (row["event"], "assignment:" + key, tx.routing.reply),
            )
        ]
        receive(tx, recipient, row, reasons)
        tx.db.executemany(
            "DELETE FROM obligation_reasons WHERE event=? AND reason=? AND closure=?",
            [(row["event"], *pair) for pair in reasons],
        )
        tx.db.execute(
            "UPDATE obligations SET needs_response=0 WHERE event=?", (row["event"],)
        )
        tx.db.execute(
            """UPDATE obligations SET closed='transferred' WHERE event=? AND NOT EXISTS
                     (SELECT 1 FROM obligation_reasons WHERE event=?)""",
            (row["event"], row["event"]),
        )


def deliver_pending(tx, key, recipient, role):
    now = time.time()
    rows = tx.db.execute(
        """SELECT p.subject,p.rev,m.topic,f.kind,f.created AS opened,f.created AS due,
                  f.expires,NULL AS event
           FROM pending_mail p JOIN messages m ON m.id=p.subject AND m.rev=p.rev
           JOIN mail f ON f.subject=p.subject AND f.rev=p.rev
           WHERE p.assignment=? AND f.author!=? AND f.expired=0 AND f.expires>?
             AND f.created>? ORDER BY m.number""",
        (key, recipient, now, now - getattr(tx.routing, "obligation_days", 30) * 86400),
    ).fetchall()
    for row in rows:
        reasons = list(
            tx.routing.reasons(
                row["kind"], "assignment:" + key, role == tx.routing.assignment_role
            )
        )
        receive(tx, recipient, row, reasons)
    tx.db.execute("DELETE FROM pending_mail WHERE assignment=?", (key,))


def receive(tx, recipient, row, reasons):
    existing = tx.db.execute(
        "SELECT * FROM obligations WHERE seat=? AND subject=? AND rev=?",
        (recipient, row["subject"], row["rev"]),
    ).fetchone()
    if existing and existing["answered"] and row["topic"].startswith(("board:", "lane:")):
        # The question has its answer. On an issue or PR, the new owner must still answer.
        return
    if existing:
        tx.db.executemany(
            "INSERT OR IGNORE INTO obligation_reasons VALUES(?,?,?)",
            [(existing["event"], *pair) for pair in reasons],
        )
        tx.db.execute(
            """UPDATE obligations SET opened=min(opened,?),due=min(due,?),predecessor=?,closed=NULL,
                shown_at=NULL,acknowledged=NULL,needs_response=max(needs_response,?),urgent=max(urgent,?) WHERE seat=? AND subject=? AND rev=?""",
            (
                row["opened"],
                row["due"],
                row["event"],
                any(c == tx.routing.reply for r, c in reasons),
                any(r in tx.routing.urgent for r, c in reasons),
                recipient,
                row["subject"],
                row["rev"],
            ),
        )
        tx.db.execute("UPDATE seats SET counter=counter+1 WHERE id=?", (recipient,))
    else:
        mail.open_items(
            tx,
            row["subject"],
            row["rev"],
            row["topic"],
            {recipient: reasons},
            row["expires"],
            opened=row["opened"],
            predecessor=row["event"],
        )
