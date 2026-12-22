"""A fresh session in a harness thread takes the thread from the session it replaced."""

from dataclasses import replace
import os
import re
import time
from unittest.mock import patch

from aos.core import claims, waits
from aos.core.store import Failure
from aos.host import reach
from tests import thread_state
from tests.test_coordination import CoordinationCase

GONE = "old/ns/1/1"


class FreshSession(CoordinationCase):
    """a is the director, b the first session of the thread and c its fresh session."""

    def setUp(self):
        super().setUp()
        thread_state.stub(self.cwd)
        self.enterContext(patch.dict(
            os.environ, TEST_CALLS=str(self.cwd / "calls"), TEST_MODE="settled",
            PATH=str(self.cwd) + os.pathsep + os.environ["PATH"], T3CODE_THREAD_ID="sender",
        ))
        for p in "bc":
            self.people[p] = replace(self.people[p], thread="target", thread_provider="t3", child=True)
        self.run_as("a", "seat", "start", "director")

    def assign(self, topic="issue:7", role="owner", by="a"):
        return self.run_as(by, "board", "assign", topic, "--role", role).split()[2]

    def start(self, *args):
        self.run_as("b", "seat", "start", "owner", "--return-to", self.alias("a"), *args)
        self.old = self.token("b")
        self.old_alias = self.alias("b")

    def end(self, seat=None):
        """The harness process of the first session exits."""
        self.db.execute("UPDATE executions SET instance=json_set(instance,'$[1]',?) WHERE id=?",
                        (GONE, (seat or self.old).execution))

    def fresh(self, *args):
        self.run_as("c", "seat", "start", "owner", *(args or ("--assignment", self.assign("issue:8"))))

    def linked(self):
        return [seat for (seat,) in self.db.execute("SELECT seat FROM threads")]

    def seat(self, seat=None):
        return self.row("SELECT * FROM seats WHERE id=?", seat or self.old.seat)

    def notices(self):
        return [t for (t,) in self.db.execute("SELECT title FROM mail WHERE title LIKE '%replaced by new session%'")]

    def test_link_moves_and_idle_seat_retires(self):
        self.start()
        self.run_as("b", "inbox", "follow", "pr:1", "--until", "merged")
        self.db.execute("UPDATE threads SET availability='working',status='running',project='p',active_run='r'")
        self.end()
        self.fresh()
        new = self.token("c").seat
        self.assertNotEqual(new, self.old.seat)
        self.assertEqual(self.linked(), [new])
        self.assertEqual(tuple(self.row("SELECT availability,status,project,active_run,wake_error FROM threads")),
                         (None, "unknown", "", None, None))
        self.assertIsNotNone(self.seat()["auto_memberships"])
        self.assertEqual(self.notices(), [])
        # AOS can now see that the new session works, so its parent hears nothing.
        os.environ["TEST_MODE"] = "running"
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (new,))
        reach.refresh(self.host.store, self.layers.providers["fake"], 120)
        waits.duties(self.host.store, 120)
        self.assertEqual(self.row("SELECT availability FROM threads")[0], "working")
        self.assertNotIn("no waiter", self.run_as("a", "inbox"))

    def test_open_claim_stays_with_one_notice(self):
        key = self.assign()
        self.start("--assignment", key)
        self.end()
        self.fresh()
        new = self.alias("c")
        self.assertEqual(self.linked(), [self.token("c").seat])
        self.assertIsNone(self.seat()["retired"])
        for _ in range(2):
            self.run_as("c", "inbox")
            self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (self.old.seat,))
            waits.duties(self.host.store, 120)
        page = self.run_as("a", "inbox")
        self.assertEqual(page.count(self.old_alias + " ·"), 1)
        self.assertIn(
            f"{self.old_alias} · replaced by new session {new} in the same thread · holds {key} (issue:7) · to move a "
            f"claim, run aos board release {key}, then in the new session aos seat start owner --assignment {key}", page)
        self.run_as("a", "board", "release", key)
        self.run_as("c", "seat", "start", "owner", "--assignment", key)
        self.db.executescript("UPDATE maintenance SET probe_due=0; UPDATE seats SET probed=0;")
        waits.duties(self.host.store, 120)
        self.assertIsNotNone(self.seat()["retired"])

    def test_each_kind_of_open_work_keeps_the_seat(self):
        self.start()
        self.posting("a", "ask", self.old_alias, "Which one?")
        self.posting("b", "ask", self.alias("a"), "May I?")
        self.run_as("d", "seat", "start", "reviewer", "--return-to", self.old_alias)
        self.db.execute("INSERT INTO attempts(operation,number,status,execution,boot) VALUES('x',1,'uncertain',?,?)",
                        (self.old.execution, claims.BOOT))
        self.end()
        self.fresh()
        self.assertIsNone(self.seat()["retired"])
        notice, = self.notices()
        for text in (r"open mail m\d+", r"waits for an answer to m\d+", "parent of @reviewer-", "uncertain GitHub write",
                     "aos seat retire " + self.old_alias):
            self.assertRegex(notice, text)
        self.assertNotIn("board release", notice)

    def test_shown_notice_does_not_keep_the_seat(self):
        self.start()
        self.posting("a", "send", self.old_alias, "Well done")
        self.run_as("b", "inbox")
        self.end()
        self.fresh()
        self.assertIsNotNone(self.seat()["retired"])
        self.assertEqual(self.notices(), [])

    def test_seat_without_supervisor_tells_the_new_session(self):
        self.run_as("a", "seat", "retire")
        self.run_as("b", "seat", "start", "owner", "--assignment", self.assign(by="b"))
        self.old = self.token("b")
        self.end()
        self.run_as("c", "seat", "start", "owner")
        self.assertIn("replaced by new session", self.run_as("c", "inbox"))

    def test_live_sessions_never_swap_the_link(self):
        self.start("--assignment", self.assign())
        self.fresh()
        for _ in range(2):
            for p in "cb":
                self.run_as(p, "inbox")
                self.assertEqual(self.linked(), [self.old.seat])
        self.assertEqual(self.notices(), [])
        # The first process can exit after the fresh session has started.
        self.end()
        self.run_as("c", "inbox")
        self.assertEqual(self.linked(), [self.token("c").seat])
        self.assertEqual(len(self.notices()), 1)

    def test_inconclusive_process_evidence_keeps_the_link(self):
        for process in (claims.BOOT + "/unknown/1/1", "opaque"):
            with self.subTest(process=process):
                self.people["b"] = replace(self.people["b"], process=process)
                if not self.linked():
                    self.start()
                self.db.execute("UPDATE executions SET instance=json_set(instance,'$[1]',?) WHERE id=?",
                                (process, self.old.execution))
                self.fresh("--return-to", self.alias("a"))
                self.assertEqual(self.linked(), [self.old.seat])

    def test_native_subagents_never_take_the_link(self):
        self.start()
        self.end()
        agent = replace(self.people["b"], process=claims.identity(), agent="helper")
        self.host.dispatch(("seat", "start", "reviewer", "--return-to", self.alias("a")), instance=agent)
        # This harness gives a subagent its own session ID and no agent ID.
        self.run_as("c", "seat", "start", "reviewer", "--return-to", self.old_alias)
        self.run_as("c", "inbox")
        self.assertEqual(self.linked(), [self.old.seat])
        # Without a role it is not a managed session.
        other = replace(self.people["c"], native="other")
        self.host.dispatch(("inbox", "follow", "pr:1", "--until", "merged"), instance=other)
        self.assertEqual(self.linked(), [self.old.seat])
        self.assertIsNone(self.seat()["retired"])

    def test_new_turn_and_resume_keep_seat_and_link(self):
        self.start()
        self.run_as("b", "inbox")
        self.assertEqual(self.token("b"), self.old)
        self.end()
        self.people["b"] = replace(self.people["b"], process=claims.identity(os.getppid()))
        self.run_as("b", "inbox")
        self.assertEqual(self.token("b").seat, self.old.seat)
        self.assertEqual(self.linked(), [self.old.seat])
        self.assertEqual(self.notices(), [])

    def test_replaced_session_that_returns_waits_for_the_link(self):
        self.start()
        self.end()
        self.fresh()
        new = self.token("c")
        self.people["b"] = replace(self.people["b"], process=claims.identity(os.getppid()))
        self.run_as("b", "inbox")
        self.assertEqual(self.token("b").seat, self.old.seat)
        self.assertEqual(self.linked(), [new.seat])
        self.end(new)
        self.run_as("b", "inbox")
        self.assertEqual(self.linked(), [self.old.seat])

    def test_takeover_moves_the_link_with_the_session(self):
        self.start("--assignment", self.assign())
        self.run_as("d", "seat", "start", "owner", "--return-to", self.alias("a"))
        target = self.alias("d")
        self.run_as("b", "seat", "takeover", target)
        self.assertEqual(self.linked(), [self.token("d").seat])
        # The caller left its first seat on purpose. Its session did not end.
        self.assertIsNone(self.seat()["retired"])
        self.assertEqual(self.notices(), [])
        self.run_as("b", "seat", "takeover", self.old_alias)
        self.assertEqual(self.linked(), [self.old.seat])

    def test_link_of_a_seat_retired_by_hand_is_free(self):
        self.start("--assignment", self.assign())
        self.fresh()
        self.run_as("a", "seat", "retire", self.old_alias)
        self.assertEqual(self.linked(), [])
        self.run_as("c", "inbox")
        self.assertEqual(self.linked(), [self.token("c").seat])
        self.assertEqual(self.notices(), [])
        self.run_as("c", "board", "complete", self.row(
            "SELECT id FROM assignments WHERE claimant=? AND status='claimed'", self.token("c").seat)[0])
        self.run_as("c", "seat", "retire")
        self.assertEqual(self.linked(), [])

    def test_wake_of_the_old_seat_does_not_hold_the_new_one(self):
        for error in ("pending", "uncertain"):
            with self.subTest(error=error):
                self.db.execute("DELETE FROM threads")
                for p in "bc":
                    self.people[p] = replace(self.people[p], native=p + error)
                self.start()
                until = time.monotonic() + 30
                self.db.execute("UPDATE threads SET wake_error=?,wake_boot=?,wake_until=?", (error, claims.BOOT, until))
                row = self.row("SELECT *,id AS seat FROM presence WHERE id=?", self.old.seat)
                lease = self.host.store.write(lambda tx: claims.acquire(tx, "wake", self.old.seat, "w", 30))
                self.end()
                self.fresh()
                self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])
                self.assertIsNotNone(self.seat()["retired"])
                # The late waker neither sends nor marks the new seat.
                self.assertFalse(self.host.store.write(lambda tx: reach.before_send(tx, lease, row, 120)))
                self.host.store.write(lambda tx: reach.finish(tx, lease, "uncertain"))
                self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])
                self.assertNotIn("wake uncertain", self.run_as("a", "inbox"))


