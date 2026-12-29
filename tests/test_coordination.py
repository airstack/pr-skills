"""M2 contract tests use real connections, transactions, body files and senders."""

import io
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from aos.adapters.harness import Harness
from aos.core import claims, imports, mail, seats, verdicts, waits
from aos.core.store import Failure
from aos.host import actions, projects, sync
from aos.host.cli import Host
from aos.sdk import Instance, Observation, Outcome, Source
from tests.base import retry_fixture_writes
from tests.test_host import fake_layers, repo, LAUNCHER


class CoordinationCase(unittest.TestCase):
    def setUp(self):
        # A detached duty can still write history while the directory goes away.
        tmp = self.enterContext(tempfile.TemporaryDirectory(ignore_cleanup_errors=True))
        self.cwd = Path(tmp) / "repo"
        self.config = repo(self.cwd)
        self.enterContext(patch.dict(os.environ, AIRSTACK_AOS_HOME=tmp + "/home"))
        projects.register(self.cwd, "dev", "test")
        self.layers = fake_layers(self.cwd)
        self.layers["machine"].update(counter_ms=10, request=3, lease=10)
        self.host = Host(self.layers)
        self.addCleanup(self.close, self.host)
        retry_fixture_writes(self.host.store)
        self.db = self.host.store.db
        self.pool = ThreadPoolExecutor(8)
        self.addCleanup(self.pool.shutdown)
        self.people = {
            p: Instance(self.layers["machine_id"], claims.identity(), p)
            for p in "abcd"
        }

    def close(self, host):
        host.close()
        if hasattr(host.writer, "worker"):
            host.writer.worker.wait(timeout=5)

    def run_as(self, p, *words, **flags):
        return self.host.dispatch(words, instance=self.people[p], **flags)[0]

    def concurrent(self, p, *words, barrier=None):
        host = Host(self.layers)
        retry_fixture_writes(host.store)
        try:
            if barrier:
                barrier.wait(10)
            return host.dispatch(words, instance=self.people[p])[0]
        finally:
            self.close(host)

    def row(self, sql, *args):
        return self.db.execute(sql, args).fetchone()

    def token(self, p):
        return seats.previous(self.db, self.people[p])

    def alias(self, p):
        return self.token(p).check(self.db)["alias"]

    def posting(self, p, *args):
        return self.run_as(p, "inbox", *args).split()[0]

    def arm(self, p, *args):
        future = self.pool.submit(self.concurrent, p, "inbox", "--wait", *args)
        end = time.monotonic() + 10
        while not self.row("SELECT 1 FROM waits WHERE seat=? ", self.token(p).seat):
            if future.done():
                self.fail(future.result())
            self.assertLess(time.monotonic(), end)
            time.sleep(0.003)
        return future


