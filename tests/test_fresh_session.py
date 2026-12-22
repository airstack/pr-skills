"""A fresh session in a linked thread, reassignment errors and the inbox read hint."""

from dataclasses import replace
import re

from aos.core import claims, waits
from aos.core.store import Failure
from tests.test_coordination import CoordinationCase

HELD = " · no thread link · thread held by "


class FreshSession(CoordinationCase):
    """a is the director, b the first session of the thread and c its fresh session."""

    def setUp(self):
        super().setUp()
        for p in "bc":
            self.people[p] = replace(self.people[p], thread="target", thread_provider="t3", child=True, wake_hint="wake")
        self.run_as("a", "seat", "start", "director")
        self.run_as("b", "seat", "start", "owner", "--return-to", self.alias("a"))
        self.old = self.alias("b")
        self.start = ("seat", "start", "owner", "--return-to", self.alias("a"))

    def claim(self, p, topic):
        key = self.run_as("a", "board", "assign", topic, "--role", "owner").split()[2]
        return key, self.run_as(p, "seat", "start", "owner", "--assignment", key)

    def linked(self):
        return [seat for (seat,) in self.db.execute("SELECT seat FROM threads")]

    def row_of(self, alias, *words):
        return next(line for line in self.run_as("a", *words).splitlines() if line.startswith(alias + " ·"))

    def test_start_names_the_holder_and_retirement_hands_over(self):
        note = (f"This T3 thread is still linked to {self.old}. AOS cannot see or wake this seat. If this session "
                f"replaced it, run aos seat retire {self.old}. Your seat then gets the link.")
        ask = " A subagent, or a session that is not sure, leaves the link alone and asks its parent."
        self.assertEqual(self.run_as("c", *self.start).splitlines()[1], note + ask)
        held, _ = self.claim("b", "issue:7")
        _, page = self.claim("c", "issue:8")
        self.assertIn(f"{note} Retiring releases its claims: {held} (issue:7).{ask}\n", page)
        self.db.execute("UPDATE threads SET availability='working',status='running',project='p',"
                        "wake_error='uncertain',wake_boot=?,wake_until=1e12", (claims.BOOT,))
        self.assertEqual(self.linked(), [self.token("b").seat])
        self.run_as("c", "seat", "retire", self.old)
        self.assertEqual(
            tuple(self.row("SELECT seat,availability,status,project,wake_error,hint FROM threads")),
            (self.token("c").seat, None, "unknown", "", None, "wake"))
        # A child that starts next in the same thread cannot take the link.
        child = replace(self.people["c"], native="child")
        page = self.host.dispatch(("seat", "start", "reviewer", "--return-to", self.alias("c")), instance=child)[0]
        self.assertNotIn("still linked", page)
        self.assertNotIn("still linked", self.run_as("c", *self.start))
        self.assertEqual(self.linked(), [self.token("c").seat])
        self.assertNotIn("no thread link", self.run_as("a", "seat", "list"))

    def test_only_a_start_takes_a_link_freed_from_another_thread(self):
        self.people["d"] = replace(self.people["d"], thread="other", thread_provider="t3", child=True)
        self.run_as("c", *self.start)
        self.run_as("d", *self.start)
        # An unlinked actor of another thread does not get this link either.
        self.db.execute("DELETE FROM threads WHERE thread='other'")
        self.run_as("d", "seat", "retire", self.old)
        self.assertEqual(self.linked(), [])
        self.run_as("c", "inbox")
        self.assertEqual(self.linked(), [])
        self.assertIn(" · no thread link", self.row_of(self.alias("c"), "seat", "list"))
        self.assertNotIn("still linked", self.run_as("c", *self.start))
        self.assertEqual(self.linked(), [self.token("c").seat])

    def test_director_without_a_thread_gets_no_link(self):
        self.run_as("c", *self.start)
        self.run_as("a", "seat", "retire", self.old)
        self.assertEqual(self.linked(), [])

    def test_link_never_moves_by_itself(self):
        token = self.token("b")
        old = token.seat
        self.db.execute("UPDATE executions SET instance=json_set(instance,'$[1]','old/ns/1/1') WHERE id=?",
                        (token.execution,))
        self.run_as("c", *self.start)
        self.run_as("c", "inbox")
        self.assertIn("still linked", self.run_as("c", *self.start))
        self.assertEqual(self.linked(), [old])
        self.assertIsNone(self.row("SELECT retired FROM seats WHERE id=?", old)[0])

    def test_recognized_subagents_get_no_line(self):
        agent = replace(self.people["b"], agent="helper")
        nested = self.people["c"]
        for instance, words in (
            (agent, ("seat", "start", "reviewer", "--return-to", self.alias("a"))),
            (nested, ("seat", "start", "reviewer", "--return-to", self.old)),
            (agent, ("seat", "start", "implementer", "--delegated")),
        ):
            with self.subTest(words=words):
                self.assertNotIn("still linked", self.host.dispatch(words, instance=instance)[0])
        self.assertNotIn("no thread link", self.run_as("a", "seat", "list"))
        self.assertEqual(self.linked(), [self.token("b").seat])

    def test_holder_resumes_without_a_line(self):
        self.assertNotIn("still linked", self.run_as("b", *self.start))
        self.assertNotIn("no thread link", self.run_as("a", "seat", "list"))

    def test_parent_sees_who_holds_the_thread(self):
        self.claim("c", "issue:8")
        new, seat = self.alias("c"), self.token("c").seat
        self.assertIn(HELD + self.old, self.row_of(new, "seat", "list"))
        self.assertIn(HELD + self.old, self.run_as("a", "report", new))
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (seat,))
        for _ in range(2):
            waits.duties(self.host.store, 120)
        page = self.run_as("a", "inbox")
        self.assertEqual(page.count(f"{new} · claimed work, no waiter · check progress{HELD}{self.old}"), 1)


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
        same = self.send("é" * 90, "x" * 180)
        page = self.run_as("b", "inbox")
        self.assertEqual(self.hints(page), ["aos inbox read " + same])
        self.assertNotIn("x" * 180, page)
        self.run_as("b", "ack", same)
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
