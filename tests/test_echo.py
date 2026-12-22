"""Every command action declares what the poll later reports for it. See aos.core.observed."""

import unittest

from aos.adapters.github import Github
from aos.core.actions import Action
from aos.core.store import Failure
from aos.host import actions
from aos.plugins.workflow import ECHO
from tests import test_coordination as coordination

A, B = coordination.A, coordination.B

# Action -> (echo, whether the actor wakes when its receipt tells it the state).
# A new Github action fails test_every_action_has_a_row until it has a row.
ROWS = {
    "pr create": ("object", None),
    "pr ready": ("state", False),
    "pr merge": ("state", False),
    "pr review": ("object", None),
    "pr approve": ("object", None),
    "pr request-changes": ("object", None),
    "pr tests publish": ("checks", None),
    "issue triage": ("none", None),
}


class Echo(coordination.ObservedCase):
    def test_every_action_has_a_row(self):
        self.assertEqual(set(ROWS), set(Github.actions))
        self.assertEqual({name: row[0] for name, row in ROWS.items()},
                         {name: ECHO[name] for name in ROWS})

    def test_an_action_must_declare_a_known_echo(self):
        words = ("pr ready", "github", "main", "pr:12", "a/b", 1, "test", {})
        with self.assertRaises(TypeError):
            Action(*words)
        with self.assertRaises(ValueError):
            Action(*words, echo="status")

    def test_state_actions(self):
        for name, (echo, actor_wakes) in ROWS.items():
            if echo != "state":
                continue
            with self.subTest(action=name):
                # Each row starts from fresh follows and the head it moves from.
                self.doCleanups()
                self.setUp()
                if name == "pr merge":
                    # Keep b subscribed through preflight so only the merge can wake it.
                    self.follow("b", "merged")
                _, notes = self.full("a", *name.split(), "12", "--head", A)
                self.assertEqual(self.wakes(), actor_wakes)
                self.assertTrue(self.wakes(self.other))
                if name == "pr merge":
                    self.assertIn("follow ended: merged", notes)
                    self.assertFalse(self.follows())
                    for person in "ab":
                        self.assertIn(f"NEWS pr:12 · {A} · merged", self.run_as(person, "inbox"))
                else:
                    self.seen("a", "b")
                closed = dict(state="closed", merged=True) if name == "pr merge" else {}
                self.poll(A, "2", **closed)
                for person in "ab":
                    self.assertNotIn("NEWS", self.run_as(person, "inbox"))
                if not closed:  # A merge is final. No later value can follow it.
                    self.follow("a", "merged")
                    self.poll(B, "3")
                    self.assertTrue(self.wakes())

    def test_merge_completes_owners_last_assignment(self):
        assignment = self.row("SELECT id FROM assignments WHERE status='claimed'")[0]
        receipt, notes = self.full("a", "pr", "merge", "12", "--head", A)
        self.assertEqual(receipt["completed"], [assignment])
        self.assertIn("HOLDS nothing", notes)
        self.assertEqual(self.row("SELECT status FROM assignments WHERE id=?", assignment)[0], "done")
        self.assertFalse(self.wakes())

    def test_merge_lifts_deferral_and_reports_terminal_result(self):
        self.poll(A, "2")
        self.follow("a", "green")
        self.run_as("a", "board", "init")
        self.run_as("d", "seat", "start", "director")
        self.run_as("d", "board", "defer", "pr:12", "WAIT_X", "--until", "merged")
        _, notes = self.full("a", "pr", "merge", "12", "--head", A)
        self.assertIn("deferral lifted: WAIT_X", notes)
        self.assertIn("follow ended: merged", notes)
        self.assertNotIn("follow ended: green", notes)
        self.assertEqual(self.row("SELECT count(*) FROM active_directives")[0], 0)

    def test_merge_ends_quiet_changed_follow(self):
        self.follow("a", "changed")
        _, notes = self.full("a", "pr", "merge", "12", "--head", A)
        self.assertFalse(self.wakes())
        self.assertFalse(self.follows())
        self.assertIn("follow ended: merged", notes)

    def test_operator_merge_wakes_actor(self):
        self.poll(A, "2")
        self.seen("a")
        _, notes = self.full("a", "pr", "merge", "12", "--head", A, operator=True)
        self.assertNotIn("HOLDS nothing", notes)
        self.assertTrue(self.wakes())
        self.assertIn("merged", self.run_as("a", "inbox"))

    def uncertain_merge(self):
        fake = self.host.providers["fake-github"]
        fake.control.write_text("lost")
        with self.assertRaises(Failure) as error:
            self.full("a", "pr", "merge", "12", "--head", A)
        self.assertEqual(error.exception.code, "UNCERTAIN")
        fake.control.unlink()
        self.seen("a")
        return error.exception.details["attempt"]

    def test_recovered_merge_wakes_actor(self):
        op = self.uncertain_merge()
        actions.recover(self.host.store, self.host.providers["fake-github"], op, self.host.policy)
        self.assertTrue(self.wakes())
        self.assertIn("merged", self.run_as("a", "inbox"))

    def test_another_seat_inspects_merge_and_actor_wakes(self):
        self.full("b", "pr", "merge", "--inspect", self.uncertain_merge())
        self.assertTrue(self.wakes())
        self.assertIn("merged", self.run_as("a", "inbox"))

    def test_poll_first_merge_wakes_both_followers(self):
        self.poll(A, "2", state="closed", merged=True)
        self.assertTrue(self.wakes())
        self.assertTrue(self.wakes(self.other))


if __name__ == "__main__":
    unittest.main()