class AssignFrom(CoordinationCase):
    def fail(self, *words):
        with self.assertRaises(Failure) as error:
            self.run_as("a", *words)
        return error.exception

    def setUp(self):
        super().setUp()
        self.run_as("a", "seat", "start", "director")
        self.run_as("b", "seat", "start", "owner")

    def hold(self, *args, role="owner"):
        key = self.run_as("a", "board", "assign", "pr:12", "--role", role, *args).split()[2]
        self.db.execute("UPDATE assignments SET status='claimed',claimant=? WHERE id=?", (self.token("b").seat, key))
        return key

    def assign_from(self):
        return self.fail("board", "assign", "pr:12", "--role", "owner", "--from", self.alias("b"))

    def test_no_assignment(self):
        error = self.assign_from()
        self.assertEqual(error.code, "NOT_FOUND")
        self.assertEqual(error.details["message"], f"{self.alias('b')} holds no assignment for pr:12")
        self.assertEqual(error.details["next"], "aos board assign pr:12 --role owner")
        self.assertIn("pending", self.run_as("a", *error.details["next"].split()[1:]))

    def test_assignment_in_another_lane_or_role(self):
        key = self.hold("--lane", "api")
        error = self.assign_from()
        self.assertEqual(error.code, "NOT_FOUND")
        self.assertIn(f"It holds {key} (role owner, board main, lane api)", error.details["message"])
        self.assertIn(key, self.run_as("a", *error.details["next"].split()[1:]))
        key = self.hold(role="reviewer")
        error = self.assign_from()
        self.assertIn(f"{key} (role reviewer", error.details["message"])
        self.assertEqual(error.details["next"], "aos board assign pr:12 --role owner")

    def test_several_assignments(self):
        keys = [self.hold(), self.hold()]
        error = self.assign_from()
        self.assertEqual(error.code, "AMBIGUOUS")
        self.assertIn(f"holds 2 assignments for pr:12: {', '.join(keys)}", error.details["message"])
        self.assertEqual(error.details["choices"], keys)
        self.assertEqual(error.details["next"], "aos board release " + keys[0])