class Coordination(CoordinationCase):
    def test_unmarked_child_keeps_identity_account_and_wait(self):
        self.run_as("a", "seat", "start", "owner")
        self.layers["project"]["account"] = "author"
        self.layers["runtime"]["roles"]["reviewer"] = {"account": "reader"}

        def call(*args):
            return self.host.dispatch(args)[0]

        with patch.dict(os.environ, {"CODEX_THREAD_ID": "reader-thread"}, clear=True):
            start = call("seat", "start", "reviewer", "--return-to", self.alias("a"))
            alias = start.split()[0]
            self.assertIn(alias, call("seat", "list"))
            self.assertIn(alias, call("seat", "start", "reviewer"))
            result = call("pr", "approve", "12")
            intent = self.row(
                "SELECT intent FROM attempts WHERE operation=?", result["attempt"]
            )[0]
            self.assertEqual(json.loads(intent)["account"], "reader")
            self.posting("a", "send", alias, "return now")
            self.assertIn("return now", call("inbox", "--wait", "--timeout", "1"))
        self.assertEqual(self.row("SELECT count(*) FROM seats")[0], 2)
        self.assertEqual(self.row("SELECT count(*) FROM members")[0], 1)

    def test_unmarked_child_survives_parent_retirement(self):
        parent = self.people["a"]
        self.people["b"] = replace(parent, child=True)
        self.run_as("a", "seat", "start", "owner")
        self.run_as("b", "seat", "start", "reviewer", "--return-to", self.alias("a"))
        child = self.token("b")
        self.run_as("a", "seat", "retire")
        self.assertEqual(self.token("a"), child)
        self.assertIn(self.alias("b"), self.run_as("a", "inbox"))
        self.run_as("a", "seat", "retire")
        with self.assertRaisesRegex(Failure, "FENCED"):
            self.run_as("a", "inbox")
        self.assertEqual(self.row("SELECT count(*) FROM seats")[0], 2)

    def test_retired_child_cannot_approve_as_project_account(self):
        self.run_as("a", "seat", "start", "owner")
        owner = self.alias("a")
        self.layers["project"]["account"] = "author"
        self.layers["runtime"]["roles"]["reviewer"] = {"account": "reader"}
        child = ("seat", "start", "reviewer", "--return-to", owner)
        with patch.dict(os.environ, {"CODEX_THREAD_ID": "reader-thread"}, clear=True):
            alias = self.host.dispatch(child)[0].split()[0]
            self.run_as("a", "seat", "retire", alias)
            for command in (("pr", "approve", "12"), ("seat", "list"), ("inbox",)):
                with self.assertRaisesRegex(Failure, "FENCED") as error:
                    self.host.dispatch(command)
                self.assertIn("Retired by " + owner, error.exception.details["message"])
                self.assertIn(
                    "aos seat start reviewer", error.exception.details["message"]
                )
            self.assertFalse(self.row("SELECT 1 FROM attempts"))
            self.assertFalse(self.host.providers["fake-github"].path.exists())
            self.assertEqual(self.row("SELECT count(*) FROM seats")[0], 2)
            new_alias = self.host.dispatch(child)[0].split()[0]
            self.assertNotEqual(new_alias, alias)
            self.assertIn(new_alias, self.host.dispatch(("inbox",))[0])

    def test_completed_assignment_refuses_new_claim_as_done(self):
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "owner").split()[
            2
        ]
        self.run_as("b", "seat", "start", "owner", "--assignment", key)
        self.run_as("a", "board", "complete", key)
        with self.assertRaisesRegex(Failure, "CONFLICT") as error:
            self.run_as("c", "seat", "start", "owner", "--assignment", key)
        self.assertIn(f"{key} is done", error.exception.details["message"])
        self.assertIsNone(self.token("c"))

    def test_withdrawn_assignment_is_final(self):
        events = []
        self.host.store.history = type("Capture", (), {"offer": events.extend})()
        self.run_as("a", "seat", "start", "director")
        key = self.run_as("a", "board", "assign", "pr:12", "--role", "owner", "--brief", "Fix it").split()[2]
        self.posting("a", "send", "pr:12", "For the next owner", "--local")
        self.assertTrue(self.row("SELECT 1 FROM pending_mail WHERE assignment=?", key))
        for words in ((), ("--reason", "  ")):
            with self.assertRaisesRegex(Failure, "USAGE"):
                self.run_as("a", "board", "withdraw", key, *words)
        self.run_as("b", "seat", "start", "owner", "--assignment", key)
        with self.assertRaisesRegex(Failure, "CONFLICT") as error:
            self.run_as("a", "board", "withdraw", key, "--reason", "Stopped")
        self.assertIn(self.alias("b") + " holds " + key, error.exception.details["message"])
        self.run_as("b", "board", "release", key)
        self.posting("a", "send", "pr:12", "Another note", "--local")
        self.assertEqual(
            f"local · {key} withdrawn",
            self.run_as("a", "board", "withdraw", key, "--reason", "Director stopped\nthe work"),
        )
        self.assertFalse(self.row("SELECT 1 FROM pending_mail WHERE assignment=?", key))
        event = events[-1]
        self.assertEqual(
            (event["type"], event["subject"], event["data"]["reason"]),
            ("assignment.withdrawn", key, "Director stopped the work"),
        )
        for words in (
            ("board", "withdraw", key, "--reason", "Again"),
            ("board", "complete", key),
            ("board", "release", key),
        ):
            with self.assertRaisesRegex(Failure, "CONFLICT"):
                self.run_as("a", *words)
        with self.assertRaisesRegex(Failure, "CONFLICT") as error:
            self.run_as("c", "seat", "start", "owner", "--assignment", key)
        self.assertIn(f"{key} is withdrawn", error.exception.details["message"])
        # The end of its PR does not turn it into finished work.
        self.run_as("d", "pr", "claim", "12")
        self.run_as("d", "pr", "merge", "12")
        self.assertEqual(self.row("SELECT status,claimant FROM assignments WHERE id=?", key)[:], ("withdrawn", None))

    def test_role_names_and_configured_roles(self):
        for role in ("reviever", "pr-reviewer", "protocol", "pr-protocol"):
            for words in (
                ("seat", "start", role),
                ("board", "assign", "issue:1", "--role", role),
            ):
                with self.assertRaisesRegex(Failure, "USAGE") as error:
                    self.run_as("a", *words)
                self.assertIn("reviewer", error.exception.details["message"])
        self.assertIsNone(self.token("a"))
        text = self.run_as("a", "seat", "start", "review")
        self.assertIn("review protocol", text)
        self.assertNotIn("If your role instructions", text)

    def test_completing_assignment_reports_only_completion(self):
        self.run_as("a", "seat", "start", "director")
        k1 = self.run_as("a", "board", "assign", "issue:7", "--role", "owner").split()[2]
        k2 = self.run_as("a", "board", "assign", "issue:8", "--role", "owner").split()[2]
        self.run_as("b", "seat", "start", "owner", "--assignment", k1)
        self.assertEqual(f"local · {k1} done", self.run_as("b", "board", "complete", k1))
        self.run_as("c", "seat", "start", "owner", "--assignment", k2)
        self.assertNotIn("seat retire", self.run_as("a", "board", "complete", k2))

    def test_reader_approval_finishes_its_review_assignment(self):
        self.run_as("a", "pr", "claim", "12")
        review = self.run_as("a", "board", "assign", "pr:12", "--role", "reviewer").split()[2]
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1", child=True)
        self.run_as(
            "b", "seat", "start", "reviewer", "--return-to", self.alias("a"),
            "--assignment", review,
        )
        status = lambda: self.row("SELECT status FROM assignments WHERE id=?", review)[0]
        receipt = self.run_as("b", "pr", "request-changes", "12", "--body", "Add a zero case")
        self.assertNotIn("completed", receipt)
        self.assertEqual(status(), "claimed")
        self.assertNotIn("HOLDS", self.run_as("b", "inbox"))
        receipt = self.run_as("b", "pr", "review", "12", "--approve-comment", "--body", "Checked")
        self.assertEqual(receipt["completed"], [review])
        self.assertEqual(status(), "done")
        self.assertIn("\nHOLDS nothing\n", self.run_as("b", "inbox"))
        self.assertEqual(
            self.row("SELECT status FROM assignments WHERE role='owner'")[0], "claimed"
        )

    def test_merge_finishes_reviewer_work_without_waking_the_seat(self):
        events = []
        self.host.store.history = type("Capture", (), {"offer": events.extend})()
        self.run_as("a", "pr", "claim", "12")
        pending = self.run_as("a", "board", "assign", "pr:12", "--role", "owner").split()[2]
        self.posting("a", "send", "pr:12", "Waiting for the next owner", "--local")
        self.assertTrue(self.row("SELECT 1 FROM pending_mail WHERE assignment=?", pending))
        review = self.run_as("a", "board", "assign", "pr:12", "--role", "reviewer").split()[2]
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1", child=True)
        self.run_as(
            "b", "seat", "start", "reviewer", "--return-to", self.alias("a"),
            "--assignment", review,
        )
        self.run_as("b", "pr", "approve", "12")
        reviewer = self.token("b")
        counter = reviewer.check(self.db)["counter"]
        self.run_as("a", "board", "assign", "pr:123", "--role", "owner")
        self.run_as("a", "board", "assign", "pr:12", "pr:123", "--role", "owner")

        receipt = self.run_as("a", "pr", "merge", "12")
        self.assertEqual(
            [r[0] for r in self.db.execute("SELECT status FROM assignments ORDER BY rowid")],
            ["done", "done", "done", "pending", "pending"],
        )
        self.assertFalse(self.row("SELECT 1 FROM pending_mail WHERE assignment=?", pending))
        self.run_as("a", "pr", "merge", "--inspect", receipt["attempt"])
        self.run_as("a", "board", "complete", review)
        done = [e for e in events if e["type"] == "assignment.done"]
        self.assertEqual(len(done), 3)
        self.assertTrue({review, pending} <= {e["subject"] for e in done})
        confirmation = next(
            e for e in events if e["type"] == "attempt.confirmed" and e["subject"] == receipt["attempt"]
        )
        approved = [e for e in done if e["subject"] == review]
        self.assertEqual([e["data"]["reason"] for e in approved], ["approved"])
        self.assertIsNotNone(approved[0]["cause"])
        for event in done:
            self.assertEqual(event["topic"], "pr:12")
            if event["subject"] == review:
                continue
            self.assertEqual(event["cause"], confirmation["id"])
            self.assertEqual(event["data"]["reason"], "endpoint")
            self.assertEqual(event["data"]["operation"], receipt["attempt"])
        self.assertEqual(reviewer.check(self.db)["counter"], counter)
        self.assertFalse(waits.pending(self.db, reviewer.seat))
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (reviewer.seat,))
        waits.duties(self.host.store, 120)
        self.assertIsNotNone(self.row("SELECT auto_memberships FROM seats WHERE id=?", reviewer.seat)[0])

    def test_delegated_inbox_leaves_parent_notices_pending(self):
        self.run_as("a", "seat", "start", "director")
        parent = self.alias("a")
        seat = self.token("a").seat
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "owner").split()[2]
        self.run_as("b", "seat", "start", "owner", "--assignment", key)
        self.run_as("a", "inbox", "follow", "pr:1", "--until", "merged")
        self.run_as("b", "pr", "tests", "publish", "1", "--state", "success")
        self.run_as("b", "pr", "merge", "1")
        self.posting("b", "send", parent, "urgent")
        self.db.execute("UPDATE seats SET gap='missed updates' WHERE id=?", (seat,))
        delivered = self.token("a").check(self.db)["delivered"]
        self.people["c"] = replace(self.people["a"], child=True, agent="worker")
        for actor in ("a", "c"):
            guidance = self.run_as(actor, "seat", "start", "implementer", "--delegated")
            self.assertIn(f"`aos inbox --seat {parent}`", guidance)

        def check_notices(page):
            self.assertEqual(page.count("NEWS pr:1"), 2)
            for text in (key + " claimed by", "NEWS pr:1 · green", "· merged", "urgent", "GAP missed updates"):
                self.assertIn(text, page)

        check_notices(self.run_as("c", "inbox"))
        check_notices(self.run_as("c", "inbox", "list"))
        self.assertIsNone(self.token("c"))
        # Without a marker the child must explicitly inspect the parent's alias.
        check_notices(self.run_as("a", "inbox", "--seat", parent))
        self.assertEqual(waits.pending(self.db, seat), 2)
        self.assertEqual(self.token("a").check(self.db)["delivered"], delivered)
        check_notices(self.run_as("a", "inbox"))
        self.assertFalse(waits.pending(self.db, seat))
        self.assertNotIn("NEWS", self.run_as("a", "inbox"))

    def test_delegated_start_without_parent_stays_unbound(self):
        guidance = self.run_as("a", "seat", "start", "implementer", "--delegated")
        self.assertIn("Parent seat unknown", guidance)
        self.assertIsNone(self.token("a"))

    def test_native_subagent_inspects_marked_thread_parent(self):
        self.run_as("a", "seat", "start", "owner")
        self.people["c"] = replace(self.people["c"], child=True, thread="own", thread_provider="t3")
        self.run_as("c", "seat", "start", "implementer", "--return-to", self.alias("a"))
        parent = self.alias("c")
        self.posting("b", "send", parent, "nested notice")
        self.people["g"] = replace(self.people["c"], agent="worker")
        guidance = self.run_as("g", "seat", "start", "implementer", "--delegated")
        self.assertIn(f"`aos inbox --seat {parent}`", guidance)
        self.assertIn("nested notice", self.run_as("g", "inbox"))
        self.assertIsNone(self.token("g"))
        self.assertTrue(waits.pending(self.db, self.token("c").seat))
        self.assertIn("nested notice", self.run_as("c", "inbox"))
        self.assertFalse(waits.pending(self.db, self.token("c").seat))

    def test_bound_child_presents_own_inbox(self):
        self.run_as("a", "seat", "start", "owner")
        self.people["c"] = replace(self.people["a"], child=True)
        self.run_as("c", "seat", "start", "reviewer", "--return-to", self.alias("a"))
        self.posting("b", "send", self.alias("c"), "review request")
        self.assertIn("review request", self.run_as("c", "inbox"))
        self.assertFalse(waits.pending(self.db, self.token("c").seat))

    def test_child_claim_of_parent_created_work_sends_no_notice(self):
        self.run_as("a", "seat", "start", "owner")
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "reviewer").split()[2]
        self.run_as(
            "b", "seat", "start", "reviewer", "--return-to", self.alias("a"),
            "--assignment", key,
        )
        self.assertNotIn(key + " claimed by", self.run_as("a", "inbox"))
        key2 = self.run_as("a", "board", "assign", "issue:8", "--role", "owner").split()[2]
        self.run_as("c", "seat", "start", "owner", "--assignment", key2)
        self.assertIn(key2 + " claimed by", self.run_as("a", "inbox"))

    def test_delegate_cannot_retire_claimed_owner_seat(self):
        self.people["b"] = replace(self.people["b"], child=True)
        keys = []
        for topic in ("issue:7", "issue:8"):
            key = self.run_as("a", "board", "assign", topic, "--role", "owner").split()[2]
            keys.append(key)
            self.run_as("b", "seat", "start", "owner", "--assignment", key)
        token = self.token("b")
        self.run_as("b", "seat", "start", "implementer", "--delegated")
        with self.assertRaisesRegex(Failure, "CONFLICT") as error:
            self.run_as("b", "seat", "retire")
        message = error.exception.details["message"]
        self.assertIn("delegated subagent", message)
        self.assertIn("Complete or release", message)
        self.assertEqual(self.token("b"), token)
        for key in keys:
            self.assertIn(key, message)
            self.assertEqual(
                self.row("SELECT claimant FROM assignments WHERE id=?", key)[0],
                token.seat,
            )
        self.run_as("b", "board", "complete", keys[0])
        self.run_as("b", "board", "release", keys[1])
        self.run_as("b", "seat", "retire")
        with self.assertRaisesRegex(Failure, "FENCED"):
            self.token("b")

    def test_remote_retirement_names_released_claims_for_recovery(self):
        keys = []
        for topic in ("issue:7", "issue:8"):
            key = self.run_as("a", "board", "assign", topic, "--role", "owner").split()[2]
            self.run_as("b", "seat", "start", "owner", "--assignment", key)
            keys.append(key)
        self.run_as("a", "seat", "retire", self.alias("b"))
        with self.assertRaisesRegex(Failure, "FENCED") as error:
            self.run_as("b", "inbox")
        hint = error.exception.details["message"]
        self.assertIn(f"aos seat start owner --assignment {keys[0]}", hint)
        for key in keys:
            self.assertIn(key, hint)
            self.run_as("b", "seat", "start", "owner", "--assignment", key)

    def test_completed_child_retirement_preserves_coordinator(self):
        self.run_as("a", "seat", "start", "coordinator")
        original = self.token("a")
        coordinator = self.alias("a")
        for worker in "bc":
            key = self.run_as(
                "a", "board", "assign", "issue:7", "--role", "owner"
            ).split()[2]
            self.run_as(worker, "seat", "start", "owner", "--assignment", key)
            child = self.alias(worker)
            self.run_as("a", "board", "complete", key)
            self.run_as("a", "board", "complete", key)
            if worker == "b":
                self.run_as("a", "seat", "takeover", child)
                self.run_as("a", "seat", "retire")
                with self.assertRaisesRegex(Failure, "FENCED") as error:
                    self.run_as("a", "seat", "list")
                hint = error.exception.details["message"]
                self.assertIn(child, hint)
                self.assertIn(
                    f"aos seat start coordinator to resume {coordinator}", hint
                )
                self.run_as("a", "seat", "start", "coordinator")
            else:
                self.run_as("a", "seat", "retire", child)
            self.assertEqual(self.token("a").seat, original.seat)
            self.assertIn("done", self.run_as("a", "report", "issue:7"))
            self.assertEqual(
                self.row("SELECT status FROM assignments WHERE id=?", key)[0], "done"
            )
            self.assertEqual(self.row("SELECT count(*) FROM members")[0], 1)
        self.run_as("a", "seat", "retire")
        self.assertFalse(self.row("SELECT * FROM memberships"))

    def test_process_exit_resumes_claim_and_follow_without_duplicate(self):
        events = []
        self.host.store.history = type("Capture", (), {"offer": events.extend})()
        self.run_as("a", "seat", "start", "director")
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "owner").split()[2]
        with subprocess.Popen(["sleep", "30"]) as process:
            try:
                self.people["b"] = replace(self.people["b"], process=claims.identity(process.pid))
                self.run_as("b", "seat", "start", "owner", "--assignment", key)
                self.run_as("b", "inbox", "follow", "pr:1", "--until", "green")
                self.run_as("b", "inbox", "follow", "pr:2", "--until", "merged")
                self.host.store.write(lambda tx: mail.observe(tx, "pr:2", "head", "merged"))
                self.assertIn("NEWS", self.run_as("b", "inbox"))
                old = self.token("b")
            finally:
                process.terminate()
        self.people["c"] = replace(self.people["b"], process=claims.identity())
        page = self.run_as("c", "inbox")
        token = self.token("c")
        self.assertEqual(old.seat, token.seat)
        self.assertEqual(token.check(self.db)["role"], "owner")
        self.assertIn("claimed", page)
        self.assertNotIn("NEWS", page)
        self.assertEqual(self.row("SELECT seat FROM subscriptions")[0], old.seat)
        self.assertNotIn("Duplicate instance", self.run_as("a", "inbox"))
        self.assertEqual([e["type"] for e in events if e["type"].startswith("seat.")][-1], "seat.resumed")
        with self.assertRaisesRegex(Failure, "FENCED"):
            old.check(self.db)

    def test_new_native_session_replays_presentation_without_duplicate(self):
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1", thread="same", thread_provider="example")
        self.run_as("b", "seat", "start", "owner")
        self.run_as("b", "inbox", "follow", "pr:12", "--until", "merged")
        self.host.store.write(lambda tx: mail.observe(tx, "pr:12", "head", "merged"))
        self.posting("a", "send", self.alias("b"), "Still open")
        self.assertIn("NEWS", self.run_as("b", "inbox"))
        old = self.token("b")
        self.assertFalse(waits.pending(self.db, old.seat))
        self.people["c"] = replace(self.people["b"], process=claims.identity(), native="next")
        self.run_as("c", "seat", "list")
        self.assertIsNone(self.token("c"))
        self.run_as("c", "inbox", "follow", "pr:13", "--until", "merged")
        self.assertEqual(self.token("c").seat, old.seat)
        self.assertEqual(waits.pending(self.db, old.seat), 2)
        page = self.run_as("c", "inbox")
        self.assertIn("NEWS", page)
        self.assertNotIn("Duplicate instance", page)

    def test_independent_children_keep_distinct_native_sessions_on_one_thread(self):
        self.run_as("a", "seat", "start", "owner")
        for p, role in (("b", "reviewer"), ("c", "security-reviewer")):
            self.people[p] = replace(self.people[p], child=True, thread="inherited", thread_provider="example")
            self.run_as(p, "seat", "start", role, "--return-to", self.alias("a"))
        self.assertNotEqual(self.token("b").seat, self.token("c").seat)
        self.assertNotIn("Duplicate instance", self.run_as("a", "inbox"))
        self.assertEqual(self.token("b").check(self.db)["role"], "reviewer")

    def test_primary_does_not_resume_a_different_native_child(self):
        self.people["b"] = replace(
            self.people["b"], child=True, thread="inherited", thread_provider="example", process="old/ns/1/1"
        )
        self.run_as("b", "seat", "start", "reviewer")
        self.people["d"] = replace(self.people["d"], thread="inherited", thread_provider="example")
        self.run_as("d", "seat", "start", "owner")
        self.assertNotEqual(self.token("b").seat, self.token("d").seat)

    def test_unretired_child_keeps_parent_active(self):
        self.people["a"] = replace(self.people["a"], process="old/ns/1/1")
        self.run_as("a", "seat", "start", "director")
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "owner").split()[2]
        self.run_as("b", "seat", "start", "owner", "--assignment", key)
        parent = self.token("a")
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (parent.seat,))
        waits.duties(self.host.store, 120)
        self.assertIsNone(parent.check(self.db)["retired"])
        self.run_as("b", "board", "complete", key)
        self.run_as("b", "seat", "retire")
        self.db.executescript("UPDATE maintenance SET probe_due=0; UPDATE seats SET probed=0;")
        waits.duties(self.host.store, 120)
        self.assertIsNotNone(self.row("SELECT retired FROM seats WHERE id=?", parent.seat)[0])

    def test_auto_retired_parent_and_creator_receive_notices_on_resume(self):
        for p in "ab":
            self.people[p] = replace(self.people[p], process="old/ns/1/1")
            self.run_as(p, "seat", "start", "owner")
        self.run_as("a", "pr", "create", "--branch", "work", "--title", "Work")
        parent = self.alias("b")
        self.db.execute("UPDATE seats SET last_seen=1")
        waits.duties(self.host.store, 120)
        self.assertEqual(self.row("SELECT count(*) FROM seats WHERE retired IS NOT NULL")[0], 2)
        self.run_as("c", "seat", "start", "reviewer", "--return-to", parent)
        self.people["d"] = replace(self.people["c"], process=claims.identity(os.getppid()))
        self.run_as("d", "pr", "approve", "12")
        for p in "ab":
            self.people[p] = replace(self.people[p], process=claims.identity())
            page = self.run_as(p, "inbox")
            self.assertIn("approved", page)
            self.assertEqual(page.count("Duplicate instance"), int(p == "b"))

    def test_auto_retired_mail_receipt_and_overdue_alert(self):
        self.run_as("a", "seat", "start", "director")
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        alias = self.run_as("b", "seat", "start", "owner").split()[0]
        seat = self.token("b").seat
        self.db.execute("UPDATE seats SET last_seen=1,deaf_since=1 WHERE id=?", (seat,))
        waits.duties(self.host.store, 120)
        self.assertEqual(waits.health(self.db, seat, 120), "gone")
        receipt = self.run_as("a", "inbox", "ask", alias, "please answer")
        self.assertIn(alias + " (auto-retired) · not woken · no thread to wake", receipt)
        self.assertEqual(receipt.count(alias), 1)
        self.db.execute("UPDATE obligations SET opened=1")
        for _ in range(2):
            waits.duties(self.host.store, 120)
        self.assertEqual(self.run_as("a", "inbox").count(alias + " · open work, no waiter"), 1)
        self.people["b"] = replace(self.people["b"], process=claims.identity())
        self.assertIn("please answer", self.run_as("b", "inbox"))

    def test_reused_pid_proven_before_reading_private_namespace(self):
        sender = claims.identity()
        namespace = sender.split("/")[1]
        with patch("os.readlink", side_effect=[namespace, PermissionError]) as link:
            self.assertTrue(claims.gone(sender.rsplit("/", 1)[0] + "/0"))
            link.assert_called_once_with("/proc/self/ns/pid")
        with patch("os.readlink", side_effect=[namespace, PermissionError]):
            self.assertFalse(claims.gone(sender))

    def test_auto_retire_leaves_memberships_and_resume_sees_current_directives(self):
        events = []
        self.host.store.history = type("Capture", (), {"offer": events.extend})()
        self.run_as("a", "seat", "start", "director")
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1", thread="")
        self.run_as("b", "seat", "start", "owner", "--lane", "x")
        self.run_as("b", "seat", "start", "owner", "--board", "second")
        old = self.token("b")
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (old.seat,))
        waits.duties(self.host.store, 120, foreground=True)
        self.assertEqual(events[-1]["type"], "seat.auto_retired")
        self.assertFalse(self.row("SELECT 1 FROM members WHERE seat=?", old.seat))
        self.assertIn("auto-retired", self.run_as("a", "seat", "list", "--verbose"))
        ref = self.run_as("a", "board", "pause", "lane:x", "FREEZE").split()[0]
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE seat=?", old.seat))
        self.people["c"] = replace(self.people["b"], process=claims.identity())
        page = self.run_as("c", "inbox")
        self.assertIn("CONTROL " + ref, page)
        self.assertNotIn("Duplicate", page)
        self.assertEqual(events[-1]["type"], "seat.resumed")
        current = self.token("c")
        self.assertEqual(current.seat, old.seat)
        self.assertIsNone(current.check(self.db)["auto_memberships"])
        self.assertEqual(
            {tuple(r) for r in self.db.execute("SELECT board,lane FROM members WHERE seat=?", (old.seat,))},
            {("main", "x"), ("second", "")},
        )
        with self.assertRaisesRegex(Failure, "FENCED"):
            old.check(self.db)

    def test_idle_duty_respects_every_dependency(self):
        for i in range(6):
            self.people[i] = replace(
                self.people["a"], process="old/ns/1/1", native=str(i)
            )
            self.run_as(i, "seat", "start", "owner")
        self.run_as(0, "inbox", "follow", "pr:1", "--until", "green")
        self.posting("a", "send", self.alias(1), "unread")
        self.db.execute(
            "INSERT INTO waits VALUES(?,?,1,'live',?,?,?)",
            (self.token(2).seat, self.token(2).execution, claims.identity(), claims.BOOT, time.monotonic() + 60),
        )
        prior = self.token(3)
        self.db.execute(
            "INSERT INTO attempts(operation,number,status,execution,boot) VALUES('pr',1,'uncertain',?,?)",
            (prior.execution, claims.BOOT),
        )
        self.people[3] = replace(self.people[3], process="old/ns/2/1")
        self.run_as(3, "inbox")
        self.assertNotEqual(self.token(3).execution, prior.execution)
        self.db.execute(
            "INSERT INTO outbox(id,seat,status,kind) VALUES('queued',?,'pending','pr.comment'),('sent',?,'started','pr.comment')",
            (self.token(4).seat, self.token(5).seat),
        )
        self.db.execute("UPDATE outbox SET stop='expired' WHERE id='sent'")
        self.db.execute(
            "INSERT INTO attempts(operation,number,status,boot) VALUES('sent',1,'started',?)",
            (claims.BOOT,),
        )
        self.db.execute("UPDATE seats SET last_seen=1")
        waits.duties(self.host.store, 120)
        self.assertFalse(self.row("SELECT 1 FROM seats WHERE retired IS NOT NULL"))
        self.db.executescript("""
            DELETE FROM subscriptions;
            UPDATE obligations SET closed='ack';
            UPDATE waits SET deadline=0;
            UPDATE attempts SET status='resolved';
            UPDATE outbox SET status='confirmed';
            UPDATE maintenance SET probe_due=0;
            UPDATE seats SET probed=0;
        """)
        waits.duties(self.host.store, 120)
        self.assertEqual(self.row("SELECT count(*) FROM seats WHERE retired IS NOT NULL")[0], 6)

    def test_explicit_retirement_fences_new_process_on_same_route(self):
        for p in "bc":
            self.people[p] = replace(self.people[p], process="old/ns/1/1")
            alias = self.run_as(p, "seat", "start", "owner").split()[0]
            if p == "b":
                self.run_as(p, "seat", "retire")
            else:
                self.db.execute("UPDATE seats SET last_seen=1 WHERE alias=?", (alias,))
                waits.duties(self.host.store, 120)
                self.assertIn("auto-retired", self.run_as("a", "seat", "list", "--verbose"))
                self.run_as("a", "seat", "retire", alias)
            self.people[p] = replace(self.people[p], process=claims.identity())
            with self.assertRaisesRegex(Failure, "FENCED"):
                self.run_as(p, "inbox")
            self.assertNotEqual(alias, self.run_as(p, "seat", "start", "owner").split()[0])

    def test_inconclusive_process_evidence_keeps_duplicate_warning(self):
        for p, old in (
            ("a", replace(self.people["a"], machine="other", process="old/ns/1/1")),
            ("b", replace(self.people["b"], process=claims.BOOT + "/unknown/1/1")),
        ):
            self.host.dispatch(("seat", "start", "owner"), instance=old)
            self.assertIn("Duplicate instance", self.run_as(p, "inbox"))

    def test_t3_child_rereview_in_new_process_resumes_reviewer_seat(self):
        # An owner resumed a T3 child reviewer for re-review.
        # The new process got a role-less seat and approved with role None.
        for thread in ("", "t3-child"):
            with self.subTest(thread=thread):
                self.run_as("a", "seat", "start", "owner")
                owner = self.token("a").seat
                with subprocess.Popen(["sleep", "30"]) as process:
                    first = Instance(
                        self.layers["machine_id"],
                        claims.identity(process.pid),
                        "native-" + thread,
                        thread,
                        child=True,
                        thread_provider="example" if thread else "",
                    )
                    alias = self.host.dispatch(
                        ("seat", "start", "reviewer", "--return-to", self.alias("a")),
                        instance=first,
                    )[0].split()[0]
                    self.host.dispatch(
                        ("pr", "request-changes", "12", "--body", "fix"), instance=first
                    )
                    process.terminate()
                seats_before = self.row("SELECT count(*) FROM seats")[0]
                again = replace(first, process=claims.identity())
                self.host.dispatch(("pr", "approve", "12"), instance=again)
                token = seats.previous(self.db, again)
                row = token.check(self.db)
                self.assertEqual(
                    (row["alias"], row["role"], row["parent"]), (alias, "reviewer", owner)
                )
                self.assertEqual(self.row("SELECT count(*) FROM seats")[0], seats_before)
                self.assertEqual(
                    self.row(
                        "SELECT actor FROM workflow WHERE category='review' ORDER BY at DESC,rowid DESC"
                    )[0],
                    row["id"],
                )
                self.assertNotIn("Duplicate instance", self.run_as("a", "inbox"))
                self.run_as("a", "seat", "retire")
                self.people["a"] = replace(self.people["a"], native="a-" + thread + "2")

    def test_child_resume_uses_role_account_on_first_write(self):
        self.layers["project"]["account"] = "author"
        self.layers["runtime"]["roles"]["reviewer"] = {"account": "reader"}
        self.run_as("a", "seat", "start", "owner")
        old = replace(self.people["b"], process="old/ns/1/1", child=True)
        self.host.dispatch(("seat", "start", "reviewer", "--return-to", self.alias("a")), instance=old)
        result = self.run_as("b", "pr", "approve", "12")
        intent = self.row("SELECT intent FROM attempts WHERE operation=?", result["attempt"])[0]
        self.assertEqual(json.loads(intent)["account"], "reader")
        self.assertEqual(self.token("b"), seats.previous(self.db, replace(self.people["b"], child=True)))
        self.assertEqual(self.row("SELECT count(*) FROM seats")[0], 2)

    def test_retention_retires_gone_member(self):
        from aos.core import retention

        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        for p in "ab":
            self.run_as(p, "seat", "start", "owner")
        self.db.execute("UPDATE seats SET last_seen=0")
        for _ in range(2):
            self.host.store.write(lambda tx: retention.retire(tx, time.time(), 1, 1))
        with self.assertRaisesRegex(Failure, "FENCED"):
            self.token("b")
        self.assertEqual(self.row("SELECT seat FROM members")[0], self.token("a").seat)

    def test_parentless_duplicate_guidance_and_gap(self):
        self.run_as("a", "seat", "start", "director")
        alias = self.alias("a")
        self.people["b"] = replace(
            self.people["a"], process=claims.identity(os.getppid())
        )
        self.run_as("b", "seat", "list")
        self.token("a").check(self.db)
        self.run_as("b", "inbox", "follow", "pr:13", "--until", "merged")
        with self.assertRaisesRegex(Failure, "FENCED") as error:
            self.run_as("a", "inbox")
        self.assertIn("tell the user", error.exception.details["message"])
        self.assertIn("aos seat takeover " + alias, self.run_as("b", "inbox"))
        self.assertNotIn("GAP ", self.run_as("b", "inbox"))

    def test_directive_page_counts_only_current_recipients(self):
        from aos.core import router

        self.run_as("a", "seat", "start", "director")
        self.db.executescript("""
            WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<5000)
            INSERT INTO seats(id,retired) SELECT 'retired'||i,1 FROM n;
        """)
        self.run_as("b", "seat", "start", "owner")
        self.run_as("c", "seat", "start", "owner", "--board", "second")
        self.run_as("b", "inbox", "follow", "issue:1", "--until", "closed")
        with patch.object(
            router, "directive_page", wraps=router.directive_page
        ) as deliver:
            ref = self.run_as("a", "board", "pause", "FREEZE").split()[0]
        self.assertEqual(deliver.call_count, 1)
        self.assertIn(ref, self.run_as("b", "inbox"))
        self.assertNotIn(ref, self.run_as("c", "inbox"))
        self.run_as("b", "seat", "retire")
        self.run_as("a", "board", "resume", ref)
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE closed IS NULL"))
        self.assertFalse(self.row("SELECT 1 FROM directive_pages"))

    def test_directive_pages_survive_interruption_and_skip_children(self):
        from aos.core import router

        self.run_as("a", "seat", "start", "director")
        parent = self.alias("a")
        for i in range(300):
            self.people[i] = replace(self.people["b"], native=str(i), thread=str(i), thread_provider="example")
            self.run_as(i, "seat", "start", "reviewer", "--return-to", parent)
        self.assertEqual(self.row("SELECT count(*) FROM members")[0], 1)
        self.db.executescript("""
            BEGIN;
            WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<300)
            INSERT INTO seats(id,alias,role,last_seen) SELECT 'member'||i,'@member-'||i,'coordinator',unixepoch() FROM n;
            INSERT INTO memberships SELECT id,'main','' FROM seats WHERE id LIKE 'member%';
            COMMIT;
        """)
        with patch.object(router, "directive_page", side_effect=Failure("BUDGET")):
            ref = self.run_as("a", "board", "pause", "FREEZE").split()[0]
        self.assertTrue(self.row("SELECT 1 FROM active_directives WHERE kind='pause'"))
        self.assertTrue(self.row("SELECT 1 FROM directive_pages"))
        router.deliver_directives(self.host.store, pages=32)
        self.assertFalse(self.row("SELECT 1 FROM directive_pages"))
        self.assertEqual(self.row("SELECT count(*) FROM obligations")[0], 300)
        self.assertFalse(
            self.row("SELECT 1 FROM obligations WHERE seat NOT LIKE 'member%'")
        )
        self.run_as("a", "board", "resume", ref)
        self.run_as("a", "board", "drain", "FINISH")
        self.assertEqual(
            self.row("SELECT count(*) FROM obligations WHERE closed IS NULL")[0], 600
        )
        self.assertFalse(self.row("SELECT 1 FROM active_directives WHERE kind='pause'"))

    def test_assignment_controls_apply_before_claim_and_in_seat_views(self):
        self.run_as("a", "seat", "start", "director")
        key = self.run_as(
            "a", "board", "assign", "pr:12", "--role", "owner", "--lane", "x"
        ).split()[2]
        claim = ("seat", "start", "owner", "--assignment", key)
        for target in ("board:main", "lane:x"):
            ref = self.run_as("a", "board", "pause", target, "FREEZE").split()[0]
            with self.assertRaisesRegex(Failure, "PAUSED") as error:
                self.run_as("b", *claim)
            self.assertIn("FREEZE", error.exception.details["message"])
            self.assertEqual(self.row("SELECT status FROM assignments")[0], "pending")
            if target == "board:main":
                self.run_as("a", "board", "resume", ref)
        drain = self.run_as("a", "board", "drain", "FINISH").split()[0]
        page = self.run_as("b", *claim, override=True)
        self.assertIn("CONTROL " + ref, page)
        self.assertIn("CONTROL " + drain, page)
        for args in (("seat", "list"), ("report", self.alias("b"))):
            text = self.run_as("a", *args)
            self.assertIn("paused=" + ref, text)
            self.assertIn("drained=" + drain, text)
        self.run_as("a", "board", "resume", ref)
        self.assertNotIn("paused=", self.run_as("a", "seat", "list"))

    def test_plan_and_decision_skip_dormant_finished_and_retired_members(self):
        self.people["b"] = replace(self.people["b"], thread="finished", thread_provider="example")
        self.run_as("a", "seat", "start", "director")
        for p in "bcd":
            self.run_as(p, "seat", "start", "owner")
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "owner").split()[2]
        self.run_as("b", "seat", "start", "owner", "--assignment", key)
        self.run_as("b", "board", "complete", key)
        finished, retired = self.token("b").seat, self.token("c").seat
        self.db.execute("UPDATE threads SET availability='dormant' WHERE seat=?", (finished,))
        self.run_as("c", "seat", "retire")
        # Even a leftover membership must not admit a retired seat.
        self.db.execute("INSERT INTO memberships VALUES(?, 'main', '')", (retired,))
        plan = self.run_as("a", "board", "plan", "BUILD").split()[0]
        q = self.posting("d", "ask", "board:main", "Merge?")
        self.run_as("a", "board", "decide", "YES", "--answers", q)
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE seat IN (?,?)", finished, retired))
        self.assertEqual(self.row("SELECT count(*) FROM obligations WHERE seat=?", self.token("d").seat)[0], 2)
        self.run_as("b", "inbox", "follow", "issue:7", "--until", "closed")
        self.run_as("a", "board", "plan", "NEXT", "--revise", plan)
        self.assertIn("plan NEXT", self.run_as("b", "inbox"))

    def finished_message_seats(self):
        self.run_as("a", "seat", "start", "director")
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "owner").split()[2]
        for p, role in (("b", "owner"), ("c", "reviewer")):
            self.people[p] = replace(self.people[p], thread=p, thread_provider="example")
            self.run_as(p, "seat", "start", role, *(("--assignment", key) if p == "b" else ()))
        self.run_as("b", "board", "complete", key)
        owner, reviewer = self.token("b").seat, self.token("c").seat
        # A delegated review can finish without a board assignment.
        self.db.execute(
            "INSERT INTO workflow(event,actor,kind,category) VALUES('review',?,'pr review','review')",
            (reviewer,),
        )
        return owner, reviewer

    def test_finished_message_recipients(self):
        self.check_finished_message_recipients()

    def test_finished_message_recipients_with_dormant_director(self):
        self.people["a"] = replace(self.people["a"], thread="director", thread_provider="example")
        self.check_finished_message_recipients()

    def check_finished_message_recipients(self):
        owner, reviewer = self.finished_message_seats()
        owner_alias, reviewer_alias = self.alias("b"), self.alias("c")
        self.db.execute("UPDATE threads SET availability='dormant'")
        done = self.posting("b", "send", "board:main", "Landed with " + self.alias("c"))
        self.run_as("a", "ack", done)
        self.db.execute("UPDATE threads SET availability='dormant' WHERE seat=?", (owner,))
        self.posting("a", "reply", done, "Thanks")
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=?", (time.time(),))
        for seat in (reviewer, owner):
            self.host.store.write(lambda tx: waits.supervise(tx, seat, 0))
            self.assertEqual(self.row("SELECT closed FROM obligations WHERE seat=?", seat)[0], "released")
            self.assertTrue(self.host.store.write(lambda tx: waits.retire_idle(tx, seat, time.time())))
        director = self.token("a").seat
        self.assertFalse(waits.pending(self.db, director))
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE closed IS NULL"))
        inbox = self.run_as("a", "inbox")
        self.assertNotIn("STRANDED", inbox)
        self.assertEqual(inbox.count("not acknowledged"), 1)
        self.assertIn(owner_alias + " · Thanks", inbox)
        self.assertIn(reviewer_alias + " · Landed with", inbox)
        self.assertNotIn("not acknowledged", self.run_as("a", "inbox"))
        self.assertNotIn("open work, no waiter", self.run_as("a", "report", "board:main"))

    def test_live_successor_gets_alert_before_dormant_director(self):
        self.people["a"] = replace(self.people["a"], thread="prior", thread_provider="example")
        owner, reviewer = self.finished_message_seats()
        self.run_as("d", "seat", "start", "director")
        self.posting("b", "send", "board:main", "Review " + self.alias("c"))
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=?", (time.time(),))
        self.assertTrue(self.host.store.write(lambda tx: waits.retire_idle(tx, reviewer, time.time())))
        self.assertIn("not acknowledged", self.run_as("d", "inbox"))
        self.assertNotIn("not acknowledged", self.run_as("a", "inbox"))

    def test_live_successor_gets_alert_when_dormant_director_sent_message(self):
        self.people["a"] = replace(self.people["a"], thread="prior", thread_provider="example")
        _, reviewer = self.finished_message_seats()
        self.posting("a", "send", "board:main", "Review " + self.alias("c"))
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=?", (time.time(),))
        self.run_as("d", "seat", "start", "director")
        self.assertTrue(self.host.store.write(lambda tx: waits.retire_idle(tx, reviewer, time.time())))
        self.assertIn("not acknowledged", self.run_as("d", "inbox"))
        self.assertNotIn("not acknowledged", self.run_as("a", "inbox"))

    def test_live_director_gets_alert_before_dormant_coordinator(self):
        owner, reviewer = self.finished_message_seats()
        self.people["d"] = replace(self.people["d"], thread="lane", thread_provider="example")
        self.run_as("d", "seat", "start", "coordinator", "--lane", "x")
        self.posting("b", "send", "lane:x", "Review " + self.alias("c"))
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=?", (time.time(),))
        self.assertTrue(self.host.store.write(lambda tx: waits.retire_idle(tx, reviewer, time.time())))
        self.assertIn("not acknowledged", self.run_as("a", "inbox"))
        self.assertNotIn("not acknowledged", self.run_as("d", "inbox"))

    def test_unread_mention_waits_for_a_notification_recipient(self):
        owner, reviewer = self.finished_message_seats()
        self.run_as("a", "seat", "retire")
        self.posting("b", "send", "board:main", "Review " + self.alias("c"))
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=?", (time.time(),))
        self.assertFalse(self.host.store.write(lambda tx: waits.retire_idle(tx, reviewer, time.time())))
        self.assertIsNone(self.row("SELECT closed FROM obligations WHERE seat=?", reviewer)[0])
        self.run_as("d", "seat", "start", "director")
        self.assertTrue(self.host.store.write(lambda tx: waits.retire_idle(tx, reviewer, time.time())))
        self.assertIn("not acknowledged", self.run_as("d", "inbox"))
        self.assertFalse(self.row("SELECT 1 FROM news WHERE seat=?", owner))

    def test_finished_message_delivery_and_questions(self):
        owner, reviewer = self.finished_message_seats()
        done = self.posting("b", "send", "board:main", "Landed")
        self.db.execute("UPDATE threads SET availability='missing' WHERE seat=?", (reviewer,))
        self.db.execute("UPDATE threads SET availability='archived' WHERE seat=?", (owner,))
        self.posting("a", "send", "board:main", "Thanks " + self.alias("c"))
        self.posting("a", "reply", done, "Thanks again")
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE seat IN (?,?) AND closed IS NULL", owner, reviewer))

        self.db.execute("UPDATE threads SET availability='working'")
        self.posting("a", "send", "board:main", "Thanks " + self.alias("c"))
        update = self.posting("a", "reply", done, "Update")
        self.assertEqual(self.row("SELECT count(*) FROM obligations WHERE seat=? AND closed IS NULL", reviewer)[0], 1)
        self.assertEqual(self.row("SELECT count(*) FROM obligations WHERE seat=? AND closed IS NULL", owner)[0], 1)

        self.run_as("b", "ack", update)
        self.assertIn("Thanks", self.run_as("c", "inbox"))
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=?", (time.time(),))
        self.host.store.write(lambda tx: waits.supervise(tx, reviewer, 0))
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE seat=? AND closed IS NULL", reviewer))
        self.posting("a", "ask", "board:main", "Confirm " + self.alias("b"))
        self.assertTrue(self.row("SELECT needs_response FROM obligations WHERE seat=? AND closed IS NULL", owner)[0])
        self.posting("a", "reply", done, "Still needed")
        self.assertEqual(self.row("SELECT count(*) FROM obligations WHERE seat=? AND closed IS NULL", owner)[0], 2)

    def test_lead_answer_ends_the_reply_duty_of_others(self):
        self.run_as("a", "seat", "start", "director")
        for name in ("b", "c", "d"):
            self.run_as(name, "seat", "start", "reviewer")
        names = self.alias("b") + " " + self.alias("c")
        state = "SELECT needs_response,closed FROM obligations o JOIN messages m ON m.id=o.subject WHERE m.number=? AND o.seat=?"
        duty = lambda ref, name: tuple(self.row(state, int(ref[1:]), self.token(name).seat))

        question = self.posting("d", "ask", "board:main", "May " + names + " rehearse it?")
        self.run_as("b", "ack", question)
        self.assertEqual(duty(question, "b"), (1, None))
        self.posting("c", "reply", question, "I can")
        # A named seat does not answer for the lead.
        self.assertEqual([duty(question, name) for name in "ab"], [(1, None)] * 2)
        self.posting("a", "reply", question, "Yes")
        self.assertEqual([duty(question, name) for name in "ab"], [(1, "answered"), (0, "answered")])

        question = self.posting("d", "ask", "board:main", "Later, " + self.alias("b") + "?")
        self.posting("a", "reply", question, "No")
        self.assertEqual(duty(question, "b"), (0, None))
        self.assertIn("Later", self.run_as("b", "inbox"))
        self.run_as("b", "ack", question)
        self.assertEqual(duty(question, "b"), (0, "ack"))

    def test_new_owner_still_owes_an_answer_on_a_pr(self):
        self.run_as("a", "seat", "start", "director")
        self.run_as("b", "seat", "start", "owner")
        self.run_as("d", "seat", "start", "reviewer")
        key = self.run_as("a", "board", "assign", "pr:8", "--role", "owner").split()[2]
        self.posting("d", "ask", "pr:8", "Ready, " + self.alias("b") + "?", "--local")
        question = "m" + str(self.row("SELECT max(number) FROM messages")[0])
        self.posting("b", "reply", question, "Not yet", "--local")
        self.run_as("b", "seat", "start", "owner", "--assignment", key)
        copy = "SELECT needs_response,closed FROM obligations o JOIN messages m ON m.id=o.subject WHERE m.number=? AND o.seat=?"
        self.assertEqual(tuple(self.row(copy, int(question[1:]), self.token("b").seat)), (1, None))

    def test_answered_lane_question_wakes_and_transfers_no_duty(self):
        self.run_as("a", "seat", "start", "director")
        self.run_as("d", "seat", "start", "reviewer")
        key = self.run_as("a", "board", "assign", "lane:x", "--role", "coordinator").split()[2]
        self.run_as("b", "seat", "start", "coordinator", "--assignment", key)
        self.run_as("c", "seat", "start", "coordinator")
        copy = "SELECT needs_response,urgent,closed FROM obligations o JOIN messages m ON m.id=o.subject WHERE m.number=? AND o.seat=?"
        first = self.posting("d", "ask", "lane:x", "Which head?")
        self.posting("b", "reply", first, "The last one")
        self.assertEqual(tuple(self.row(copy, int(first[1:]), self.token("c").seat)), (0, 0, None))
        self.assertIsNone(waits.unread(self.db, self.token("c").seat))

        second = self.posting("d", "ask", "lane:x", "Which base?")
        self.posting("c", "reply", second, "The default")
        self.run_as("b", "board", "release", key)
        self.run_as("c", "seat", "start", "coordinator", "--assignment", key)
        self.assertEqual(tuple(self.row(copy, int(second[1:]), self.token("c").seat)), (1, 1, "answered"))

    def test_pr_answer_keeps_the_reply_duty_of_named_seats(self):
        self.run_as("a", "seat", "start", "owner")
        self.run_as("a", "pr", "claim", "8")
        for name in ("b", "c", "d"):
            self.run_as(name, "seat", "start", "reviewer")
        self.posting("d", "ask", "pr:8", "Ready, " + self.alias("b") + " and " + self.alias("c") + "?", "--local")
        question = "m" + str(self.row("SELECT max(number) FROM messages")[0])
        self.posting("a", "reply", question, "Yes", "--local")
        self.posting("b", "reply", question, "Yes", "--local")
        self.assertEqual(
            self.row("SELECT needs_response,closed FROM obligations WHERE seat=? AND needs_response", self.token("c").seat)[:],
            (1, None),
        )

    def test_unread_board_decision_does_not_block_finished_owner_retirement(self):
        self.people["b"] = replace(self.people["b"], thread="two", thread_provider="example")
        self.run_as("a", "seat", "start", "director")
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "owner", "--lane", "two").split()[2]
        self.run_as("b", "seat", "start", "owner", "--assignment", key)
        self.run_as("c", "seat", "start", "owner", "--lane", "three")
        question = self.posting("c", "ask", "board:main", "Ship?")
        self.run_as("a", "board", "decide", "YES", "--answers", question)
        seat = self.token("b").seat
        alias = self.alias("b")
        self.assertTrue(self.row("SELECT 1 FROM obligations WHERE seat=? AND closed IS NULL", seat))
        self.run_as("b", "board", "complete", key)
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=?", (time.time(),))
        self.host.store.write(lambda tx: waits.supervise(tx, seat, 0))
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE seat=? AND closed IS NULL", seat))
        self.assertTrue(self.host.store.write(lambda tx: waits.retire_idle(tx, seat, time.time())))
        self.assertNotIn("open work, no waiter", self.run_as("a", "report", alias))
        self.assertIn("decide YES", self.run_as("c", "inbox"))

    def test_retiring_finished_owner_closes_unread_plan(self):
        self.run_as("a", "seat", "start", "director")
        self.run_as("b", "seat", "start", "owner")
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "owner").split()[2]
        self.run_as("b", "seat", "start", "owner", "--assignment", key)
        self.run_as("b", "board", "complete", key)
        seat = self.token("b").seat
        self.run_as("a", "board", "plan", "NEXT")
        self.assertTrue(self.row("SELECT 1 FROM obligations WHERE seat=? AND closed IS NULL", seat))
        self.run_as("b", "seat", "retire")
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE seat=? AND closed IS NULL", seat))

    def test_departed_director_hands_off_only_broadcasts(self):
        self.people["b"] = replace(self.people["b"], thread="prior", thread_provider="example")
        self.run_as("b", "seat", "start", "director")
        self.run_as("a", "seat", "start", "director")
        seat = self.token("b").seat
        self.run_as("a", "board", "defer", "issue:8", "EARLY")
        self.assertTrue(self.row("SELECT 1 FROM obligations WHERE seat=?", seat))
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=?", (time.time(),))
        self.run_as("a", "board", "plan", "NEXT")
        self.run_as("a", "board", "defer", "issue:7", "WAIT")
        question = self.posting("c", "ask", "board:main", "Ship?")
        self.run_as("a", "board", "decide", "YES", "--answers", question)
        self.assertEqual(self.row("SELECT count(*) FROM obligations WHERE seat=? AND closed IS NULL", seat)[0], 1)
        self.host.store.write(lambda tx: waits.supervise(tx, seat, 0))
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE seat=? AND closed IS NULL", seat))
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertTrue(self.host.store.write(lambda tx: waits.retire_idle(tx, seat, time.time())))

    def test_departed_director_releases_scope_copy_and_retires(self):
        events = []
        self.host.store.history = type("Capture", (), {"offer": events.extend})()
        self.people["b"] = replace(self.people["b"], thread="prior", thread_provider="example")
        self.run_as("b", "seat", "start", "director")
        self.run_as("a", "seat", "start", "director")
        self.run_as("c", "seat", "start", "owner")
        seat = self.token("b").seat
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=?", (time.time(),))
        self.posting("c", "send", "board:main", "Landed")
        self.host.store.write(lambda tx: waits.supervise(tx, seat, 0))
        opened, closed = self.row("SELECT event,closed FROM obligations WHERE seat=?", seat)
        self.assertEqual(closed, "released")
        event, = [e for e in events if e["type"] == "inbox.closed"]
        self.assertEqual((event["cause"], event["data"]["reason"]), (opened, "released"))
        self.assertTrue(self.host.store.write(lambda tx: waits.retire_idle(tx, seat, time.time())))
        inbox = self.run_as("a", "inbox")
        self.assertIn("Landed", inbox)
        self.assertNotIn("STRANDED", inbox)

    def test_departed_director_releases_board_reply_silently(self):
        self.people["b"] = replace(self.people["b"], thread="prior", thread_provider="example")
        self.run_as("b", "seat", "start", "director")
        self.run_as("a", "seat", "start", "director")
        self.run_as("c", "seat", "start", "owner")
        seat = self.token("b").seat
        post = self.posting("b", "send", "board:main", "Heads up")
        self.db.execute("UPDATE threads SET availability='dormant'")
        self.posting("c", "reply", post, "Thanks")
        reasons = self.db.execute(
            "SELECT reason FROM obligations JOIN obligation_reasons USING(event) WHERE seat=?", (seat,)
        )
        self.assertEqual({r[0] for r in reasons}, {"reply", "scope"})
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=?", (time.time(),))
        self.host.store.write(lambda tx: waits.supervise(tx, seat, 0))
        self.assertEqual(self.row("SELECT closed FROM obligations WHERE seat=?", seat)[0], "released")
        self.assertNotIn("not acknowledged", self.run_as("c", "inbox"))
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertTrue(self.host.store.write(lambda tx: waits.retire_idle(tx, seat, time.time())))

    def test_departed_director_with_question_is_still_required(self):
        self.people["b"] = replace(self.people["b"], thread="prior", thread_provider="example")
        self.run_as("b", "seat", "start", "director")
        self.run_as("a", "seat", "start", "director")
        seat = self.token("b").seat
        self.db.execute("UPDATE threads SET availability='dormant'")
        self.posting("a", "ask", self.alias("b"), "Confirm?")
        self.run_as("a", "board", "plan", "NEXT")
        self.host.store.write(lambda tx: waits.supervise(tx, seat, 0))
        self.assertEqual(self.row("SELECT count(*) FROM obligations WHERE seat=? AND closed IS NULL", seat)[0], 2)
        self.assertIn("STRANDED " + self.alias("b"), self.run_as("a", "inbox"))

    def test_finished_listener_receives_plan_despite_dormant_sample(self):
        self.people["b"] = replace(self.people["b"], thread="listener", thread_provider="example")
        self.run_as("a", "seat", "start", "director")
        self.run_as("b", "seat", "start", "owner")
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "owner").split()[2]
        self.run_as("b", "seat", "start", "owner", "--assignment", key)
        self.run_as("b", "board", "complete", key)
        waiter = self.arm("b", "--timeout", "5", "--batch-window", "0")
        self.db.execute("UPDATE threads SET availability='dormant' WHERE seat=?", (self.token("b").seat,))
        ref = self.run_as("a", "board", "plan", "NEXT").split()[0]
        self.assertIn(ref, waiter.result(timeout=8))

    def start_operator(self):
        self.layers["runtime"]["roles"]["operator"] = {}
        host = Host(self.layers)
        self.addCleanup(self.close, host)
        return host.dispatch(("seat", "start", "operator"), instance=self.people["b"])[0].split()[0]

    def test_operator_receives_decision_answering_own_question(self):
        self.start_operator()
        self.run_as("a", "seat", "start", "director")
        question = self.posting("b", "ask", "board:main", "Ship?")
        ref = self.run_as("a", "board", "decide", "YES", "--answers", question).split()[0]
        self.assertIn("OPEN " + ref, self.run_as("b", "inbox"))

    def test_operator_pause_needs_no_plan_or_decision_ack(self):
        alias = self.start_operator()
        pause = self.run_as("b", "board", "pause", "lane:main/x", "FREEZE").split()[0]
        self.run_as("a", "seat", "start", "director")
        self.run_as("a", "board", "plan", "BUILD")
        q = self.posting("a", "ask", "board:main", "Merge?")
        self.run_as("a", "board", "decide", "YES", "--answers", q)
        seat = self.token("b").seat
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE seat=?", seat))
        self.assertIn(pause, self.run_as("a", "report", "board:main"))
        self.assertNotIn("open work, no waiter", self.run_as("a", "report", alias))
        self.posting("a", "ask", alias, "Lift pause?")
        self.assertIn("open work, no waiter", self.run_as("a", "report", alias))

    def test_decision_requires_revision_and_wake_names_question(self):
        self.run_as("a", "seat", "start", "director")
        self.run_as("b", "seat", "start", "owner")
        q = self.posting("b", "ask", "board:main", "Merge?")
        ref = self.run_as("a", "board", "decide", "YES", "--answers", q).split()[0]
        with self.assertRaisesRegex(Failure, "CONFLICT") as error:
            self.run_as("a", "board", "decide", "NO", "--answers", q)
        self.assertIn("--revise " + ref, error.exception.details["message"])
        self.run_as("a", "board", "decide", "NO", "--revise", ref)
        page = self.run_as("b", "inbox")
        self.assertIn("decide NO · answers " + q + "@1", page)
        self.assertNotIn("decide YES", page)
        self.assertEqual(
            self.row("SELECT count(*) FROM active_directives WHERE answer IS NOT NULL")[
                0
            ],
            1,
        )

    def test_execution_on_history_events(self):
        events = []
        self.host.store.history = type("Capture", (), {"offer": events.extend})()
        self.run_as("a", "seat", "start", "owner")
        first = self.token("a").execution
        self.run_as("b", "seat", "takeover", self.alias("a"))
        second = self.token("b").execution
        self.assertNotEqual(first, second)
        self.run_as("b", "pr", "ready", "12")
        self.run_as("b", "seat", "retire")
        self.assertEqual([e["type"] for e in events[:2]], ["seat.started", "seat.configured"])
        self.assertEqual({e["execution"] for e in events[:2]}, {first})
        self.assertIn("workflow.recorded", {e["type"] for e in events})
        self.assertEqual({e["execution"] for e in events[2:]}, {second})

    def test_unbound_thread_reads_and_previews_leave_no_identity(self):
        self.people["a"] = replace(self.people["a"], thread="operator", thread_provider="t3")
        for words in (("config",), ("events", "status"), ("events", "log"),
                      ("events", "read"), ("report", "board:main"),
                      ("seat", "list"), ("inbox", "read")):
            self.run_as("a", *words)
        for words in (("inbox",), ("inbox", "list")):
            self.assertIn("No seat bound", self.run_as("a", *words))
        self.run_as("a", "seat", "start", "owner", dry_run=True)
        for table in ("seats", "executions", "threads"):
            self.assertFalse(self.row(f"SELECT 1 FROM {table}"))

    def test_first_calls_and_upgrade(self):
        gate = Barrier(5)
        futures = [
            self.pool.submit(self.concurrent, "a", "inbox", "follow", "pr:1", "--until", "merged", barrier=gate)
            for i in range(5)
        ]
        for future in futures:
            future.result()
        self.assertEqual(self.row("SELECT count(*) FROM seats")[0], 1)
        old = self.token("a")
        self.posting("b", "send", self.alias("a"), "hi")
        for _ in range(2):
            text = self.run_as("a", "seat", "start", "owner")
            self.assertIn("@owner-1", text)
            self.assertIn("owner protocol", text)
            self.assertIn("hi", text)
            self.assertTrue(
                text.endswith(
                    "after compaction or restart run `aos seat start owner` again"
                )
            )
            self.assertEqual(self.token("a"), old)
        self.assertIn("owner protocol", self.run_as("a", "seat", "protocol"))
        self.assertEqual(self.row("SELECT count(*) FROM executions")[0], 2)
        self.assertIn("owner", self.run_as("a", "seat", "list"))

    def test_shell_ci_and_ancestry(self):
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("CLAUDE_", "CODEX_", "T3CODE_"))
        }
        for i in range(2):
            output = subprocess.check_output(
                [LAUNCHER, "seat", "start", "owner"],
                cwd=self.cwd,
                env=env | {"AOS_AGENT": str(i)},
                text=True,
            )
            self.assertIn("@owner-1", output)
        harness = Harness(None, "fake", "harness")
        with patch.dict(
            os.environ, CLAUDE_PID=str(os.getppid()), CLAUDE_CODE_SESSION_ID="native"
        ):
            self.assertEqual(
                harness.identify("dev").process, claims.identity(os.getppid())
            )
        with patch.dict(os.environ, CLAUDE_PID="99999999"):
            self.assertNotIn("/99999999/", harness.identify("dev").process)

    def test_pending_scope_mail_reaches_claimant_after_restart(self):
        self.run_as("a", "seat", "start", "director")
        args = ("board", "assign", "issue:7", "pr:8", "--role", "owner")
        key = self.run_as("a", *args).split()[2]
        claim = ("seat", "start", "owner", "--assignment", key)
        receipt = self.run_as("a", "inbox", "ask", "pr:8", "first?", "--local")
        self.assertIn(f"pending {key} will receive it on claim", receipt)
        self.assertIn("first?", self.run_as("b", *claim))
        self.run_as("a", *args, "--from", self.alias("b"))
        self.run_as("c", "inbox", "follow", "issue:7", "--until", "closed")
        ref = self.posting("a", "ask", "issue:7", "second?", "--local")
        opened = self.row(
            "SELECT opened FROM obligations WHERE seat=?", self.token("c").seat
        )[0]
        self.run_as("c", "ack", ref)
        self.posting("a", "send", "pr:8", "expired", "--local")
        self.db.execute("UPDATE mail SET expires=0 WHERE title='expired'")
        page = self.concurrent("c", *claim)
        self.assertIn("first?", page)
        self.assertIn("second?", page)
        self.assertEqual(page.count("reply required"), 2)
        self.assertNotIn("expired", page)
        self.assertFalse(self.row("SELECT * FROM pending_mail"))
        self.assertEqual(
            self.row(
                """SELECT o.opened FROM obligations o JOIN mail f USING(subject,rev)
               WHERE o.seat=? AND f.title='second?'""",
                self.token("c").seat,
            )[0],
            opened,
        )
        self.assertEqual(self.run_as("c", *claim).count("second?"), 1)

    def test_two_claims_handoff_and_release(self):
        self.run_as("a", "seat", "start", "director")
        args = ("board", "assign", "issue:7", "--role", "owner")
        key = self.run_as("a", *args).split()[2]
        self.assertNotEqual(key, self.run_as("a", *args).split()[2])
        gate = Barrier(2)
        claim = ("seat", "start", "owner", "--assignment", key)
        trials = {
            p: self.pool.submit(self.concurrent, p, *claim, barrier=gate) for p in "bc"
        }
        for p, f in trials.items():
            try:
                f.result()
                winner = p
            except Failure as e:
                self.assertEqual(e.code, "ALREADY_CLAIMED")
                loser = p
        self.assertTrue(self.alias(loser).startswith("@seat-"))
        self.run_as(winner, *claim)
        self.assertEqual(self.run_as("a", "inbox").count(key + " claimed by"), 1)
        self.assertIn("issue:7", self.run_as("a", "seat", "list"))
        self.posting("a", "ask", "issue:7", "ready?", "--local")
        previous = self.row(
            "SELECT * FROM obligations WHERE seat=?", self.token(winner).seat
        )
        self.run_as("a", *args, "--from", self.alias(winner))
        self.run_as(loser, *claim)
        moved = self.row(
            "SELECT * FROM obligations WHERE seat=?", self.token(loser).seat
        )
        self.assertEqual(
            (moved["opened"], moved["predecessor"]),
            (previous["opened"], previous["event"]),
        )
        self.run_as("d", "seat", "takeover", self.alias(loser))
        self.assertEqual(
            self.row("SELECT claimant FROM assignments WHERE id=?", key)[0],
            self.token("d").seat,
        )
        self.run_as("d", "board", "release", key)
        self.assertEqual(
            self.row("SELECT status FROM assignments WHERE id=?", key)[0], "pending"
        )

    def test_duplicate_and_both_delegations(self):
        self.run_as("a", "seat", "start", "director")
        self.run_as("b", "seat", "start", "owner", "--return-to", self.alias("a"))
        old = self.token("b")
        self.people["c"] = replace(
            self.people["b"], process=claims.identity(os.getppid())
        )
        self.run_as("c", "seat", "start", "owner")
        self.assertEqual(old.seat, self.token("c").seat)
        with self.assertRaisesRegex(Failure, "FENCED"):
            self.run_as("b", "ack", "m1")
        self.run_as("c", "seat", "start", "owner")
        self.assertEqual(self.run_as("a", "inbox").count("Duplicate instance"), 1)
        token = self.token("c")
        for role in ("reviewer", "security-reviewer"):
            with self.assertRaisesRegex(Failure, "USAGE") as caught:
                self.run_as("c", "seat", "start", role, "--delegated")
            self.assertIn("own session", caught.exception.details["message"])
            self.assertIn("Tell your parent", caught.exception.details["next"])
        text = self.run_as("c", "seat", "start", "implementer", "--delegated")
        self.assertIn("implementer protocol", text)
        self.assertIn("share your parent's seat", text)
        self.assertIn("Do not run `aos seat retire`", text)
        self.people["d"] = replace(self.people["c"], child=True, native="new child")
        self.run_as("d", "seat", "start", "reviewer", "--return-to", self.alias("c"))
        self.assertEqual(self.token("c"), token)
        self.assertNotEqual(self.token("d").seat, token.seat)
        self.assertEqual(self.row("SELECT count(*) FROM seats")[0], 3)

    def test_takeover_fences_wait_claim_and_old_token(self):
        self.run_as("a", "seat", "start", "owner")
        assigned, pending = [
            self.run_as("c", "board", "assign", addr, "--role", "owner").split()[2]
            for addr in ("issue:1", "issue:2")
        ]
        self.run_as("a", "seat", "start", "owner", "--assignment", assigned)
        old = self.token("a")
        alias = self.alias("a")
        future = self.arm("a", "--timeout", "15")
        self.run_as("b", "seat", "takeover", alias)
        with self.assertRaisesRegex(Failure, "FENCED"):
            future.result(20)
        for args in [
            ("board", "release", assigned),
            ("seat", "start", "owner", "--assignment", pending),
            ("ack", "m1"),
        ]:
            with self.assertRaisesRegex(Failure, "FENCED") as e:
                self.run_as("a", *args)
            self.assertIn("stop", e.exception.details["message"])
        self.assertEqual(
            self.row("SELECT status FROM assignments WHERE id=?", assigned)[0],
            "claimed",
        )
        self.assertEqual(
            self.row("SELECT status FROM assignments WHERE id=?", pending)[0], "pending"
        )
        self.run_as("a", "seat", "takeover", alias)
        with self.assertRaisesRegex(Failure, "FENCED"):
            old.check(self.db)
        self.assertGreater(self.token("a").generation, old.generation)
        self.run_as("a", "board", "complete", assigned)
        self.run_as("a", "seat", "retire")
        self.assertIsNotNone(
            self.row("SELECT retired FROM seats WHERE alias=?", alias)[0]
        )
        self.assertIn(alias, self.run_as("c", "seat", "takeover", alias))

    def test_wait_history(self):
        self.run_as("a", "seat", "start", "owner")
        token = self.token("a")
        self.posting("b", "send", self.alias("a"), "private message body")
        events = []
        self.host.store.history = type("Capture", (), {"offer": events.extend})()
        self.run_as("a", "inbox", "--wait", "--timeout", "5", "--batch-window", "0")
        self.run_as("a", "inbox", "--wait", "--timeout", "0")
        start, wake, again, timeout = [e for e in events if e["type"].startswith("wait.")]
        for a, b in ((start, wake), (again, timeout)):
            self.assertEqual((a["type"], b["type"]), ("wait.started", "wait.ended"))
            self.assertEqual(a["rev"], b["rev"])
            self.assertGreaterEqual(b["data"]["elapsed"], 0)
            for event in (a, b):
                self.assertEqual(event["seat_id"], token.seat)
                self.assertEqual(event["execution"], token.execution)
                self.assertNotIn("private message body", json.dumps(event))
        self.assertEqual(start["data"], dict(timeout=5, batch_window=0, takeover=False))
        self.assertEqual(wake["data"]["outcome"], "woke")
        self.assertEqual(wake["data"]["wake"], "urgent_obligation")
        self.assertEqual(timeout["data"]["outcome"], "timeout")
        self.assertIsNone(timeout["data"]["wake"])

    def test_wait_history_rollback(self):
        self.run_as("a", "seat", "start", "owner")
        token = self.token("a")
        events = []
        self.host.store.history = type("Capture", (), {"offer": events.extend})()

        def abort(tx):
            waits.arm(tx, token, {}, 5, 0, False, claims.identity())
            raise Failure("FENCED")

        with self.assertRaisesRegex(Failure, "FENCED"):
            self.host.store.write(abort)
        self.assertFalse(events)
        self.assertIsNone(self.row("SELECT 1 FROM waits"))

    def test_wait_history_replacement_and_execution_fence(self):
        self.run_as("a", "seat", "start", "owner")
        token = self.token("a")
        events = []
        self.host.store.history = type("Capture", (), {"offer": events.extend})()
        with patch("aos.host.cli.listen", return_value="armed"):
            self.run_as("a", "inbox", "--wait")
            self.run_as("a", "inbox", "--wait", "--takeover")
        self.run_as("b", "seat", "takeover", self.alias("a"))
        first, replaced, second, fenced = [e for e in events if e["type"].startswith("wait.")]
        self.assertTrue(second["data"]["takeover"])
        self.assertGreater(second["rev"], first["rev"])
        for start, end, outcome in ((first, replaced, "replaced"), (second, fenced, "fenced")):
            self.assertEqual(end["type"], "wait.ended")
            self.assertEqual(end["rev"], start["rev"])
            self.assertEqual(end["seat_id"], token.seat)
            data = dict(end["data"])
            if outcome == "replaced":
                self.assertTrue(data.pop("live"))
            self.assertEqual(data, dict(outcome=outcome, wait_execution=token.execution))

    def test_wait_limits_replacement_and_no_heartbeats(self):
        self.run_as("a", "seat", "start", "owner")
        self.layers["runtime"]["roles"]["owner"] = {
            "min_timeout": 0.04,
            "max_timeout": 15,
            "min_batch": 0,
            "max_batch": 0.1,
        }
        _, warnings = self.host.dispatch(
            ["inbox", "--wait", "--timeout", "0", "--batch-window", "2m"],
            instance=self.people["a"],
        )
        self.assertEqual(len(warnings), 1)
        future = self.arm("a", "--timeout", "15")
        version = self.row("PRAGMA data_version")[0]
        time.sleep(0.06)
        self.assertEqual(self.row("PRAGMA data_version")[0], version)
        with self.assertRaisesRegex(Failure, "ALREADY_WAITING") as e:
            self.run_as("a", "inbox", "--wait")
        self.assertIn(
            "same session: do nothing / other session: --takeover",
            e.exception.details["message"],
        )
        self.run_as("a", "inbox", "--wait", "--takeover", "--timeout", "0")
        with self.assertRaisesRegex(Failure, "FENCED"):
            future.result(20)
        for column, value in [
            ("boot", "old"),
            ("deadline", 0),
            ("process", claims.identity().replace(f"/{os.getpid()}/", "/99999999/")),
        ]:
            self.db.execute(
                "INSERT INTO waits VALUES(?,?,1,'w',?,?,?)",
                (
                    self.token("a").seat,
                    self.token("a").execution,
                    claims.identity(),
                    claims.BOOT,
                    time.monotonic() + 100,
                ),
            )
            self.db.execute("UPDATE waits SET " + column + "=?", (value,))
            self.run_as("a", "inbox", "--wait", "--timeout", "0")

    def test_supervisor_batch_defaults_and_runtime_limits(self):
        roles = self.layers["runtime"]["roles"]
        for p, role in zip("abc", ("director", "coordinator", "owner")):
            self.run_as(p, "seat", "start", role)
            roles[role] = {}

            def window(*args):
                with patch("aos.host.cli.listen", side_effect=lambda store, w, *rest: w.batch):
                    return self.run_as(p, "inbox", "--wait", "--takeover", *args)

            self.assertEqual(window(), 1 if role == "owner" else 30)
            roles[role] = {"max_batch": 5, "min_batch": 2}
            self.assertEqual(window(), 2 if role == "owner" else 5)
            roles[role]["batch_window"] = 4
            self.assertEqual(window(), 4)
            self.assertEqual(window("--batch-window", "0"), 2)

    def test_claim_is_visible_without_waking_and_urgent_bypasses_director_batch(self):
        self.run_as("a", "seat", "start", "director")
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "owner").split()[2]
        seat = self.token("a").seat
        future = self.arm("a", "--timeout", "15")
        self.run_as("b", "seat", "start", "owner", "--assignment", key)
        notice = key + " claimed by " + self.alias("b")
        self.assertFalse(waits.pending(self.db, seat))
        self.assertIn(notice, self.run_as("b", "inbox", "--seat", self.alias("a")))
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE seat=?", seat))
        self.run_as("a", "inbox", "follow", "pr:1", "--until", "merged")
        self.host.store.write(lambda tx: mail.observe(tx, "pr:1", "head", "merged"))
        self.assertEqual(waits.pending(self.db, seat), 1)
        self.assertFalse(future.done())
        self.posting("b", "send", self.alias("a"), "urgent")
        page = future.result(20)
        for text in (notice, "urgent", "NEWS"):
            self.assertIn(text, page)
        self.assertNotIn(notice, self.run_as("a", "inbox"))

    def test_fixed_batch_and_urgent_bypass(self):
        self.run_as("a", "inbox", "follow", "pr:1", "--until", "merged")
        self.posting("b", "send", "pr:1", "one", "--local")
        start = time.monotonic()
        clock = self.enterContext(patch("aos.host.wait.time", wraps=time))
        self.enterContext(patch("aos.core.waits.time", clock))
        clock.monotonic.return_value = start

        def advance(seconds):
            before = clock.monotonic()
            clock.monotonic.return_value += seconds
            if before < start + 0.19 <= clock.monotonic():
                self.concurrent("b", "inbox", "send", "pr:1", "two", "--local")

        clock.sleep.side_effect = advance
        text = self.run_as("a", "inbox", "--wait", "--timeout", "2", "--batch-window", "300ms")
        self.assertAlmostEqual(clock.monotonic() - start, 0.3)
        self.assertIn("one", text)
        self.assertIn("two", text)

        self.posting("b", "send", self.alias("a"), "urgent")
        text = self.run_as("a", "inbox", "--wait", "--timeout", "2", "--batch-window", "1")
        self.assertIn("urgent", text)
        self.assertAlmostEqual(clock.monotonic() - start, 0.3)
        text = self.run_as("a", "inbox", "--wait", "--timeout", "80ms")
        self.assertAlmostEqual(clock.monotonic() - start, 0.38)
        self.assertTrue(text.endswith("This is your full inbox view."))

    def test_dm_privacy_read_only_mentions_and_lost_wake(self):
        self.run_as("a", "seat", "start", "owner")
        self.run_as("c", "seat", "start", "owner")
        key = self.posting("b", "send", self.alias("a"), "private " + self.alias("c"))
        count = self.db.total_changes
        content, warnings = self.host.dispatch(
            ["inbox", "--seat", self.alias("a")], instance=self.people["d"]
        )
        self.assertIn("Read-only view", warnings[0])
        self.assertIn("private", content)
        self.assertEqual(self.db.total_changes, count)
        self.assertIsNone(self.token("d"))
        self.assertNotIn("private", self.run_as("c", "inbox"))
        with self.assertRaisesRegex(Failure, "USAGE"):
            self.run_as("c", "inbox", "read", key)
        self.assertIn("private", self.run_as("a", "inbox", "--wait", "--timeout", "1"))
        self.run_as("a", "seat", "start", "owner")
        self.posting("a", "send", self.alias("b"), "again")
        self.assertEqual(
            self.row("SELECT count(*) FROM topics WHERE left_seat IS NOT NULL")[0], 1
        )
        self.assertEqual(self.row("SELECT count(*) FROM topic_links")[0], 0)
        result = self.run_as("b", "inbox", "send", "pr:1", "public " + self.alias("c"))
        self.assertIn("confirmed", result)
        self.assertIn("public", self.run_as("c", "inbox"))
        with closing(sqlite3.connect(self.host.providers["fake-github"].path)) as db:
            self.assertNotIn(
                self.alias("c").encode(),
                db.execute("SELECT payload FROM posts").fetchone()[0],
            )

    def test_questions_revision_ack_and_expiry(self):
        self.run_as("a", "seat", "start", "owner")
        q = self.posting("b", "ask", self.alias("a"), "proceed?")
        self.run_as("a", "ack", q)
        self.assertIn("reply required", self.run_as("a", "inbox"))
        self.posting("a", "reply", q, "yes")
        self.assertNotIn("proceed", self.run_as("a", "inbox"))
        m = self.posting("b", "send", self.alias("a"), "before")
        n = self.posting("b", "send", self.alias("a"), "other")
        self.posting("b", "edit", m, "after")
        with self.assertRaisesRegex(Failure, "SUPERSEDED") as e:
            self.run_as("a", "ack", m, n)
        self.assertEqual(e.exception.details["current"], [m + "@2"])
        self.assertEqual(e.exception.details["acknowledged"], [n])
        self.run_as("a", "ack", n)
        self.assertIn("after", self.run_as("a", "inbox"))
        with self.assertRaisesRegex(Failure, "USAGE"):
            self.run_as("a", "ack", "STATE")
        self.db.execute("UPDATE mail SET expires=0")
        counter = self.token("a").check(self.db)["counter"]
        events = []
        self.host.store.write(
            lambda tx: (mail.expire(tx, time.time()), events.extend(tx.events))
        )
        self.assertTrue(events)
        self.assertEqual({x["type"] for x in events}, {"expired"})
        self.assertEqual(self.token("a").check(self.db)["counter"], counter)
        self.assertNotIn("after", self.run_as("a", "inbox"))

    def test_pagination_and_limits(self):
        self.run_as("a", "seat", "start", "owner")
        address = self.alias("a")
        for content in ["x" * 101, "x" * 90]:
            self.layers["project"]["body_limit"] = 80
            with self.assertRaisesRegex(Failure, "USAGE") as e:
                self.posting("b", "send", address, content)
            self.assertIn("attach via --body-file", e.exception.details["message"])
        file = self.cwd / "body"
        file.write_text("abcdefghijk")
        msg = self.posting("b", "send", address, "body", "--body-file", str(file))
        reply = self.posting("a", "reply", msg, "answer")
        text = self.run_as("a", "inbox", "read", reply, "--budget", "4")
        self.assertIn("abcd", text)
        self.assertNotIn("aos ack", text)
        cursor = text.split("--after ")[1].split()[0]
        next_page = self.run_as("a", "inbox", "read", reply, "--after", cursor)
        self.assertIn("efghijk", next_page)
        self.assertIn("answer", next_page)
        self.assertIn("aos ack " + msg, next_page)
        with patch("sys.stdin", io.TextIOWrapper(io.BytesIO(b"from stdin"))):
            msg = self.posting("b", "send", address, "piped", "--body-file", "-")
        self.assertIn("from stdin", self.run_as("a", "inbox", "read", msg))
        with self.assertRaisesRegex(Failure, "USAGE") as e:
            self.posting("b", "send", address, "gone", "--body-file", str(self.cwd / "gone"))
        self.assertIn("Cannot read --body-file", e.exception.details["message"])

    def test_unknown_assignment_has_recovery_commands(self):
        with self.assertRaisesRegex(Failure, "USAGE") as error:
            self.run_as(
                "a",
                "seat",
                "start",
                "owner",
                "--assignment",
                "missing",
                "--board",
                "second",
            )
        message = error.exception.details["message"]
        self.assertIn("aos report board:second", message)
        self.assertIn("aos seat start owner", message)
        self.assertIsNone(self.token("a"))

    def test_child_cannot_take_return_parent_claim(self):
        self.run_as("a", "seat", "start", "owner")
        owner = self.alias("a")
        key = self.run_as("a", "pr", "claim", "12").split()[2]

        def start_child(role, assignment):
            flags = ("--return-to", owner, "--assignment", assignment)
            self.run_as("b", "seat", "start", role, *flags)

        for role in ("reviewer", "owner"):
            with self.assertRaisesRegex(Failure, "USAGE") as error:
                start_child(role, key)
            message = error.exception.details["message"]
            self.assertIn(f"parent {owner} holds {key}", message)
            self.assertIn("omit --assignment", message)
            self.assertIsNone(self.token("b"))
        self.assertEqual(
            self.row("SELECT claimant FROM assignments WHERE id=?", key)[0],
            self.token("a").seat,
        )
        self.assertFalse(waits.pending(self.db, self.token("a").seat))

        # A separate pending assignment created by the parent is valid.
        review = self.run_as(
            "a", "board", "assign", "pr:12", "--role", "reviewer"
        ).split()[2]
        start_child("reviewer", review)
        self.assertEqual(
            self.row("SELECT claimant FROM assignments WHERE id=?", review)[0],
            self.token("b").seat,
        )

    def test_self_claim_leaves_one_wait_for_review(self):
        self.run_as("a", "seat", "start", "owner")
        for kind in ("issue", "pr"):
            receipt = self.run_as("a", kind, "claim", "12")
            self.assertIn("claimed by " + self.alias("a"), receipt)
        self.run_as("a", "inbox", "follow", "pr:12", "--until", "merged")
        self.run_as("b", "seat", "start", "reviewer", "--return-to", self.alias("a"))
        self.assertFalse(waits.pending(self.db, self.token("a").seat))
        wait = self.arm("a", "--timeout", "15", "--batch-window", "0")
        self.run_as(
            "b", "pr", "review", "12", "--approve-comment", "--body", "Reviewed"
        )
        self.assertEqual(wait.result(20).count("· approved-comment ·"), 1)
        self.assertFalse(waits.pending(self.db, self.token("a").seat))

    def test_inbox_says_holds_nothing_only_without_held_work(self):
        self.run_as("a", "seat", "start", "owner")
        self.run_as("b", "seat", "start", "owner")
        holds = lambda: "HOLDS nothing" not in self.run_as("a", "inbox")
        self.assertFalse(holds())

        self.run_as("a", "issue", "claim", "7")
        self.assertTrue(holds())
        key = self.row("SELECT id FROM assignments")[0]
        self.run_as("a", "board", "complete", key)
        self.assertFalse(holds())

        self.run_as("a", "inbox", "follow", "pr:12", "--until", "merged")
        self.assertTrue(holds())
        self.run_as("a", "inbox", "unfollow", "pr:12")
        self.assertFalse(holds())

        question = self.posting("a", "ask", self.alias("b"), "Which head?")
        self.assertTrue(holds())
        self.run_as("b", "inbox", "reply", question, "This one")
        self.run_as("a", "ack", *re.findall(r"^aos ack (.+)$", self.run_as("a", "inbox"), re.M)[0].split())
        self.assertFalse(holds())

        self.people["c"] = replace(self.people["c"], child=True)
        self.run_as("c", "seat", "start", "reviewer", "--return-to", self.alias("a"))
        self.assertTrue(holds())
        self.run_as("a", "seat", "retire", self.alias("c"))
        self.assertFalse(holds())

    def test_question_queued_for_an_unclaimed_owner_is_held(self):
        self.run_as("a", "seat", "start", "director")
        holds = lambda *words: "HOLDS nothing" not in self.run_as("a", "inbox", *words)
        self.run_as("a", "board", "assign", "pr:8", "--role", "reviewer")
        self.posting("a", "ask", "pr:8", "for a reader?", "--local")
        self.assertFalse(holds())  # Only the accountable role gets a reply requirement.

        key = self.run_as("a", "board", "assign", "pr:8", "--role", "owner").split()[2]
        question = self.posting("a", "ask", "pr:8", "first?", "--local")
        self.assertTrue(holds())
        self.assertTrue(holds("--seat", self.alias("a")))
        self.assertIn("reply required", self.run_as("b", "seat", "start", "owner", "--assignment", key))
        self.assertTrue(holds())
        self.run_as("b", "inbox", "reply", question, "answer")
        self.run_as("a", "ack", *re.findall(r"^aos ack (.+)$", self.run_as("a", "inbox"), re.M)[0].split())
        self.assertTrue(holds())  # The owner is a live child seat.
        self.run_as("b", "board", "complete", key)
        self.run_as("a", "seat", "retire", self.alias("b"))
        self.assertFalse(holds())

        plan = [row[3] for row in self.db.execute(
            "EXPLAIN QUERY PLAN " + waits.ASKED, ("seat", 0, 0, "owner")
        )]
        self.assertTrue(any("USING INDEX asked (author=? AND expires>?)" in step for step in plan), plan)
        self.assertFalse(any(step.startswith("SCAN") for step in plan), plan)

    def test_confirmed_merge_before_first_poll_still_wakes_followers(self):
        self.run_as("a", "inbox", "follow", "pr:12", "--until", "merged")
        self.run_as("b", "pr", "merge", "12")
        self.assertIn("NEWS", self.run_as("a", "inbox"))
        self.assertFalse(self.row("SELECT 1 FROM subscriptions"))

    def test_director_follows_batch_only_actionable_changes(self):
        self.run_as("a", "seat", "start", "director")
        seat = self.token("a").seat
        for pr in ("1", "2", "3"):
            self.run_as("a", "inbox", "follow", "pr:" + pr, "--until", "merged")
        for pr in ("1", "2", "3"):
            self.run_as("b", "pr", "tests", "publish", pr, "--state", "success")
            self.run_as("c", "pr", "approve", pr)
            self.assertFalse(waits.pending(self.db, seat))
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE seat=?", seat))
        for pr, action, expected in (
            ("1", ("request-changes", "1", "--body", "Fix"), "changes_requested"),
            ("2", ("tests", "publish", "2", "--state", "failure"), "failure"),
            ("3", ("merge", "3"), "merged"),
        ):
            future = self.arm("a", "--timeout", "15", "--batch-window", "40ms")
            self.run_as("b", "pr", *action)
            page = future.result(20)
            self.assertIn(expected, page)
            if pr == "1":
                for topic in ("pr:1", "pr:2", "pr:3"):
                    self.assertEqual(page.count(f"NEWS {topic} · green"), 1)
                    self.assertEqual(page.count(f"NEWS {topic} · approved"), 1)
            else:
                self.assertNotRegex(page, r"NEWS .* · green")
            self.assertFalse(waits.pending(self.db, seat))

    def test_follow_keeps_green_through_merge_and_terminal_wakes_once(self):
        self.run_as("a", "inbox", "follow", "pr:1", "--until", "merged")
        seat = self.token("a").seat
        self.run_as("b", "pr", "tests", "publish", "1", "--state", "success")
        self.assertFalse(waits.pending(self.db, seat))
        self.run_as("b", "pr", "merge", "1")
        self.assertEqual(waits.pending(self.db, seat), 1)
        page = self.run_as("a", "inbox", "--wait", "--timeout", "2", "--batch-window", "0")
        self.assertIn("NEWS pr:1 · green", page)
        self.assertIn("merged", page)
        self.assertEqual(page.count("STATE pr:1"), 1)
        self.host.store.write(lambda tx: mail.observe(tx, "pr:1", "a" * 40, "merged"))
        self.assertFalse(waits.pending(self.db, seat))
        self.assertNotIn("NEWS", self.run_as("a", "inbox"))

    def test_approval_and_head_change_wake_current_owner_only(self):
        self.run_as("a", "pr", "claim", "1")
        for person in "ab":
            self.run_as(person, "inbox", "follow", "pr:1", "--until", "merged")

        def observe(head):
            self.host.store.write(lambda tx: mail.observe(tx, "pr:1", head, "open"))

        observe("a" * 40)
        owner, watcher = (self.token(person).seat for person in "ab")
        for state in ("pending", "success"):
            self.run_as("c", "pr", "tests", "publish", "1", "--state", state)
            self.assertFalse(waits.pending(self.db, owner))
            self.assertFalse(waits.pending(self.db, watcher))
        self.run_as("c", "pr", "approve", "1")
        self.assertEqual(waits.pending(self.db, owner), 1)
        self.assertFalse(waits.pending(self.db, watcher))
        page = self.run_as("a", "inbox")
        for text in ("approved", "NEWS pr:1 · pending", "NEWS pr:1 · green"):
            self.assertIn(text, page)
        self.run_as("d", "inbox", "follow", "pr:1", "--until", "changed")
        observe("b" * 40)
        self.assertEqual(waits.pending(self.db, owner), 1)
        self.assertFalse(waits.pending(self.db, watcher))
        self.assertEqual(waits.pending(self.db, self.token("d").seat), 1)
        self.assertFalse(self.row("SELECT 1 FROM subscriptions WHERE condition='changed'"))
        self.assertIn("approved", self.run_as("b", "inbox"))

    def test_ready_observes_moved_head_before_poll(self):
        self.run_as("a", "pr", "claim", "1")
        self.run_as("a", "inbox", "follow", "pr:1", "--until", "merged")
        seat = self.token("a").seat
        self.host.store.write(lambda tx: mail.observe(tx, "pr:1", "b" * 40, "open"))
        self.run_as("b", "pr", "ready", "1")
        self.assertEqual(waits.pending(self.db, seat), 1)
        self.assertIn("NEWS pr:1 · " + "a" * 40, self.run_as("a", "inbox"))
        self.host.store.write(lambda tx: mail.observe(tx, "pr:1", "a" * 40, "open"))
        self.assertFalse(waits.pending(self.db, seat))

    def test_quiet_update_cannot_hide_pending_green_wake(self):
        self.run_as("a", "inbox", "follow", "pr:1", "--until", "green")
        seat = self.token("a").seat
        self.run_as("b", "pr", "tests", "publish", "1", "--state", "success")
        self.run_as("a", "inbox", "follow", "pr:1", "--until", "merged")
        self.run_as("b", "pr", "tests", "publish", "1", "--state", "success")
        self.assertEqual(waits.pending(self.db, seat), 1)
        self.assertEqual(self.run_as("a", "inbox").count("NEWS pr:1 · green"), 1)
        self.assertFalse(waits.pending(self.db, seat))

    def test_follows_and_news(self):
        self.run_as("a", "pr", "claim", "1")
        self.host.store.write(lambda tx: mail.observe(tx, "pr:1", "same", "open"))
        for condition in ("merged", "closed", "green", "approved", "changed"):
            receipt = self.run_as("a", "inbox", "follow", "pr:1", "--until", condition)
            self.assertEqual(receipt, f"local · following pr:1 until {condition}")
            self.assertNotIn("NEWS", self.run_as("a", "inbox"))
            self.host.store.write(
                lambda tx: mail.observe(tx, "pr:1", "same", condition)
            )
            self.assertEqual(waits.pending(self.db, self.token("a").seat), 1)
            self.assertIn("NEWS", self.run_as("a", "inbox"))
            again = self.run_as("a", "inbox")
            self.assertIn("STATE", again)
            self.assertNotIn("NEWS", again)
            self.assertFalse(self.row("SELECT 1 FROM subscriptions"))
        self.run_as("a", "inbox", "follow", "pr:1", "--until", "approved")
        self.run_as("a", "inbox", "unfollow", "pr:1")
        self.assertFalse(self.row("SELECT 1 FROM subscriptions"))
        self.run_as("a", "inbox", "follow", "pr:1", "--until", "green")
        self.host.store.write(lambda tx: mail.observe(tx, "pr:1", "same", "closed"))
        self.assertFalse(self.row("SELECT 1 FROM subscriptions"))

    def test_stale_claim_without_mail_alerts_supervisor_once(self):
        self.run_as("a", "seat", "start", "coordinator")
        key = self.run_as("a", "board", "assign", "issue:9", "--role", "owner").split()[
            2
        ]
        self.run_as("b", "seat", "start", "owner", "--assignment", key)
        token = self.token("b")
        self.assertEqual(waits.health(self.db, token.seat, 120), "busy")
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (token.seat,))
        self.db.execute(
            "INSERT INTO waits VALUES(?,?,1,'test',?,?,?)",
            (
                token.seat,
                token.execution,
                claims.identity(),
                claims.BOOT,
                time.monotonic() + 60,
            ),
        )
        waits.duties(self.host.store, 120)
        self.assertEqual(waits.health(self.db, token.seat, 120), "listening")
        self.assertNotIn("claimed work", self.run_as("a", "inbox"))
        self.db.execute("DELETE FROM waits")
        for _ in range(2):
            waits.duties(self.host.store, 120)
        self.assertEqual(self.run_as("a", "inbox").count("claimed work, no waiter"), 1)
        self.assertIn("idle ", self.run_as("a", "report", self.alias("b")))
        self.run_as("b", "inbox")
        self.assertIsNone(token.check(self.db)["deaf_since"])
        self.run_as("a", "board", "release", key)
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (token.seat,))
        waits.duties(self.host.store, 120)
        self.assertEqual(waits.health(self.db, token.seat, 120), "quiet")
        self.assertNotIn("claimed work, no waiter", self.run_as("a", "inbox"))

    def test_gone_session_without_mail_alerts_director(self):
        self.run_as("a", "seat", "start", "director")
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "owner").split()[
            2
        ]
        self.run_as("b", "seat", "start", "owner", "--assignment", key)
        self.people["c"] = replace(self.people["c"], process="old/ns/2/2")
        self.run_as("c", "seat", "start", "reviewer", "--return-to", self.alias("b"))
        self.db.execute(
            "UPDATE seats SET last_seen=1 WHERE role IN ('owner','reviewer')"
        )
        for _ in range(2):
            waits.duties(self.host.store, 120)
        self.assertEqual(self.run_as("a", "inbox").count("process ended, no waiter"), 1)
        self.assertIsNone(self.token("b").check(self.db)["retired"])
        self.assertEqual(self.row("SELECT auto_memberships FROM seats WHERE role='reviewer'")[0], "[]")
        self.assertNotIn("process ended", self.run_as("b", "inbox"))

    def test_idle_probe_is_bounded_and_skips_repeat_calls(self):
        self.db.executescript("""
            BEGIN;
            WITH RECURSIVE n(i) AS (VALUES(1) UNION ALL SELECT i+1 FROM n WHERE i<2000)
            INSERT INTO seats(id,role,last_seen,execution)
            SELECT 'idle'||i,'owner',1,i FROM n;
            COMMIT;
        """)
        self.db.execute(
            "INSERT INTO executions SELECT execution,id,1,?,'idle',1,NULL FROM seats",
            (self.people["a"].key,),
        )
        # Bound the SQL work before entering the transaction, even without ANALYZE.
        self.db.set_progress_handler(lambda: 1, 2000)
        try:
            self.assertEqual(len(self.db.execute(waits.DUE, (10,)).fetchall()), 8)
        finally:
            self.db.set_progress_handler(None, 0)
        with patch.object(claims, "gone", return_value=False) as probe:
            waits.duties(self.host.store, 120)
            # A rolled-back write may call the mock before the fixture replays it.
            self.assertEqual(self.row("SELECT count(*) FROM seats WHERE probed>0")[0], 8)
            probe.reset_mock()
            changes = self.db.total_changes
            for foreground in (False, True):
                waits.duties(self.host.store, 120, foreground=foreground)
            self.assertEqual(self.db.total_changes, changes)
            probe.assert_not_called()
            self.db.execute("UPDATE maintenance SET probe_due=0")
            waits.duties(self.host.store, 120)
            self.assertEqual(self.row("SELECT count(*) FROM seats WHERE probed>0")[0], 16)

    def test_supervision(self):
        self.run_as("a", "seat", "start", "director")
        self.run_as("b", "seat", "start", "owner", "--return-to", self.alias("a"))
        self.posting("a", "send", self.alias("b"), "listen")
        seat = self.token("b").seat
        self.assertEqual(waits.health(self.db, seat, 100), "busy")
        self.assertEqual(waits.health(self.db, seat, 0, source=False), "source-down")
        self.assertEqual(
            waits.health(self.db, seat, 0, completion=False), "lost harness completion"
        )
        for _ in range(2):
            self.host.store.write(lambda tx: waits.supervise(tx, seat, 0))
        self.assertEqual(self.run_as("a", "inbox").count("open work, no waiter"), 1)

    def test_takeover_after_acceptance_only_inspects(self):
        from aos.host import sync as delivery
        from aos.core import sync

        self.run_as("a", "seat", "start", "owner")
        alias = self.alias("a")
        push = delivery.Sender.push

        def switch(sender, attempt, payload):
            accepted = push(sender, attempt, payload)
            self.run_as("b", "seat", "takeover", alias)
            return accepted

        with (
            patch.object(delivery.Sender, "push", switch),
            patch.object(delivery, "ensure"),
        ):
            receipt = self.run_as("a", "inbox", "send", "pr:1", "important")
        self.assertIn("uncertain", receipt)
        op = self.row("SELECT id FROM outbox")[0]
        self.assertTrue(sync.expired(sync.latest(self.db, op)))
        delivery.drain(self.host.store, self.host.providers, self.host.policy)
        self.assertEqual(sync.latest(self.db, op).status, "confirmed")
        with closing(
            sqlite3.connect(self.host.providers["fake-github"].path)
        ) as ledger:
            self.assertEqual(
                ledger.execute("SELECT count(*) FROM posts").fetchone()[0], 1
            )

    def test_topic_links_visibility_and_inspection(self):
        self.run_as("a", "seat", "start", "owner")
        self.run_as(
            "a", "inbox", "follow", "pr:5", "--until", "closed", "--board", "second"
        )
        self.posting("b", "send", "pr:5", "hi " + self.alias("a"), "--local")
        self.assertEqual(
            self.row("SELECT count(*) FROM topic_links WHERE topic='pr:5'")[0], 2
        )
        self.assertEqual(self.row("SELECT count(*) FROM obligations")[0], 1)
        self.assertFalse(self.host.providers["fake-github"].path.exists())
        self.assertIn(
            "local lane:main/x", self.run_as("a", "inbox", "send", "lane:x", "go")
        )
        for addr in (self.alias("a"), "lane:x"):
            with self.assertRaisesRegex(Failure, "USAGE"):
                self.run_as("b", "inbox", "send", addr, "go", "--public")
        self.layers["project"]["boards"]["main"]["public"] = "issue:3"
        self.assertIn(
            "public issue:3",
            self.run_as("a", "inbox", "send", "board:main", "go", "--public"),
        )
        before = self.db.total_changes
        text, warnings = self.host.dispatch(
            ["inbox", "read", "--seat", self.alias("a")], instance=self.people["c"]
        )
        self.assertTrue(warnings)
        self.assertIn("hi", text)
        self.assertEqual(before, self.db.total_changes)
        self.assertIsNone(self.token("c"))

    def test_directive_receipt_is_pinned(self):
        self.run_as("a", "seat", "start", "owner")
        key = self.posting("b", "send", self.alias("a"), "pause")
        self.posting("b", "edit", key, "pause amended")
        self.db.execute("UPDATE mail SET kind='directive'")
        with self.assertRaisesRegex(Failure, "SUPERSEDED") as e:
            self.run_as("a", "ack", "d" + key[1:] + "@1")
        current = "d" + key[1:] + "@2"
        self.assertEqual(e.exception.details["current"], [current])
        self.assertIn(current, self.run_as("a", "inbox"))
        self.run_as("a", "ack", current)
        self.assertNotIn(current, self.run_as("a", "inbox"))

    def test_practice_dry_run_and_first_call_cli(self):
        self.run_as("a", "inbox", "send", "pr:1", "preview", dry_run=True)
        self.assertEqual(self.row("SELECT count(*) FROM seats")[0], 0)
        self.assertEqual(self.row("SELECT count(*) FROM files")[0], 0)
        self.assertFalse(self.host.providers["fake-github"].path.exists())
        self.assertEqual(self.row("SELECT seq FROM project")[0], 0)
        self.run_as("a", "seat", "start", "owner")
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("T3CODE_", "CODEX_", "CLAUDE_"))
        }
        view = subprocess.run(
            [LAUNCHER, "inbox", "--seat", self.alias("a")],
            cwd=self.cwd,
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        self.assertIn("Read-only view", view.stderr)
        self.assertEqual(self.row("SELECT count(*) FROM seats")[0], 1)
        wait = subprocess.run(
            [LAUNCHER, "inbox", "--wait", "--timeout", "0", "--batch-window", "120"],
            cwd=self.cwd,
            capture_output=True,
            text=True,
            env=env,
            check=True,
        )
        self.assertEqual(wait.stderr.count("Clamped"), 1)
        self.assertIn("This is your full inbox view.", wait.stdout)

    def test_wait_restarts_and_late_delivery(self):
        self.run_as("a", "seat", "start", "owner")
        self.posting("b", "send", self.alias("a"), "unseen")
        with patch("aos.core.views.Page.render", side_effect=OSError):
            with self.assertRaises(OSError):
                self.run_as("a", "inbox", "--wait", "--timeout", "1")
        self.assertIn(
            "unseen", self.run_as("a", "inbox", "--wait", "--timeout", "25ms")
        )
        self.assertIn("unseen", self.run_as("c", "seat", "takeover", self.alias("a")))
        self.assertIn("unseen", self.run_as("c", "inbox", "--wait", "--timeout", "1"))

    def test_poll_obligation_returns_from_wait(self):
        from aos.host import poll

        self.run_as("a", "seat", "list")
        self.run_as("a", "inbox", "follow", "pr:8", "--until", "merged")
        self.db.execute("INSERT INTO sources VALUES('poll',0,0,0)")
        waiter = self.arm("a", "--timeout", "15", "--batch-window", "0")
        token = poll.claim(self.host.store, "poll", 2)
        poll.apply(
            self.host.store,
            *token,
            [
                dict(
                    provider="test",
                    host="local",
                    resource="pr:8",
                    object="sample",
                    version="1",
                )
            ],
        )
        self.assertIn("sample", waiter.result(20))
        self.assertIn("sample", self.run_as("a", "inbox"))

    def test_retired_instance_requires_explicit_start(self):
        self.run_as("a", "seat", "start", "owner")
        owner = self.alias("a")
        for actor in ("b", "c"):
            alias = self.run_as(
                actor, "seat", "start", "reviewer", "--return-to", owner
            ).split()[0]
            if actor == "b":
                self.run_as(actor, "seat", "retire")
            else:
                self.run_as("a", "seat", "retire", alias)
            count = self.row("SELECT count(*) FROM seats")[0]
            self.assertEqual(
                self.run_as(actor, "config")["project"], self.layers["project"]
            )
            for command in (
                ("inbox", "send", owner, "late"),
                ("inbox", "--seat", owner),
                ("seat", "list"),
                ("report", "board:main"),
                ("seat", "takeover", alias),
            ):
                with self.assertRaisesRegex(Failure, "FENCED") as error:
                    self.run_as(actor, *command)
                self.assertIn(alias, error.exception.details["message"])
            self.assertEqual(self.row("SELECT count(*) FROM seats")[0], count)
            self.assertFalse(self.row("SELECT 1 FROM mail WHERE title='late'"))
            self.run_as("d", "seat", "takeover", alias)
            with self.assertRaisesRegex(Failure, "FENCED"):
                self.run_as(actor, "inbox")
            self.run_as(actor, "seat", "start", "reviewer")
            self.assertNotEqual(alias, self.alias(actor))

    def test_same_native_child_agent_and_shell_wrappers(self):
        parent = self.people["a"]
        self.people["b"] = replace(parent, child=True)
        self.people["c"] = replace(parent, child=True, agent="another")
        for p in "abc":
            self.run_as(p, "seat", "start", "owner")
        self.assertEqual(len({self.token(p).seat for p in "abc"}), 3)
        with (
            patch(
                "aos.adapters.harness.ancestors",
                return_value=[(51, "bash", "short"), (47, "python", "long")],
            ),
            patch.dict(os.environ, CLAUDE_PID="0", CLAUDE_CODE_AGENT_ID="worker"),
        ):
            caller = Harness(None, "fake", "harness").identify("dev")
            self.assertEqual((caller.process, caller.agent), ("long", "worker"))

    def test_failed_edit_cleanup_and_retry(self):
        from aos.core import content

        self.run_as("a", "seat", "start", "owner")
        key = self.posting("b", "send", self.alias("a"), "original")
        subject = self.row("SELECT id FROM messages")[0]
        path = self.host.store.root / "messages/bodies" / (subject + ".r2")
        with self.assertRaisesRegex(Failure, "CONFLICT"):
            with content.publish(self.host.store, subject, 1, b"failed", (b"attach",)):
                raise Failure("CONFLICT")
        self.assertFalse(path.exists())
        self.assertFalse(
            list((self.host.store.root / "messages/attachments").iterdir())
        )
        path.write_bytes(b"abandoned")
        path.chmod(0o600)
        self.posting("b", "edit", key, "retry")
        self.assertEqual(path.read_bytes(), b"retry")

    def test_dead_waiter_duty_before_deadline(self):
        self.run_as("a", "seat", "start", "director")
        self.run_as("b", "seat", "start", "owner", "--return-to", self.alias("a"))
        self.posting("a", "send", self.alias("b"), "listen")
        token = self.token("b")
        self.db.execute(
            "INSERT INTO waits VALUES(?,?,1,'dead',?,?,?)",
            (
                token.seat,
                token.execution,
                claims.identity().replace(f"/{os.getpid()}/", "/99999999/"),
                claims.BOOT,
                time.monotonic() + 600,
            ),
        )
        waits.duties(self.host.store, 0)
        self.assertIn("open work, no waiter", self.run_as("a", "inbox"))

    def test_finish_retries_transient_errors(self):
        self.run_as("a", "seat", "start", "owner")
        self.posting("b", "send", self.alias("a"), "retry")
        original = waits.finish
        failures = iter(("STATE_BUSY", "BUDGET", "BUDGET"))

        def flaky(tx, ticket):
            if code := next(failures, None):
                raise Failure(code)
            return original(tx, ticket)

        with patch.object(waits, "finish", flaky):
            self.assertIn(
                "retry", self.run_as("a", "inbox", "--wait", "--timeout", "1")
            )
        self.assertFalse(self.row("SELECT 1 FROM waits"))

    def test_inspection_continuation_and_ack_only_new_rev(self):
        self.run_as("a", "seat", "start", "owner")
        key = self.posting("b", "send", "pr:9", "first", "--local")
        self.posting("b", "edit", key, "now for " + self.alias("a"))
        out = self.run_as(
            "c", "inbox", "read", key, "--budget", "4", "--seat", self.alias("a")
        )
        self.assertIn("--seat " + self.alias("a"), out.split("more:")[1])
        with self.assertRaisesRegex(Failure, "SUPERSEDED") as e:
            self.run_as("a", "ack", key)
        self.assertIn("current " + key + "@2", e.exception.details["message"])

    def test_read_replaces_dead_helper_in_real_process(self):
        from aos.host import sync
        from aos.sdk import Destination

        self.run_as("a", "seat", "start", "owner")
        result = sync.send(
            self.host.store,
            {},
            Destination("fake-github", "sample", "pr:1", "pr.comment"),
            body=b"queued",
            launch=False,
        )
        self.db.execute("UPDATE outbox SET due=?", (time.time() + 3600,))
        worker = sync.ensure(self.host.store, self.host.providers, self.host.policy)
        self.assertIsNotNone(worker)
        try:
            end = time.monotonic() + 15
            while not self.row(
                "SELECT holder FROM leases WHERE kind='sync' AND holder=?",
                claims.identity(worker.pid),
            ):
                self.assertLess(time.monotonic(), end)
                time.sleep(0.01)
        finally:
            worker.kill()
            worker.wait(timeout=3)
        self.db.execute("UPDATE outbox SET due=0")
        self.run_as("a", "report", "pr:1", dry_run=True)
        self.assertEqual(self.row("SELECT status FROM outbox")[0], "queued")
        self.run_as("a", "report", "pr:1")
        self.assertIsNotNone(self.host.helper)
        self.assertEqual(self.host.helper.wait(timeout=15), 0)
        end = time.monotonic() + 10
        while (
            self.row("SELECT status FROM outbox WHERE id=?", result["operation"])[0]
            != "confirmed"
        ):
            self.assertLess(time.monotonic(), end)
            time.sleep(0.01)
        with closing(sqlite3.connect(self.host.providers["fake-github"].path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM posts").fetchone()[0], 1)


A, B, C = ("a" * 40, "b" * 40, "c" * 40)


class ObservedCase(CoordinationCase):
    """An owner (a) and a second follower (b) of pr:12, with a polled baseline head."""

    def setUp(self):
        super().setUp()
        self.run_as("a", "pr", "claim", "12")
        self.follow("a", "merged")
        self.follow("b", "changed")
        self.poll(C, "1")
        self.owner, self.other = (self.token(p).seat for p in "ab")
        self.seen("a", "b")

    def follow(self, p, until):
        self.run_as(p, "inbox", "follow", "pr:12", "--until", until)

    def poll(self, head, version, *, read=None, state="open", **facts):
        source = Source("fake-github", "", 0, "pr:12", "test")
        item = Observation(
            "fixture", "state", version, version, "state",
            dict(state=state, head=head, **facts),
        )
        self.host.store.write(
            lambda tx: imports.accept(tx, source, item, None, read or time.time())
        )

    def full(self, p, *words, **flags):
        return self.host.dispatch(words, instance=self.people[p], **flags)

    def ready(self, head=A, **flags):
        return self.full("a", "pr", "ready", "12", "--head", head, **flags)

    def publish(self):
        return self.full("a", "pr", "tests", "publish", "12", "--state", "success")

    def wakes(self, seat=None):
        return bool(waits.pending(self.db, seat or self.owner))

    def seen(self, *people):
        for p in people:
            self.run_as(p, "inbox")

    def head(self):
        return self.row("SELECT head FROM topics WHERE id='pr:12'")[0]

    def follows(self):
        return [r[0] for r in self.db.execute(
            "SELECT condition FROM subscriptions WHERE seat=?", (self.owner,))]


class Observed(ObservedCase):
    def test_command_first_tells_the_actor_and_wakes_others(self):
        self.ready()
        self.assertFalse(self.wakes())
        self.assertTrue(self.wakes(self.other))
        self.assertIn(f"NEWS pr:12 · {A} · open", self.run_as("a", "inbox"))
        self.poll(A, "2")
        self.assertFalse(self.wakes())
        self.assertNotIn("NEWS", self.run_as("a", "inbox"))

    def test_poll_first_wake_stands(self):
        self.poll(A, "2")
        self.ready()
        self.assertTrue(self.wakes())

    def test_unread_change_survives_the_acknowledged_head(self):
        self.poll(B, "2")
        self.ready()
        self.assertTrue(self.wakes())
        page = self.run_as("a", "inbox")
        self.assertIn(f"NEWS pr:12 · {B} · open", page)
        self.assertIn(f"NEWS pr:12 · {A} · open", page)
        self.assertIn(f"STATE pr:12 · {A} · open", page)

    def test_return_to_a_told_head_wakes(self):
        self.ready()
        self.seen("a")
        for head, version in ((B, "2"), (A, "3")):
            self.poll(head, version)
            self.assertTrue(self.wakes())
            self.ready() if head == A else None
            self.assertTrue(self.wakes())
            self.seen("a")

    def test_ready_without_a_named_head_wakes(self):
        self.run_as("a", "pr", "ready", "12")
        self.assertTrue(self.wakes())

    def test_page_read_before_the_command_cannot_undo_its_head(self):
        read = time.time()
        self.ready()
        self.seen("a", "b")
        self.poll(B, "2", read=read)
        self.assertEqual(self.head(), A)
        self.assertFalse(self.wakes())
        self.assertFalse(self.wakes(self.other))
        self.poll(B, "2")
        self.assertEqual(self.head(), B)
        self.assertTrue(self.wakes())

    def test_unchanged_fact_corrects_a_head_pinned_over_it(self):
        self.poll(B, "2")
        self.seen("a")
        # The command read A before the poll committed B.
        self.ready()
        self.seen("a")
        self.poll(B, "2")
        self.assertEqual(self.head(), B)
        self.assertTrue(self.wakes())

    def test_conflict_on_the_told_head_still_wakes(self):
        self.ready()
        self.seen("a")
        self.poll(A, "2", mergeable=False)
        self.assertTrue(self.wakes())
        self.assertIn("merge conflict", self.run_as("a", "inbox"))

    def test_operator_call_wakes(self):
        self.ready(operator=True)
        self.assertTrue(self.wakes())

    def test_recovered_action_wakes(self):
        fake = self.host.providers["fake-github"]
        self.follow("a", "approved")
        fake.control.write_text("absent")
        with self.assertRaises(Failure) as error:
            self.full("a", "pr", "approve", "12", "--head", A)
        op = error.exception.details["attempt"]
        fake.control.write_text("online")
        self.seen("a")
        with patch.object(fake, "inspect_action", return_value=Outcome("confirmed", "seen")):
            actions.recover(self.host.store, fake, op, self.host.policy)
        self.assertTrue(self.wakes())
        self.assertIn("approved", self.run_as("a", "inbox"))

    def test_recovery_that_finds_a_moved_head_wakes(self):
        fake = self.host.providers["fake-github"]
        fake.control.write_text("absent")
        with self.assertRaises(Failure) as error:
            self.ready()
        fake.control.write_text("online")
        self.seen("a")
        outcome = Outcome("confirmed", "ready", observed_head=B)
        with patch.object(fake, "inspect_action", return_value=outcome):
            actions.recover(self.host.store, fake, error.exception.details["attempt"],
                            self.host.policy)
        self.assertEqual(self.head(), B)
        self.assertTrue(self.wakes())

    def test_own_actions_keep_a_changed_follow_until_the_merge(self):
        self.follow("a", "changed")
        self.ready()
        _, warnings = self.publish()
        self.assertFalse(self.wakes())
        self.assertNotIn("follow ended", str(warnings))
        self.assertEqual(self.follows(), ["changed"])
        self.poll(A, "2", state="closed", merged=True)
        self.assertTrue(self.wakes())

    def test_own_result_that_meets_a_named_follow_says_so(self):
        for until, command in (("green", ("tests", "publish", "12", "--state", "success")),
                               ("approved", ("approve", "12"))):
            with self.subTest(until=until):
                self.follow("a", until)
                _, warnings = self.full("a", "pr", *command)
                self.assertIn(f"follow ended: {until}", warnings)
                self.assertEqual(self.follows(), [])

    def test_own_merge_names_the_follow_it_ended(self):
        _, warnings = self.full("a", "pr", "merge", "12")
        self.assertIn("follow ended: merged", warnings)
        self.assertEqual(self.follows(), [])

    def scan(self, *items, head=B, version="2", read=None):
        """One feed scan of `head`: its state, then its checks and reviews."""
        source = Source("fake-github", "", 0, "pr:12", "test")
        self.poll(head, version, read=read)
        for kind, facts in items:
            item = Observation("fixture", kind + ":1", "1", "1", kind, dict(facts, head=head))
            self.host.store.write(
                lambda tx: imports.accept(tx, source, item, None, read or time.time())
            )
        self.host.store.write(lambda tx: verdicts.polled_checks(tx, "pr:12"))

    RESULTS = (
        ("check", dict(name="ci", state="failure")),
        ("review", dict(state="CHANGES_REQUESTED", author="someone", url="https://x/1")),
    )

    def assert_results_reach_the_owner(self):
        self.assertTrue(self.wakes())
        page = self.run_as("a", "inbox")
        self.assertIn(f"failure · {B}", page)
        self.assertIn(f"changes_requested · {B}", page)

    def test_skipped_page_does_not_lose_its_checks_and_reviews(self):
        read = time.time()
        self.ready()
        self.seen("a")
        self.scan(*self.RESULTS, read=read)
        self.assertEqual(self.head(), A)
        self.assertFalse(self.wakes())
        self.scan(*self.RESULTS)
        self.assert_results_reach_the_owner()

    def test_head_pinned_over_a_committed_one_does_not_lose_its_results(self):
        self.poll(B, "2")
        self.ready()
        self.seen("a")
        # The rest of the scan of B arrives while A is current.
        for kind, facts in self.RESULTS:
            item = Observation("fixture", kind + ":1", "1", "1", kind, dict(facts, head=B))
            source = Source("fake-github", "", 0, "pr:12", "test")
            self.host.store.write(
                lambda tx: imports.accept(tx, source, item, None, time.time())
            )
        # Only results stored while their head was not current are read again.
        self.scan(*self.RESULTS)
        self.assert_results_reach_the_owner()

    def test_check_waiting_for_its_scan_survives_a_head_move(self):
        self.poll(B, "2")
        self.seen("a")
        # The checks page of B is stored, but the scan has not finished (checks_dirty).
        source = Source("fake-github", "", 0, "pr:12", "test")
        kind, facts = self.RESULTS[0]
        item = Observation("fixture", kind + ":1", "1", "1", kind, dict(facts, head=B))
        self.host.store.write(lambda tx: imports.accept(tx, source, item, None, time.time()))
        # A stale command pins A, then the scan ends while A is current.
        self.ready()
        self.host.store.write(lambda tx: verdicts.polled_checks(tx, "pr:12"))
        self.seen("a")
        # The next scan returns to B with the same, still unheard, check.
        self.scan(self.RESULTS[0], version="3")
        self.assertTrue(self.wakes())
        self.assertIn(f"failure · {B}", self.run_as("a", "inbox"))

    REVIEW = ("review", dict(state="APPROVED", author="someone", url="https://x/2"))

    def open_notices(self, verdict):
        return sum(line.startswith("OPEN") and f"{verdict} · {B}" in line
                   for line in self.run_as("a", "inbox").splitlines())

    def test_heard_approval_is_not_repeated_and_keeps_the_new_follow(self):
        self.scan(self.REVIEW)
        self.ready()
        self.seen("a")
        self.follow("a", "approved")
        self.scan(self.REVIEW)
        # The first notice is still open. There is no second one.
        self.assertEqual(self.open_notices("approved"), 1)
        self.assertEqual(self.follows(), ["approved"])

    def test_heard_change_request_is_not_repeated(self):
        self.scan(self.RESULTS[1])
        self.ready()
        self.scan(self.RESULTS[1])
        self.assertEqual(self.open_notices("changes_requested"), 1)

    def test_return_to_a_head_repeats_no_heard_result(self):
        self.ready()
        self.scan(*self.RESULTS, head=A)
        self.seen("a")
        before = self.row("SELECT count(*) FROM obligations WHERE seat=?", self.owner)[0]
        self.scan(head=B, version="3")
        self.scan(*self.RESULTS, head=A, version="4")
        self.assertEqual(
            self.row("SELECT count(*) FROM obligations WHERE seat=?", self.owner)[0], before)

    def director_defers(self):
        self.run_as("a", "board", "init")
        self.run_as("d", "seat", "start", "director")
        self.run_as("d", "board", "defer", "pr:12", "WAIT_X", "--until", "changed")

    def test_ready_that_finds_a_moved_head_names_the_deferral_it_lifted(self):
        self.poll(A, "2")
        self.director_defers()
        moved = Outcome("confirmed", "ready", observed_head=B)
        with patch.object(sync.Sender, "push", return_value=moved):
            receipt, warnings = self.ready()
        self.assertIn("deferral lifted: WAIT_X", warnings)
        self.assertNotIn("notes", receipt)
        self.assertEqual(self.row("SELECT count(*) FROM active_directives")[0], 0)

    def test_unconfirmed_ready_still_names_the_deferral_it_lifted(self):
        self.director_defers()
        self.host.providers["fake-github"].control.write_text("absent")
        with self.assertRaises(Failure) as error:
            self.ready()
        self.assertEqual(error.exception.details["notes"], ["deferral lifted: WAIT_X"])

    def test_stale_page_cannot_undo_a_head_pinned_by_recovery(self):
        fake = self.host.providers["fake-github"]
        fake.control.write_text("absent")
        with self.assertRaises(Failure) as error:
            self.ready()
        fake.control.write_text("online")
        read = time.time()  # After the command started, before recovery pinned B.
        with patch.object(fake, "inspect_action",
                          return_value=Outcome("confirmed", "ready", observed_head=B)):
            actions.recover(self.host.store, fake, error.exception.details["attempt"],
                            self.host.policy)
        self.follow("a", "changed")
        self.seen("a")
        self.poll(A, "3", read=read)
        self.assertEqual(self.head(), B)
        self.assertFalse(self.wakes())
        self.assertEqual(self.follows(), ["changed"])

    def test_own_ready_names_the_deferral_it_lifted(self):
        self.run_as("a", "board", "init")
        self.run_as("d", "seat", "start", "director")
        self.run_as("d", "board", "defer", "pr:12", "CHECK_FAILED")
        _, warnings = self.full("d", "pr", "ready", "12", "--head", A)
        self.assertIn("deferral lifted: CHECK_FAILED", warnings)
        self.assertEqual(self.row("SELECT count(*) FROM active_directives")[0], 0)

    def test_completed_reviewer_with_a_follow_holds_nothing(self):
        review = self.run_as("a", "board", "assign", "pr:12", "--role", "reviewer").split()[2]
        self.people["c"] = replace(self.people["c"], process="old/ns/1/1", child=True)
        self.run_as("c", "seat", "start", "reviewer", "--return-to", self.alias("a"),
                    "--assignment", review)
        self.follow("c", "changed")
        receipt, warnings = self.full(
            "c", "pr", "review", "12", "--head", A, "--approve-comment", "--body", "Checked")
        self.assertEqual(receipt["completed"], [review])
        self.assertIn("follow ended: changed", warnings)
        self.assertIn("\nHOLDS nothing\n", self.run_as("c", "inbox"))
