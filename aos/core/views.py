"""Select immutable page data in a snapshot. Read files after leaving SQLite."""

from dataclasses import dataclass
import json
import re
import time
from . import claims, mail, content
lazy import hashlib
lazy from . import waits, polling, seats
from .store import Failure

SELECT = """
 SELECT m.number,m.id,m.rev,m.topic,p.title,p.kind,p.author,p.created,
        r.body,f.retired,f.digest,o.expires AS obligation_expires,coalesce(f.size,0) AS size,o.closed,o.shown_at,o.urgent,o.event AS obligation, o.needs_response AS required,o.acknowledged,
        coalesce(a.alias,p.author) AS sender FROM messages m JOIN mail p ON p.subject=m.id AND p.rev=m.rev
 JOIN revisions r ON r.subject=m.id AND r.rev=m.rev LEFT JOIN files f ON f.id=r.body
 LEFT JOIN seats a ON a.id=p.author LEFT JOIN obligations o
 ON o.subject=m.id AND o.rev=m.rev AND o.seat=?
"""
OPEN = "o.seat IS NOT NULL AND o.closed IS NULL AND min(o.expires,p.expires)>?"
ORDER = " ORDER BY o.urgent DESC,o.due,o.seq"


@dataclass
class Page:
    lines: list
    rows: list
    compact: bool = True
    offset: int = 0
    budget: int = 65536
    target: str = ""
    tail: str = ""
    inspect: str | None = None

    def render(self, store):
        lines = list(self.lines)
        ids = []
        unread = []
        left = self.budget
        for row in self.rows:
            key = mail.label(row["number"], row["rev"], row["kind"])
            title = row["title"]
            required = row["required"]
            open_item = (
                row["obligation"] is not None
                and not row["closed"]
                and row["obligation_expires"] > time.time()
            )
            lines.append(
                f"{'OPEN' if open_item else 'MAIL'} {key} · {row['sender'] or 'system'} · {title} · {row['size']} B"
                + (" · reply required" if required and open_item else "")
            )
            attachments = []
            if not self.compact:
                for file, size, retired in row["attachments"]:
                    hint = "pruned" if retired is not None else f"{size} B · aos inbox attachment {file}"
                    attachments.append(f"attachment {file} · {hint}")
            if row["retired"]:
                lines.append("body pruned")
                lines.extend(attachments)
                continue
            if self.compact and row["size"] > 160 and (
                row["size"] != len(title.encode())
                or row["digest"] != hashlib.sha256(title.encode()).hexdigest()
            ):
                unread.append(key)
                continue
            try:
                data = content.read(store, row["body"]) if row["body"] else b""
            except Failure as exc:
                if exc.details.get("reason") != "retired":
                    raise
                lines.append("body pruned")
                lines.extend(attachments)
                continue
            if not self.compact:
                segment = data[self.offset : self.offset + left].decode(
                    "utf8", errors="ignore"
                )
                consumed = len(segment.encode())
                if segment:
                    lines.append(segment)
                if self.offset + consumed < len(data):
                    lines.append(
                        f"more: aos inbox read {self.target}"
                        + (" --seat " + self.inspect if self.inspect else "")
                        + f" --after m{row['number']}@{row['rev']}:{self.offset + consumed}"
                    )
                    break
                lines.extend(attachments)
                left -= consumed
                self.offset = 0
            elif data and data != title.encode():
                lines.append(data.decode())
            if open_item and not row["acknowledged"]:
                ids.append(key)
        if unread:
            lines.append("aos inbox read " + " ".join(unread) + (" --seat " + self.inspect if self.inspect else ""))
        if ids:
            lines.append("aos ack " + " ".join(ids))
        if self.tail:
            lines.append(self.tail)
        return "\n".join(lines)


def controls(db, seat):
    # The + stops SQLite from reading all messages in number order to avoid a small sort.
    return db.execute(
        """SELECT d.*,m.expires FROM active_directives d
           JOIN mail m ON m.subject=d.subject AND m.rev=d.rev WHERE d.kind IN ('pause','drain','hold','defer','priority')
           AND EXISTS (SELECT 1 FROM members b WHERE b.seat=? AND b.board=d.board
                       AND (d.lane='' OR d.lane=b.lane)) ORDER BY +d.number""",
        (seat,),
    )