class ReadHint(CoordinationCase):
    def setUp(self):
        super().setUp()
        self.run_as("a", "seat", "start", "director")
        self.run_as("b", "seat", "start", "owner")

    def send(self, title, body=""):
        args = []
        if body:
            path = self.cwd / "body.md"
            path.write_text(body)
            args = ["--body-file", str(path)]
        return self.posting("a", "send", self.alias("b"), title, *args)

    def hints(self, page):
        return re.findall(r"^aos inbox read .*$", page, re.M)

    def test_only_hidden_bodies(self):
        self.send("Subject only")
        self.send("Short", "A short body")
        self.send("é" * 90)
        self.assertEqual(self.hints(self.run_as("b", "inbox")), [])
        keys = [self.send("Long", "first " * 40), self.send("Longer", "second " * 40)]
        for page in (self.run_as("b", "inbox"), self.run_as("b", "inbox", "list")):
            self.assertEqual(self.hints(page), ["aos inbox read " + " ".join(keys)])
        page = self.run_as("b", *self.hints(page)[0].split()[1:])
        self.assertIn("first first", page)
        self.assertIn("second second", page)
        self.assertNotIn("Subject only", page)
        more = self.run_as("b", "inbox", "read", *keys, "--budget", "250")
        command = re.search(r"^more: aos (.+)$", more, re.M)[1]
        self.assertIn("second second", self.run_as("b", *command.split()))
        page = self.run_as("a", "inbox", "--seat", self.alias("b"))
        self.assertEqual(self.hints(page), [f"aos inbox read {' '.join(keys)} --seat {self.alias('b')}"])
        self.assertIn("first first", self.run_as("a", *self.hints(page)[0].split()[1:]))

    def test_wait_prints_the_same_hint(self):
        self.send("Subject only")
        self.assertEqual(self.hints(self.run_as("b", "inbox", "--wait")), [])
        key = self.send("Long", "text " * 40)
        self.assertEqual(self.hints(self.run_as("b", "inbox", "--wait")), ["aos inbox read " + key])

    def test_read_takes_one_address_or_several_ids(self):
        key = self.send("Hello")
        for words in ((key, "pr:1"), ("pr:1", "pr:2")):
            with self.assertRaises(Failure) as error:
                self.run_as("b", "inbox", "read", *words)
            self.assertEqual(error.exception.code, "USAGE")
        self.assertIn("Hello", self.run_as("b", "inbox", "read"))
