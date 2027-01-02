"""Narrow typed reads available to command handlers."""

lazy from . import mail, views, reports, polling, claims, machines
from .store import Failure


class Snapshot:
    def __init__(self, db, preview=False, override=False, *, structured=False, machine=None, grace=120,
                 accountable="owner", park_owner="owner"):
        self.structured = structured
        self.park_owner = park_owner
        self.accountable = accountable
        self.machine = machine
        self.grace = grace
        self.override = override
        self.preview = preview
        self.__db = db

    def preflight(self, scope, seat):
        from aos.sdk import Call
        from .board import controls

        return controls(
            self.__db,
            Call("", "", "", seat, override=self.override, dry_run=self.preview),
            scope,
        )

    def coordination(self, address, grace, leads=("director", "coordinator"), omitted=None):
        return reports.coordination(self.__db, address, grace, self.machine, leads, park_owner=self.park_owner,
                                    omitted=omitted, owner=self.accountable)

    def unreachable(self, board):
        return machines.summary(self.__db, self.machine, board) if claims.serving(self.machine) else []

    def handoff(self, request, now):
        return reports.handoff(self.__db, request, now, self.machine, self.park_owner)

    def facts(self, address):
        return reports.facts(self.__db, address)

    def failed_checks(self, address):
        from . import verdicts

        row = self.__db.execute("SELECT head FROM topics WHERE id=?", (address,)).fetchone()
        head = row[0] if row else None
        details = {}
        _, checks = verdicts.current(self.__db, address, head, details=details)
        return head, [dict(details[name], name=name, state=state)
                      for name, state in checks.items() if state in verdicts.FAILED]

    def rate_limit(self):
        return polling.limited(polling.root_of(self.__db))

    def health(self, address, providers):
        return reports.health(self.__db, address, providers)

    def workflow(self, address, review=(), repos=(), accounts=(), annotate=None, compact=False):
        return reports.workflow(self.__db, address, review, repos, accounts, annotate,
                                compact=compact, structured=self.structured)

    def high(self):
        return self.__db.execute("SELECT seq FROM project").fetchone()[0]

    def expect(self, seat, generation):
        if not self.__db.execute(
            "SELECT 1 FROM seats WHERE id=? AND generation=?", (seat, generation)
        ).fetchone():
            raise Failure("FENCED")

    def alias(self, seat):
        row = self.__db.execute(
            "SELECT alias FROM seats WHERE id=?", (seat,)
        ).fetchone()
        return row[0] if row and row[0] else "unbound"

    def recipients(self, aliases):
        """{alias: (seat, whether it is retired)} for the aliases that exist."""
        rows = dict()
        for alias in aliases:
            if row := self.__db.execute("SELECT id,retired IS NOT NULL FROM seats WHERE alias=?", (alias,)).fetchone():
                rows[alias] = tuple(row)
        return rows

    def role_for_alias(self, alias):
        row = self.__db.execute("SELECT role FROM seats WHERE alias=?", (alias,)).fetchone()
        return row[0] if row else None

    def role(self, seat):
        row = self.__db.execute(
            "SELECT role FROM seats WHERE id=?", (seat,)
        ).fetchone()
        return row[0] if row else None

    def mirror(self, subject, rev, target):
        import json

        row = self.__db.execute(
            """SELECT remote_id,intent FROM mirrors m JOIN outbox o ON m.operation=o.id
                   WHERE subject=? AND rev=? AND status='confirmed'""",
            (subject, rev),
        ).fetchone()
        if not row or json.loads(row["intent"])["target"] != target:
            raise Failure(
                "CONFLICT", message="Inspect the earlier mirror before editing"
            )
        return row["remote_id"]

    def assignment_scope(self, key, board, role):
        row = self.__db.execute(
            "SELECT board,lane FROM assignments WHERE id=?", (key,)
        ).fetchone()
        if not row:
            raise Failure(
                "USAGE",
                message=f"Unknown assignment {key}. List assignments with aos report board:{board} --verbose "
                f"or start without one with aos seat start {role}.",
            )
        return tuple(row)

    def control(self, scope):
        rows = self.__db.execute(
            "SELECT number,rev FROM active_directives WHERE scope=? AND kind IN ('pause','drain')",
            (scope,),
        ).fetchall()
        if len(rows) != 1:
            raise Failure(
                "USAGE",
                message="Expected one active control. Specify a pinned directive ID",
            )
        return mail.label(*rows[0], "directive")

    def directive(self, key, seat):
        row = mail.find(self.__db, key, seat)
        if row["kind"] != "directive":
            raise Failure("USAGE")
        if mail.reference(key)[1] != row["rev"]:
            raise Failure(
                "SUPERSEDED", current=mail.label(row["number"], row["rev"], "directive")
            )
        return self.__db.execute(
            "SELECT * FROM directives WHERE subject=? AND rev=?",
            (row["id"], row["rev"]),
        ).fetchone()

    def message(self, value, seat):
        return mail.find(self.__db, value, seat)

    def query(self, kind, seat, *args):
        if kind == "roster":
            return views.roster(self.__db, self.grace, self.machine, self.park_owner, compact=not self.structured and bool(args and args[0]))
        if kind == "compact":
            return views.compact(self.__db, seat, accountable=self.accountable)
        return views.read(self.__db, seat, *args)

    def counter(self, seat):
        return self.__db.execute(
            "SELECT counter FROM seats WHERE id=?", (seat,)
        ).fetchone()[0]
