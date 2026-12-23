"""Compact views only summarize known, settled work."""

import json
import time

from tests.test_coordination import CoordinationCase


class CompactReports(CoordinationCase):
    def setUp(self):
        super().setUp()
        self.run_as("a", "seat", "start", "director")
        self.run_as("b", "seat", "start", "owner")
        self.owner = self.token("b").seat
        self.name = self.alias("b")
        self.db.execute("INSERT INTO label_links VALUES('issue:7','main','x')")

    def test_assignments_and_seats(self):
        self.run_as("b", "seat", "retire")
        for key, status, owner, updated in (
            ("old", "done", self.owner, 1), ("recent", "done", self.owner, time.time()),
            ("unowned", "done", None, 1), ("new", "pending", None, 1),
            ("future", "other", None, 1),
        ):
            self.db.execute("""INSERT INTO assignments(id,board,lane,status,claimant,updated)
                VALUES(?,'main','x',?,?,?)""", (key, status, owner, updated))
            self.db.execute("INSERT INTO assignment_scopes VALUES(?,'issue:7')", (key,))
        for address in ("board:main", "lane:main/x"):
            args = ("report", address)
            text = self.run_as("a", *args)
            for key in ("recent", "unowned", "new", "future"):
                self.assertIn(key + " issue:7", text)
            self.assertNotIn("old issue:7", text)
            self.assertNotIn(self.name + " · owner", text)
            self.assertIn("History gaps", text)
            self.assertEqual(text.count(f"aos report {address} --verbose"), 2)
            for full in (self.run_as("a", *args, "--verbose"), self.run_as("a", *args, structured=True)):
                self.assertIn("old issue:7", full)
                self.assertIn(self.name + " · owner", full)
        self.assertIn("1 retired seat · aos seat list --verbose", self.run_as("a", "seat", "list"))
        self.assertIn(self.name, [r["alias"] for r in self.run_as("a", "seat", "list", structured=True)])
        self.assertIn(self.name, self.run_as("a", "report", self.name))

    def test_auto_retired_with_work(self):
        self.db.execute("UPDATE seats SET retired=1,auto_memberships='[]' WHERE id=?", (self.owner,))
        self.db.execute("INSERT INTO memberships VALUES(?,'main','x')", (self.owner,))
        self.db.execute("INSERT INTO assignments(id,board,status,claimant) VALUES('a','main','done',?)",
                        (self.owner,))
        self.db.execute("INSERT INTO assignment_scopes VALUES('a','issue:7')")
        def visible(expected):
            for args in (("seat", "list"), ("report", "board:main")):
                self.assertEqual(self.name + " · owner" in self.run_as("a", *args), expected)
        visible(False)
        self.db.execute("UPDATE assignments SET status='claimed'")
        visible(True)
        self.db.execute("UPDATE assignments SET status='done'")
        self.db.execute("""INSERT INTO threads(seat,provider,thread,availability,wake_error)
                           VALUES(?,'t3','sample','dormant','failed')""", (self.owner,))
        visible(True)
        self.db.execute("UPDATE threads SET wake_error=NULL")
        visible(False)
        self.db.execute("""INSERT INTO attempts(operation,number,status,boot,execution)
                           SELECT 'write',1,'uncertain','test',execution FROM seats WHERE id=?""", (self.owner,))
        visible(True)
        self.db.execute("UPDATE attempts SET status='confirmed',quarantine=1")
        visible(True)
        self.db.execute("UPDATE attempts SET quarantine=0")
        visible(False)

    def test_sources(self):
        now = time.time()
        for i, coverage, complete, age, error in (
            (1, "complete", 1, 0, None), (2, "partial", 1, 0, None),
            (3, "complete", 1, 9000, None), (4, "complete", 1, 0, "failed"),
            (5, "complete", 0, 500, None), (6, "complete", 1, 500, None),
            (7, "unknown", 1, 0, None),
        ):
            topic = f"pr:{i}"
            self.db.execute("INSERT INTO label_links VALUES(?,'main','x')", (topic,))
            if i in (5, 6):
                self.db.execute("INSERT INTO topics(id,ended_at) VALUES(?,1)", (topic,))
            self.db.execute("INSERT INTO sources VALUES(?,1,?,?)", (topic, complete, now))
            self.db.execute("""INSERT INTO feeds(id,spec,topic,observed,coverage,error)
                               VALUES(?,'{}',?,?,?,?)""", (topic, topic, now-age, coverage, error))
        text = self.run_as("a", "report", "board:main")
        self.assertIn("2 healthy sources", text)
        for i in range(1, 8):
            self.assertEqual(f"pr:{i} ·" in text, i not in (1, 6))
        self.assertIn("last complete none", text)

    def test_old_deaf_alert_alone_does_not_keep_retired_seat_visible(self):
        self.run_as("b", "seat", "retire")
        self.db.execute("UPDATE seats SET deaf_since=1 WHERE id=?", (self.owner,))
        self.assertNotIn(self.name, self.run_as("a", "seat", "list"))
        self.assertIn(self.name, self.run_as("a", "seat", "list", "--verbose"))

    def write(self, key, status, quarantine=0, target=None, param="same"):
        intent = json.dumps(dict(operation=key, params=param))
        self.db.execute("""INSERT INTO actions(id,board,subject,action,provider,resource,created,mismatched_target)
            VALUES(?,'main','issue:7','close','fake','7',(SELECT count(*) FROM actions),?)""", (key, target))
        self.db.execute("""INSERT INTO attempts(operation,number,status,boot,quarantine,intent)
            VALUES(?,1,?,'test',?,?)""", (key, status, quarantine, intent))

    def test_ended_topic_settles_only_clean_rejections_until_reopened(self):
        self.write("declined", "rejected")
        self.write("held", "rejected", quarantine=1)
        self.write("wrong", "rejected", target="other")
        self.write("started", "started")
        self.write("uncertain", "uncertain")
        for topic in ("issue:7", "pr:8"):
            self.db.execute("UPDATE actions SET subject=?", (topic,))
            self.db.execute("INSERT INTO topics(id,ended_at) VALUES(?,1)", (topic,))
            text = self.run_as("a", "report", "board:main")
            self.assertIn("1 settled write ·", text)
            self.assertNotIn("close · declined", text)
            for key in ("held", "wrong", "started", "uncertain"):
                self.assertIn("close · " + key, text)
            self.db.execute("UPDATE topics SET ended_at=NULL WHERE id=?", (topic,))
            self.assertIn("close · declined", self.run_as("a", "report", "board:main"))

    def test_retry_ignores_only_github_date_in_params(self):
        self.write("retry", "rejected", param={"github_date": "earlier", "context": "build"})
        self.write("other", "rejected", param={"github_date": "earlier", "context": "lint"})
        self.write("success", "confirmed", param={"github_date": "later", "context": "build"})
        text = self.run_as("a", "report", "board:main")
        self.assertNotIn("close · retry", text)
        self.assertIn("close · other", text)
        self.assertIn("2 settled writes", text)

    def test_workflow_retains_exceptions_beyond_history_limit(self):
        self.write("retry", "rejected")
        self.write("different", "rejected", param="other")
        self.write("held", "confirmed", 1)
        self.write("wrong", "confirmed", target="other")
        for key in ("started", "uncertain", "unknown", "absent"):
            self.write(key, key)
        for i in range(101):
            self.write(str(i), "confirmed")
        self.write("later", "rejected")
        for address in ("board:main", "lane:x"):
            text = self.run_as("a", "report", address)
            for key in ("different", "held", "wrong", "started", "uncertain", "unknown", "absent", "later"):
                self.assertIn("close · " + key + " ·", text)
            self.assertNotIn("close · retry", text)
            self.assertIn("102 settled writes", text)
            self.assertIn("quarantined", text)