def control_summary(db, seat, board=None):
    return "".join(
        f" · {'paused' if d['kind'] == 'pause' else 'drained'}=d{d['number']}@{d['rev']} {d['scope']}"
        for d in controls(db, seat)
        if d["kind"] in ("pause", "drain") and (board is None or d["board"] == board)
    )


def compact(db, seat, *, present=False, now=None, starting=False, waiting=False, accountable="owner"):
    now = time.time() if now is None else now
    who = db.execute("SELECT * FROM seats WHERE id=?", (seat,)).fetchone()
    health = "unknown"
    feed = db.execute(
        """SELECT f.topic,f.observed,(f.error IS NOT NULL OR f.failures>0) AS failed,
                  json_extract(f.spec,'$.host') AS host,
                  (s.complete<s.cursor) AS stale, s.cursor
           FROM feeds f JOIN sources s ON s.id=f.id
           WHERE f.topic IN (
               SELECT topic FROM subscriptions WHERE seat=?
               UNION SELECT x.topic FROM assignments a JOIN assignment_scopes x ON x.assignment=a.id
               WHERE a.claimant=? AND a.status='claimed')
           ORDER BY failed DESC, stale DESC, f.observed LIMIT 1""",
        (seat, seat),
    ).fetchone()
    until = feed and feed["host"] == "github.com" and polling.limited(polling.root_of(db))
    if until:
        health = f"{polling.notice(until)} · aos report {feed['topic']}"
    elif feed and feed["failed"]:
        age = (
            f"last success {max(0, int(now - feed['observed']))}s ago"
            if feed["observed"]
            else "no successful read"
        )
        health = f"down · {age} · aos report {feed['topic']}"
    elif feed and feed["cursor"]:
        health = "stale" if feed["stale"] else "complete"
    lines = [f"{who['alias']} · source {health}"]
    for d in controls(db, seat):
        if not starting and (d["expires"] <= now or d["author"] == seat):
            continue
        lines.append(
            f"CONTROL d{d['number']}@{d['rev']} · {d['kind']} · {d['scope']} · {d['code']}"
        )
    if who["gap"]:
        lines.append("GAP " + who["gap"])
    for assignment, alias in db.execute(
        """SELECT c.assignment,s.alias FROM assignment_changes c JOIN seats s ON s.id=c.claimant
           WHERE c.notify=? ORDER BY c.at""",
        (seat,),
    ):
        lines.append(f"{assignment} claimed by {alias}")
    for topic, status in db.execute(
        """SELECT s.topic,a.status FROM assignments a JOIN assignment_scopes s ON a.id=s.assignment
                             WHERE a.claimant=? AND a.status='claimed' ORDER BY s.topic""",
        (seat,),
    ):
        lines.append(f"STATE {topic} · {status}")
    latest = set()
    released = []
    older = []
    for item in db.execute(
        "SELECT rowid,* FROM news WHERE seat=? ORDER BY topic,rowid DESC", (seat,)
    ):
        if item["kind"].startswith("released:"):
            released.append(item["summary"])
            older.append((item["rowid"],))
            continue
        if item["kind"] == "earlier" or item["kind"].startswith("seen:"):
            # Useful once. It never becomes the STATE of the topic. A wait that
            # timed out removes nothing, so it leaves the line for the next view.
            if waiting and not present:
                continue
            lines.append(f"NEWS {item['topic']} · {item['summary']}")
            older.append((item["rowid"],))
            continue
        if item["topic"] in latest:
            older.append((item["rowid"],))
        else:
            latest.add(item["topic"])
            lines.append(f"STATE {item['topic']} · {item['summary']}")
        if not item["presented"]:
            lines.append(f"NEWS {item['topic']} · {item['summary']}")
    if released:
        lines.append("ALERT not acknowledged: " + " | ".join(released))
    rows = db.execute(SELECT + " WHERE " + OPEN + ORDER, (seat, now)).fetchall()
    if present:
        db.execute("UPDATE assignment_changes SET notify=NULL WHERE notify=?", (seat,))
        db.execute(
            "UPDATE obligations SET shown_at=? WHERE seat=? AND closed IS NULL AND expires>? AND shown_at IS NULL",
            # A background wait may lose its output when the harness stops it.
            # Only a foreground presentation is known at the seat's last activity.
            (now if waiting else who["last_seen"], seat, now),
        )
        # Keep only the current STATE for each topic after presenting its NEWS.
        db.executemany("DELETE FROM news WHERE rowid=?", older)
        db.execute("UPDATE news SET presented=1 WHERE seat=? AND presented=0", (seat,))
        db.execute("UPDATE seats SET delivered=counter,gap=NULL WHERE id=?", (seat,))
    if not waits.holds_work(db, seat, accountable):
        lines.append("HOLDS nothing")
    return Page(lines, rows, tail="This is your full inbox view.")


