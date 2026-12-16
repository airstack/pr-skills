"""Scope resolution, message lifecycle and execution-specific receipts (#189)."""

from __future__ import annotations

import re

from aos_binding import active, resolve
from aos_mail_store import database, locked, membership
import aos_env
import aos_seatrec
from aos_state import now, Refused

LIMIT = 10
REMOVED = {"cleared", "cancelled", "resumed", "released"}


def expect(condition, reason):
    if not condition:
        raise Refused(reason)


def scope(row):
    return row["scope"], row["target"]


def live(seat):
    return seat.get("status") in ("assigned", "active")


def persistent(row):
    return row["op"] in ("control", "keyed")


def descendants(seats, person):
    found = {person}
    children = {}
    for s in seats.values():
        children.setdefault(s.get("parent"), []).append(s["id"])
    todo = [person]
    while todo:
        for sid in children.get(todo.pop(), ()):
            if sid not in found:
                found.add(sid)
                todo.append(sid)
    return found


class Inbox:
    def __init__(self, data, db, actor, execution, changes=None):
        self.db = db
        self.changes = changes
        self.data = data
        self.seats = data["seats"]
        self.actor = actor
        self.sid = actor["id"]
        self.run = execution["id"]
        self.director = actor["skill"] == "pr-director"
        self.tree = descendants(self.seats, self.sid)
        self.managed = set()
        self.landing_targets = set()
        lease = data.get("landing", {}).get("lease") or {}
        for entry in data.get("landing", {}).get("queue", []):
            owner = entry["owner"]
            if data.get("assignments", {}).get(owner, {}).get("root") != lease.get("root"):
                continue
            if lease.get("merger") == self.sid:
                self.landing_targets.add(owner)
            if self.sid == owner and lease.get("merger"):
                self.landing_targets.add(lease["merger"])
        if actor["skill"] in ("pr-coordinator", "pr-owner") or not actor.get("parent"):
            for sid in self.tree:
                if data.get("roots"):
                    self.managed.add(("seat", sid))
                    record = data.get("assignments", {}).get(sid) or data["roots"].get(sid)
                    if record:
                        for kind in ("pr", "issue"):
                            self.managed.update((kind, str(n)) for n in record[kind + "s"])
                else:
                    self.managed.update(
                        pair for pair in membership(self.seats[sid]) if pair[0] in ("pr", "issue", "seat")
                    )
            if actor["skill"] == "pr-coordinator" and actor.get("mode") == "board" and actor.get("lane"):
                self.managed.add(("lane", actor["lane"]))
        self.refresh = set()

    def admin(self, pair):
        return self.director or pair in self.managed

    def recipient(self, row, seat):
        if persistent(row):
            return scope(row) in membership(seat)
        return (
            self.db.execute("SELECT 1 FROM audience WHERE id=? AND seat=?", (row["id"], seat["id"])).fetchone()
            is not None
        )

    def visible(self, row):
        return row["sender"] == self.sid or self.admin(scope(row)) or self.recipient(row, self.actor)

    def find(self, mid, current=False):
        row = self.db.execute("SELECT * FROM message WHERE id=?", (mid,)).fetchone() if self.db else None
        expect(row and self.visible(row), "unknown or inaccessible message")
        if current:
            expect(self.db.execute("SELECT 1 FROM current WHERE id=?", (mid,)).fetchone(), "obsolete message")
        return row

    def authorize_change(self, row):
        expect(
            self.director or row["sender"] == self.sid or (row["sender"] in self.tree and self.admin(scope(row))),
            "not issuer or superior",
        )

    def status(self, row, seat):
        if not live(seat):
            return "ended"
        run = active(seat)
        if not run:
            return "pending"
        records = self.db.execute(
            "SELECT execution,ack FROM receipt WHERE id=? AND seat=?", (row["id"], seat["id"])
        ).fetchall()
        if any(r["ack"] and (r["execution"] == run["id"] or not persistent(row)) for r in records):
            return "acknowledged"
        return "read" if any(r["execution"] == run["id"] for r in records) else "pending"

    def audience(self, row):
        if persistent(row):
            return [s for s in self.seats.values() if self.recipient(row, s)]
        return [self.seats[r[0]] for r in self.db.execute("SELECT seat FROM audience WHERE id=?", (row["id"],))]

    def append(self, pair, key, op, body, prior, notify, recipients):
        if prior:
            self.db.execute("UPDATE audience SET pending=0 WHERE id=?", (prior,))
            self.db.execute("DELETE FROM current WHERE id=?", (prior,))
        mid = self.db.execute(
            """INSERT INTO message(scope,target,slot,op,prior,sender,execution,created,body,notify)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (*pair, key, op, prior, self.sid, self.run, now(), body, notify),
        ).lastrowid
        if op not in ("keyed", "control"):
            self.db.executemany("INSERT INTO audience(id,seat) VALUES(?,?)", [(mid, s) for s in recipients])
        if recipients or op in ("keyed", "control"):
            self.db.execute("INSERT INTO current VALUES(?,?)", (mid, op in ("control", "keyed")))
        if channel := aos_env.shadow():
            channel.message(self.changes, mid, op, pair, body, prior)
        self.refresh.update(recipients)
        return mid

    def publish(self, pair, key, body, prior=None, notify=False, control=False, reply=None):
        kind, target = pair
        if kind == "seat":
            expect(target in self.seats and live(self.seats[target]), "unknown or completed recipient")
        if kind == "lane":
            expect(re.fullmatch(r"[a-z0-9-]+", target) and target != "all", "invalid lane")
        if not self.admin(pair):
            import aos_decisions

            expect(
                kind == "seat"
                and not key
                and not control
                and (
                    self.sid in descendants(self.seats, target)
                    or target in self.landing_targets
                    or aos_decisions.delivery(self.data, self.sid, target, body)
                    or (reply and self.find(reply)["sender"] == target and self.recipient(self.find(reply), self.actor))
                ),
                "outside sender scope",
            )
        if key:
            expect(re.fullmatch(r"[a-z][a-z0-9._-]{0,63}", key), "invalid key")
            expect(control or (key != "pause" and key != "hold" and not key.startswith("hold.")), "protected slot")
            old = self.db.execute(
                "SELECT * FROM live WHERE scope=? AND target=? AND slot=? AND op IN ('keyed','control')", (*pair, key)
            ).fetchone()
            if old:
                expect(not control and old["id"] == prior, f"current message {old['id']}")
                self.authorize_change(old)
            else:
                expect(prior is None, "no current slot")
        else:
            expect(prior is None, "replacement requires key")
        expect(body.strip() and len(body.encode()) <= 16384 and "\x00" not in body, "empty, binary or oversized body")
        recipients = {s["id"] for s in self.seats.values() if live(s) and pair in membership(s)}
        expect(recipients or key, "no recipients")
        op = "control" if control else "keyed" if key else "event"
        mid = self.append(pair, key, op, body, prior, notify, recipients)
        return self.result(mid, "SENT", recipients)

    def result(self, mid, verb, recipients):
        from aos_receivers import routes

        routing = routes(self.seats)
        result = dict(event=verb, id=mid, verify=[], pending=[])
        for sid in sorted(recipients):
            seat = self.seats[sid]
            if sid != self.sid and live(seat):
                group = "verify" if routing[sid] == "unique" else "pending"
                result[group].append(dict(**self.route(seat), route=routing[sid]))
        return result

    @staticmethod
    def route(seat):
        return dict(seat=seat["id"], execution=(active(seat) or {}).get("id"))

    def remove(self, mid, verb, pair=None, key=None, confirmed=False):
        row = self.find(mid, True)
        self.authorize_change(row)
        if verb in ("resumed", "released"):
            expect(row["op"] == "control" and scope(row) == pair and row["slot"] == key, "wrong control")
            expect(pair[0] != "fleet" or verb != "resumed" or confirmed, "owner confirmation required")
        else:
            expect(row["op"] == ("keyed" if verb == "cleared" else "event"), "wrong operation or protected control")
        # A recipient may have seen an earlier version but missed its replacement.
        seen = {
            r[0]
            for r in self.db.execute(
                """
            WITH RECURSIVE chain(id) AS (
              SELECT ? UNION SELECT prior FROM message JOIN chain USING(id) WHERE prior IS NOT NULL
            ) SELECT DISTINCT seat FROM receipt JOIN chain USING(id)""",
                (mid,),
            )
        }
        # A stopped monitor may have observed a control through a guard without reading mail.
        if row["op"] == "control":
            seen.update(s["id"] for s in self.audience(row) if live(s))
        self.refresh.update(s["id"] for s in self.audience(row))
        new = self.append(scope(row), row["slot"], verb, "", mid, False, seen)
        return self.result(new, verb.upper(), seen)

    def messages(self, seat, include_all=False):
        if not self.db:
            return
        # Do not walk historical broadcasts on a quiet poll.
        for row in self.db.execute(
            """
            SELECT * FROM live WHERE id IN (
                SELECT id FROM current WHERE persistent=1
                UNION ALL SELECT id FROM audience WHERE seat=? AND pending=1
            ) ORDER BY (op='control') DESC,id""",
            (seat["id"],),
        ):
            if self.recipient(row, seat) and (
                (include_all and persistent(row)) or self.status(row, seat) in ("pending", "read")
            ):
                yield row

    def inbox(self, other=None, include_all=False, after=None):
        sid = other or self.sid
        expect(sid in self.seats and (not other or self.admin(("seat", sid))), "not a supervised seat")
        result = []
        last = None
        for row in self.messages(self.seats[sid], include_all):
            cursor = (1 + int(row["op"] != "control"), row["id"])
            if after and cursor <= after:
                continue
            if len(result) == LIMIT:
                return dict(items=result, more=last)
            last = cursor
            result.append(dict(row))
            if not other:
                receipt = self.db.execute(
                    "INSERT OR IGNORE INTO receipt VALUES(?,?,?,?,NULL)", (row["id"], self.sid, self.run, now())
                )
                if receipt.rowcount and (channel := aos_env.shadow()):
                    channel.message(self.changes, row["id"], "read", scope(row))
        return dict(items=result)

    def ack(self, ids):
        rows = [self.find(mid, True) for mid in dict.fromkeys(ids)]
        replies = {}
        for row in rows:
            mid = row["id"]
            expect(self.recipient(row, self.actor), "not addressed to seat")
            rec = self.db.execute(
                "SELECT ack FROM receipt WHERE id=? AND seat=? AND execution=?", (mid, self.sid, self.run)
            ).fetchone()
            expect(rec, "read before acknowledgement")
            if not rec[0]:
                self.db.execute(
                    "UPDATE receipt SET ack=? WHERE id=? AND seat=? AND execution=?", (now(), mid, self.sid, self.run)
                )
                if channel := aos_env.shadow():
                    channel.message(self.changes, mid, "ack", scope(row))
                if not persistent(row):
                    self.db.execute("UPDATE audience SET pending=0 WHERE id=? AND seat=?", (mid, self.sid))
                if row["notify"]:
                    replies.setdefault(row["sender"], []).append(mid)
                self.refresh.add(self.sid)
        result = self.result(",".join(str(r["id"]) for r in rows), "ACK", replies)
        for target in result["verify"] + result["pending"]:
            target["receipts"] = replies[target["seat"]]
        return result

    def summary(self, mid):
        row = self.find(mid)
        change = self.db.execute("SELECT id,op FROM message WHERE prior=?", (mid,)).fetchone()
        status = "current" if not change else (change["op"] if change["op"] in REMOVED else "superseded")
        result = dict(id=mid, status=status, age=aos_seatrec.age_s(row["created"]), counts={}, recipients=[])
        if change:
            result["next"] = change["id"]
        for seat in self.audience(row):
            label = self.status(row, seat)
            result["counts"][label] = result["counts"].get(label, 0) + 1
            if self.director or seat["id"] in self.tree or row["sender"] == self.sid:
                result["recipients"].append(dict(**self.route(seat), status=label))
        return result

    def children(self, pending):
        expect(self.director or self.managed, "not a supervisor")
        result = []
        for seat in self.seats.values():
            if seat.get("parent") != self.sid or not live(seat):
                continue
            outstanding = list(self.messages(seat))
            if outstanding or not pending:
                age = max((aos_seatrec.age_s(r["created"]) for r in outstanding), default=0)
                result.append(dict(**self.route(seat), pending=len(outstanding), age=age))
        return dict(children=result)

    def listing(self, pair, after):
        if pair:
            expect(self.admin(pair) or pair in membership(self.actor), "outside scope")
        items = []
        if self.db:
            for row in self.db.execute(
                """
                SELECT * FROM live WHERE id IN (
                    SELECT id FROM current WHERE persistent=1 AND id>?
                    UNION ALL SELECT id FROM audience WHERE pending=1 AND id>?
                ) ORDER BY id""",
                (after, after),
            ):
                if (pair is None or pair == scope(row)) and self.visible(row):
                    if len(items) == LIMIT:
                        return dict(items=items, more=items[-1]["id"])
                    items.append(dict(row))
        return dict(items=items)

    def hints(self):
        for sid in self.refresh:
            run = active(self.seats[sid])
            if not run or run.get("harness") != "claude":
                continue
            path = aos_seatrec.seats_dir() / f"{run['id']}.pending"
            if next(self.messages(self.seats[sid]), None):
                path.touch()
            else:
                path.unlink(missing_ok=True)


def operate(fn, *, create=False, binding=None):
    """A loader may supply its just-bound identity before the shell has its exports."""
    with locked() as data:
        if binding:
            actor, execution = binding
            actor = data["seats"][actor["id"]]
            expect((active(actor) or {}).get("id") == execution["id"], "stale execution")
        else:
            actor, execution = resolve(data, write=True)
        changes = {}
        with database(data, create=create, changes=changes) as db:
            box = Inbox(data, db, actor, execution, changes)
            result = fn(box)
        if box.refresh:
            try:
                with database(data) as db:
                    box.db = db
                    box.hints()
            except Exception:
                pass  # Disposable cache. Never turn committed mail into an apparent failure.
        return result
