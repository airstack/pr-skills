import argparse
import multiprocessing
import os
from unittest.mock import patch

from aos.core import Failure
from aos.host import config, registry
from aos.plugins import test_broker
from tests.test_broker import HEAD, RUN, TREE
from tests.test_coordination import CoordinationCase

CREATE = ("create", "--branch", "b", "--title", "work")
TRIGGERS = (CREATE, ("ready", "12"), ("approve", "12"), ("request-changes", "12", "--body", "fix"))


class Backfill(CoordinationCase):
    def setUp(self):
        super().setUp()
        self.fake = self.host.providers["fake-github"]
        self.settings = self.layers["runtime"]["test_broker"]
        self.tree = self.enterContext(patch.object(test_broker, "head_tree", return_value=TREE))
        self.history = self.enterContext(patch.object(test_broker, "history", return_value=[RUN | dict(repo="")]))
        self.enterContext(patch("aos.host.sync.ensure"))

    def pr(self, *args, **flags):
        return self.host.dispatch(("pr", *args), instance=self.people["a"], **flags)

    def count(self):
        return self.row("SELECT count(*) FROM actions WHERE action='pr tests publish'")[0]

    def test_default_off(self):
        self.assertFalse(self.settings["backfill"])
        for args in TRIGGERS:
            self.assertEqual(self.pr(*args)[0]["status"], "confirmed")
        self.history.assert_not_called()
        self.tree.assert_not_called()
        self.assertEqual(self.count(), 0)

    def test_config(self):
        (self.config / "runtime.jsonc").write_text('{"test_broker":{"backfill":true}}')
        self.assertTrue(config.read_checkout(self.config)["runtime"]["test_broker"]["backfill"])
        (self.config / "runtime.local.jsonc").write_text('{"test_broker":{"backfill":false}}')
        self.assertFalse(config.read_checkout(self.config)["runtime"]["test_broker"]["backfill"])
        for setting in ({"backfill": 1}, {"other": True}, False):
            with self.assertRaises(ValueError):
                config.validate("runtime", {"test_broker": setting})
        with self.assertRaises((argparse.ArgumentError, Failure)):
            test_broker.parse(["12", "--verified", "--backfill"])

    def test_triggers(self):
        self.settings["backfill"] = True
        self.run_as("a", "seat", "start", "owner")
        for index, args in enumerate(TRIGGERS, 1):
            row, notes = self.pr(*args)
            self.assertEqual(row["head"], HEAD)
            self.assertIn("Test evidence · confirmed · " + ("unit passed" if index == 1 else "unchanged"),
                          str(notes))
            self.assertEqual(self.count(), index)
            self.assertEqual(self.history.call_count, index)
            self.history.assert_called_with("", 7, backfill=True)
            self.pr(args[0], "--inspect", row["attempt"])
            if args[0] == "approve":
                self.pr(*args)
            self.assertEqual(self.history.call_count, index)
        self.assertEqual(self.row("SELECT count(DISTINCT actor) FROM actions")[0], 1)

    def test_board(self):
        self.settings["backfill"] = True
        boards = self.layers["project"]["boards"]
        boards["main"].update(repo="acme/other", repo_id=1)
        boards["second"].update(repo="acme/app", repo_id=2)
        self.history.return_value = [RUN]
        _, notes = self.pr("approve", "12", "--board", "second")
        self.assertIn("unit passed", str(notes))
        self.history.assert_called_once_with("acme/app", 7, backfill=True)
        self.assertEqual(self.row("SELECT board FROM actions WHERE action='pr tests publish'")[0], "second")

    def test_excluded(self):
        self.settings["backfill"] = True
        self.pr(*CREATE, "--draft")
        self.pr("review", "12", "--body", "comment")
        self.pr("ready", "12", dry_run=True)
        self.fake.control.write_text("reject")
        with self.assertRaisesRegex(Failure, "REJECTED"):
            self.pr("approve", "12")
        self.fake.control.write_text("lost")
        with self.assertRaisesRegex(Failure, "UNCERTAIN") as lost:
            self.pr("ready", "12")
        self.pr("ready", "--inspect", lost.exception.details["attempt"])
        self.history.assert_not_called()
        self.assertEqual(self.count(), 0)

    def test_failures(self):
        self.settings["backfill"] = True
        self.tree.side_effect = Failure("UNAVAILABLE", message="missing", next="git fetch origin " + HEAD)
        row, notes = self.pr("approve", "1")
        self.assertEqual(row["status"], "confirmed")
        note, = notes
        self.assertIn("git fetch origin " + HEAD, note)
        self.assertIn("retry: aos pr tests publish 1 --verified --head " + HEAD, note)
        self.history.assert_not_called()
        self.tree.side_effect = None
        self.history.side_effect = [
            Failure("UNAVAILABLE", message="bad schema\nmore"),
            Failure("UNAVAILABLE", message="timeout"),
            Failure("UNAVAILABLE", message="exit 1"),
            RuntimeError("private"),
            [],
        ]
        reasons = ("bad schema", "timeout", "exit 1", "unexpected error", "none verified")
        for index, reason in enumerate(reasons, 2):
            row, notes = self.pr("approve", str(index))
            self.assertEqual(row["status"], "confirmed")
            note, = notes
            self.assertIn(reason, note)
            self.assertNotIn("\n", note)
            if index < 6:
                self.assertIn(f"retry: aos pr tests publish {index} --verified --head {HEAD}", note)
            else:
                self.assertNotIn("Warning", note)
        self.assertEqual(self.count(), 0)

    def test_moved(self):
        self.settings["backfill"] = True
        original = self.fake.candidate

        def candidate(adapter, action):
            result = original(action)
            if action.kind == "pr tests publish":
                result["head"] = TREE
            return result

        with patch.object(type(self.fake), "candidate", candidate):
            row, notes = self.pr("approve", "12")
        self.assertEqual(row["status"], "confirmed")
        self.assertIn(f"head moved to {TREE}", str(notes))
        self.history.assert_not_called()
        self.assertEqual(self.count(), 0)

    def test_uncertain(self):
        self.settings["backfill"] = True
        def lose(*args, **kwargs):
            self.fake.control.write_text("lost")
            return self.history.return_value

        self.history.side_effect = lose
        _, notes = self.pr("approve", "12")
        attempt = self.row("SELECT id FROM actions WHERE action='pr tests publish'")[0]
        self.assertIn("aos pr tests publish --inspect " + attempt, str(notes))
        self.fake.control.unlink()
        self.history.side_effect = None
        _, notes = self.pr("ready", "12")
        self.assertIn("aos pr tests publish --inspect " + attempt, str(notes))
        self.assertEqual(self.count(), 1)

    def test_registration(self):
        r = registry.Registry()
        for r.owner, path in (("pr", "pr ready"), ("test-broker", "pr review")):
            with self.assertRaises(ValueError):
                r.follow(path, lambda *args: ())

    def test_hook(self):
        self.settings["backfill"] = True
        parent = os.getpid()
        def hook(call, result):
            try:
                self.pr("approve", "13")
            except Failure as exc:
                return (exc.details["message"],)
            return ("unexpected write",)

        r = self.host.registry
        r.hook_context = multiprocessing.get_context("fork")
        r.hook("pr approve", "after", hook)
        def history(*args, **kwargs):
            self.assertEqual(os.getpid(), parent)
            self.assertFalse(self.db.in_transaction)
            return self.history.return_value

        self.history.side_effect = history
        _, notes = self.pr("approve", "12")
        self.assertIn("Hooks are read-only", notes)
        self.assertIn("Test evidence · confirmed", str(notes))
        self.assertEqual(self.count(), 1)
