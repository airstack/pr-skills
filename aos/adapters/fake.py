"""A synchronous durable ledger deliberately allows duplicate POSTs."""

import sqlite3
lazy import hashlib
import json
import time
from contextlib import closing

from .comments import render
from aos.sdk import Outcome
from aos.core.store import Failure


class Fake:
    render = staticmethod(render)
    capabilities = frozenset(
        ("pr.comment", "issue.comment", "chat.post", "merge", "issue.close")
    )
    coverage = "complete unless partial"
    minimum = 0.02

    def __init__(self, root, provider="fake-github", slot="forge", *, settings=None):
        self.root, self.id, self.slot = root, provider, slot
        self.path = root / "fake.sqlite"
        self.control = root / (provider + ".mode")

    def mode(self):
        return self.control.read_text().strip() if self.control.exists() else "online"

    actions = frozenset(
        (
            "pr merge",
            "pr create",
            "pr ready",
            "pr review",
            "pr approve",
            "pr request-changes",
            "pr tests publish",
            "issue triage",
        )
    )

    def candidate(self, action, *, deadline=None):
        if self.mode() == "down":
            raise Failure(
                "UNAVAILABLE", message="Fake forge unavailable. Nothing queued."
            )
        return dict(resource=action.topic, head="a" * 40, target="main")

    def read(self, action):
        if self.mode() == "down":
            raise Failure("UNAVAILABLE")
        if action.kind == "pr diff":
            from .diff import render

            pr = dict(base=dict(ref="main", sha="b" * 40), head=dict(sha="a" * 40),
                      changed_files=1, additions=1, deletions=0)
            return render(action, pr, [([dict(filename="fixture", patch="@@ fake diff")], "")])
        return {
            "issue list": dict(repo=action.repo, board=action.board, total=1, listed=1,
                               complete=True, issues=[dict(number=1, title="Fixture", labels=[])]),
        }.get(action.kind, dict(state="open", head="a" * 40))

    def execute(self, attempt, timeout):
        data = json.loads(attempt.intent)
        if self.mode() == "absent":
            return Outcome("uncertain", "no response")
        if self.mode() == "sha-refused":
            return Outcome("rejected", "SHA mismatch")
        if data["kind"] == "pr ready" and self.is_ready(data):
            return Outcome("confirmed", "already ready · head " + data["head"])
        if data["params"].get("mode") == "verified":
            return self.publication(data, timeout)
        outcome = self.push(attempt, b"", timeout)
        if outcome.status != "confirmed":
            return outcome
        if data["kind"] == "pr create":
            return Outcome("confirmed", "pr:12", head=data["head"])
        if data["kind"] == "pr merge":
            return Outcome(
                "confirmed",
                "commit "
                + "b" * 40
                + " observed target "
                + ("other" if self.mode() == "retarget" else "main"),
                observed_target="other" if self.mode() == "retarget" else "main",
            )
        return Outcome(
            "confirmed",
            data["params"].get("state", data["kind"]),
            url="https://example.invalid/reviews/" + attempt.operation
            if data["evidence"] == "review"
            else "",
        )

    def is_ready(self, data):
        if not self.path.exists():
            return False
        with closing(sqlite3.connect(self.path)) as db:
            for (raw,) in db.execute("SELECT intent FROM posts ORDER BY rowid DESC"):
                prior = json.loads(raw)
                if prior.get("kind") == "pr ready" and prior["topic"] == data["topic"]:
                    return True
                # Fake.execute assigns every created fixture PR the address pr:12.
                if prior.get("kind") == "pr create" and data["topic"] == "pr:12":
                    return not prior["params"].get("draft")
        return False

    def inspect_action(self, attempt):
        if self.mode() in ("down", "partial"):
            return Outcome("uncertain")
        data = json.loads(attempt.intent)
        if data["kind"] == "pr ready":
            if self.is_ready(data):
                return Outcome("confirmed", "ready · head " + data["head"])
            return Outcome("absent", "still draft", True)
        if data["params"].get("mode") == "verified":
            return self.publication(data, 0.1, inspect=True)
        if self.path.exists():
            with closing(sqlite3.connect(self.path)) as db:
                if db.execute(
                    "SELECT 1 FROM posts WHERE operation=? AND intent=?",
                    (attempt.operation, attempt.intent),
                ).fetchone():
                    return Outcome(
                        "confirmed",
                        "pr:12" if data["kind"] == "pr create" else "verified",
                        head=data["head"] if data["kind"] == "pr create" else "",
                    )
        return Outcome("absent", "settled ledger", True)

    def publication(self, data, timeout, inspect=False):
        from .publication import publish
        mode = self.mode()
        if not inspect and mode in ("reject", "down", "stall"):
            return Outcome("rejected" if mode == "reject" else "uncertain", mode)
        if inspect and not self.path.exists():
            return Outcome("absent", "no publication", True)
        with closing(sqlite3.connect(self.path, timeout=timeout)) as db:
            if not inspect:
                db.execute("CREATE TABLE IF NOT EXISTS publications(topic, kind, data)")
            elif not db.execute("SELECT 1 FROM sqlite_master WHERE name='publications'").fetchone():
                return Outcome("absent", "no publication", True)
            return publish(EvidenceLedger(db, data, mode), data, inspect)

    def push(self, attempt, payload, timeout):
        mode = self.mode()
        if mode == "down":
            return Outcome("absent", "offline")
        if mode == "reject":
            return Outcome("rejected", "rejected")
        if mode == "stall":
            time.sleep(timeout + 1)
            return Outcome("uncertain", "timeout")
        with closing(sqlite3.connect(self.path, timeout=timeout)) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS posts(operation,number,intent,payload)"
            )
            remote = db.execute(
                "INSERT INTO posts VALUES(?,?,?,?)",
                (attempt.operation, attempt.number, attempt.intent, payload),
            ).lastrowid
            db.commit()
        if mode == "lost":
            return Outcome("uncertain", "lost reply")
        return Outcome("confirmed", str(remote))

    def inspect(self, attempt):
        if self.mode() in ("down", "stall", "partial"):
            return Outcome("uncertain", "incomplete")
        if self.path.exists():
            with closing(sqlite3.connect(self.path, timeout=0.02)) as db:
                # A killed first sender may leave a valid empty SQLite file.
                # Only this synchronous fake treats that as a complete empty listing.
                if not db.execute(
                    "SELECT 1 FROM sqlite_schema WHERE name='posts'"
                ).fetchone():
                    return Outcome("absent", "no committed requests", True)
                rows = db.execute(
                    "SELECT rowid,intent,payload FROM posts WHERE operation=? LIMIT 2",
                    (attempt.operation,),
                ).fetchall()
            if rows:
                data = json.loads(attempt.intent)
                if (
                    len(rows) == 1
                    and rows[0][1] == attempt.intent
                    and data["provider"] == self.id
                    and hashlib.sha256(rows[0][2]).hexdigest() == data["fingerprint"]
                ):
                    return Outcome("confirmed", str(rows[0][0]))
                return Outcome("uncertain", "ambiguous marker")
        return Outcome("absent", "complete settled listing", True)

    def pull(self, source, cursor):
        if self.mode() == "stall":
            time.sleep(10)
        return dict(
            provider=self.id,
            items=[],
            source=source,
            cursor=cursor,
            complete=self.mode() != "partial",
        )