def read(db, seat, target, after, budget, board, inspect=None):
    if not 4 <= budget <= 1048576:
        raise Failure(
            "USAGE", message="Read budget must be between 4 and 1048576 bytes"
        )
    args = [seat, time.time()]
    where = "(p.expires>? OR (p.closed_at IS NOT NULL AND NOT p.expired)) AND (m.topic NOT LIKE 'dm:%' OR m.topic IN (SELECT id FROM topics WHERE left_seat=? OR right_seat=?)) AND (m.topic NOT LIKE 'system:%' OR m.topic=?)"
    args.extend((seat, seat, "system:" + seat))
    if not target:
        where += " AND o.seat IS NOT NULL AND o.closed IS NULL AND o.expires>unixepoch('subsec')"
    elif all(map(mail.REFERENCE.fullmatch, target.split())):
        roots = [mail.find(db, key, seat)["root"] for key in target.split()]
        where += " AND p.root IN (SELECT value FROM json_each(?))"
        args.append(json.dumps(roots))
    else:
        where += " AND m.topic=?"
        args.append(mail.topic_key(db, seat, mail.address(target, board)))
    offset = 0
    if after:
        match = re.fullmatch(r"m(\d+)@(\d+):(\d+)", after)
        if not match:
            raise Failure("USAGE")
        number, rev, offset = map(int, match.groups())
        where += " AND m.number>=?"
        args.append(number)
    rows = db.execute(
        SELECT + " WHERE " + where + " ORDER BY m.number", args
    ).fetchall()
    if after and (
        not rows
        or (rows[0]["number"], rows[0]["rev"]) != (number, rev)
        or offset > rows[0]["size"]
    ):
        raise Failure("SUPERSEDED", message="Page changed, restart the read")
    revisions = {row["id"]: row["rev"] for row in rows}
    attachments = {subject: [] for subject in revisions}
    for subject, file, size, retired in db.execute(
        """SELECT subject,id,size,retired FROM files
           WHERE kind='attachment' AND (subject,rev) IN (SELECT key,value FROM json_each(?))
           ORDER BY rowid""",
        (json.dumps(revisions),),
    ):
        attachments[subject].append((file, size, retired))
    rows = [dict(row, attachments=attachments[row["id"]]) for row in rows]
    return Page([], rows, False, offset, budget, target or "", inspect=inspect)


@dataclass
class Roster:
    rows: list
    hidden: int = 0

    def render(self):
        lines = []
        for row in self.rows:
            scopes = ", ".join(f"{s['assignment']} {s['topic']}" for s in row["scopes"])
            lines.append(
                f"{row['alias']} · {row['role'] or 'unbound'} · {scopes} · {row['route'] or '-'} · {row['listener']}"
                f" · changes {row['changes']} · last seen {row['last_seen']:.3f} · {row['gap'] or ''}"
                + row["controls"]
            )
        if self.hidden:
            lines.append(f"{self.hidden} retired seat{'s' if self.hidden != 1 else ''} · aos seat list --verbose")
        return "\n".join(lines)


def quiet_retired(db):
    """Exclude seats with outstanding responsibilities, controls or trouble.

    Automatic retirement needs a dormant thread. A later failed read, which leaves
    availability empty, says nothing new about that seat."""
    candidates = db.execute(f"""
        SELECT id FROM presence WHERE alias IS NOT NULL AND retired IS NOT NULL
          AND process IS NULL AND wake_error IS NULL
          AND (((thread IS NULL OR availability='dormant') AND restriction IS NULL)
               OR (auto_memberships IS NOT NULL AND {claims.t3_sql('provider')}
                   AND (availability IS NULL OR availability IN ('archived','missing'))))
        EXCEPT SELECT claimant FROM assignments WHERE status IS NULL OR status NOT IN ('done','withdrawn')
        EXCEPT SELECT seat FROM current_obligations WHERE closed IS NULL AND expires>unixepoch('subsec')
        EXCEPT SELECT holder FROM merge_locks
        EXCEPT SELECT seat FROM subscriptions
        EXCEPT SELECT parent FROM seats WHERE retired IS NULL
        EXCEPT SELECT author FROM mail WHERE kind='ask' AND expired=0 AND closed_at IS NULL AND expires>unixepoch('subsec')
        EXCEPT SELECT b.seat FROM members b JOIN active_directives d ON d.board=b.board
            AND (d.lane='' OR d.lane=b.lane) WHERE d.kind IN ('pause','drain')
        EXCEPT SELECT seat FROM outbox WHERE quarantine IS NOT 0
            OR (stop IS NOT 'resolved' AND stop IS NOT 'expired' AND status IS NOT 'confirmed')
        EXCEPT SELECT coalesce(e.seat,x.actor,o.seat) FROM attempts t
            LEFT JOIN executions e ON e.id=t.execution LEFT JOIN actions x ON x.id=t.operation
            LEFT JOIN outbox o ON o.id=t.operation
            WHERE t.quarantine IS NOT 0 OR t.status IS NULL OR t.status NOT IN ('confirmed','rejected','absent','resolved')
        """)
    hidden = {r[0] for r in candidates}
    for seat, role, gap in db.execute("SELECT id,role,gap FROM seats WHERE retired IS NOT NULL AND gap IS NOT NULL"):
        if seat not in hidden or gap in ("", seats.RETIREMENT_NOTICE):
            continue
        released = gap.removeprefix("Released ").partition(".")[0].split(", ")
        if gap != seats.release_notice(released, role) or db.execute("""
            SELECT 1 FROM json_each(?) x LEFT JOIN assignments a ON a.id=x.value
            WHERE a.status IS NULL OR a.status NOT IN ('done','withdrawn') LIMIT 1""", (json.dumps(released),)).fetchone():
            hidden.remove(seat)
    return hidden


def roster(db, grace, machine, park_owner="owner", *, compact=False):
    rows = []
    hidden = quiet_retired(db) if compact else set()
    parking_cache = {}
    for row in db.execute("""SELECT * FROM presence WHERE alias IS NOT NULL
                           AND id NOT IN (SELECT value FROM json_each(?)) ORDER BY number""",
                          (json.dumps(list(hidden)),)):
        scopes = [
            dict(assignment=a, topic=t)
            for a, t in db.execute(
                """SELECT a.id,x.topic FROM assignments a JOIN assignment_scopes x ON x.assignment=a.id WHERE a.claimant=? AND a.status='claimed'""",
                (row["id"],),
            )
        ]
        provider, thread = row["provider"], row["thread"]
        route = f"thread:{provider}:{thread}" if thread else row["route"]
        if not row["role"]:
            provider = thread = route = None
        listener = waits.describe(row, grace, machine, compact=compact,
                                  parking=waits.parked(db, row, park_owner, cache=parking_cache)) + seats.missing_link(db, row)
        if compact and thread and f"thread={thread}" in listener:
            route = provider
        rows.append(dict(
            alias=row["alias"], role=row["role"], scopes=scopes, route=route,
            provider=provider, thread=thread, listener=listener,
            changes=row["counter"] - row["delivered"], last_seen=row["last_seen"],
            gap=row["gap"], controls=control_summary(db, row["id"]),
        ))
    return Roster(rows, len(hidden))