class EvidenceLedger:
    def __init__(self, db, data, mode):
        self.db, self.topic, self.mode = db, data["topic"], mode
        self.user = dict(login=data["account"])
        self.key = data["repo"] + "/" + data["head"]

    def identity(self):
        pass

    def head(self):
        if self.mode in ("closed", "merged"):
            raise ValueError("PR " + self.mode)
        return "a" * 40

    def comments(self):
        for key, data in self.db.execute(
            "SELECT rowid,data FROM publications WHERE topic=? AND kind='comment' ORDER BY rowid",
            (self.topic,),
        ):
            yield dict(json.loads(data), id=key, html_url=f"https://example.invalid/comments/{key}")

    def statuses(self):
        return [json.loads(r[0]) for r in self.db.execute(
            "SELECT data FROM publications WHERE topic=? AND kind='status' ORDER BY rowid DESC",
            (self.key,),
        )]

    def save(self, item, body):
        data = json.dumps(dict(user=self.user, body=body))
        if item:
            key = item["id"]
            self.db.execute("UPDATE publications SET data=? WHERE rowid=?", (data, key))
        else:
            key = self.db.execute("INSERT INTO publications VALUES(?,'comment',?)",
                                  (self.topic, data)).lastrowid
        self.db.commit()
        if self.mode == "lost":
            raise OSError
        return dict(html_url=f"https://example.invalid/comments/{key}")

    def post(self, status):
        self.db.execute("INSERT INTO publications VALUES(?,'status',?)",
                        (self.key, json.dumps(dict(status, creator=self.user))))
        self.db.commit()
        if self.mode in ("lost", "lost-status"):
            raise OSError
