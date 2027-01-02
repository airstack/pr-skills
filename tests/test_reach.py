"""Exercise detached sampling and wake verification with a local T3 double."""

import contextlib
from dataclasses import replace
import json
import os
import subprocess
from tests import thread_state
import time
from unittest.mock import Mock, patch

from aos.core import imports, mail, waits
from aos.sdk import Observation, Source
from aos.core.store import Failure
from aos.host import catalog, reach, config, doctor
from aos.integrations.t3.transport import T3Error
from aos.host.cli import Host
from aos.host.duties import Duties
from tests.test_coordination import CoordinationCase
from tests.test_host import fake_layers, LAUNCHER


class OtherThreads:
    """A second provider with overlapping thread and project identifiers."""

    def __init__(self, settings, transport):
        self.lists = []

    def summaries(self, project, timeout):
        self.lists.append(project)
        return {"target": dict(availability="working", status="running")}

    def hint(self, thread):
        return "other " + thread


class Reach(CoordinationCase):
    transport_requests = ()
    private_values = ()

    def refresh_error(self, verb):
        return f"refresh failed (T3 {verb} exit 7)"

    def setUp(self):
        super().setUp()
        self.log = self.cwd / "calls"
        thread_state.stub(self.cwd)
        self.enterContext(patch.dict(
            os.environ, TEST_CALLS=str(self.log), TEST_MODE="settled",
            PATH=str(self.cwd) + os.pathsep + os.environ["PATH"],
            T3CODE_THREAD_ID="sender",
        ))
        self.db.execute("UPDATE maintenance SET swept=?,backed=?", (time.time(), time.time()))
        self.adapter = self.layers.providers["fake"]
        self.people["b"] = replace(self.people["b"], thread="target", thread_provider="t3")
        self.run_as("a", "seat", "start", "director")

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def start(self, hold=False):
        args = []
        if hold:
            key = self.run_as("a", "board", "assign", "issue:7", "--role", "owner").split()[2]
            args = ["--assignment", key]
        self.run_as("b", "seat", "start", "owner", *args)
        self.target = self.alias("b")
        self.seat = self.token("b").seat
        self.age()

    def age(self):
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id IN (SELECT seat FROM threads)")
        self.db.execute("UPDATE thread_polls SET due=0")

    def sample(self):
        reach.refresh(self.host.store, self.adapter, 120)

    def problems(self):
        """Doctor findings. A detached duty can still write while doctor reads."""
        for _ in range(50):
            found = []
            with contextlib.suppress(doctor.ConcurrentWrite):
                doctor.state(self.layers, {}, lambda message, _: found.append(message))
                return found
            time.sleep(0.05)
        self.fail("The store never came to rest")

    def plain_host(self):
        self.enterContext(patch.dict(os.environ, T3CODE_THREAD_ID=""))
        host = Host(fake_layers(self.cwd))
        self.addCleanup(self.close, host)
        self.assertFalse(host.providers["fake"].current_thread())
        return host

    def test_plain_caller_refreshes_and_wakes_recorded_provider(self):
        self.start()
        self.assertEqual(self.row("SELECT provider FROM threads")[0], "t3")
        host = self.plain_host()
        reach.refresh(host.store, host.providers["fake"], 120)
        self.assertEqual(self.row("SELECT availability FROM threads")[0], "dormant")
        self.age()
        os.environ["DETACHED"] = "1"
        duty = Duties(host)
        duty.launch("threads", force=True)
        self.assertEqual(duty.active["threads"][0].wait(8), 0)
        del os.environ["DETACHED"]
        self.assertIn("t3_thread_send thread=target", self.row("SELECT hint FROM threads")[0])
        text, _ = host.dispatch(("inbox", "ask", self.target, "check"), instance=self.people["a"])
        self.assertIn(f"woke {self.target} (auto-retired) (T3 thread target)", text)
        self.assertEqual(self.row("SELECT availability FROM threads")[0], "working")
        self.assertEqual([c[0] for c in self.calls()], ["read", "list", "read", "send", "read"])

    def test_unavailable_provider_preserves_evidence_backoff_and_wake_state(self):
        self.start()
        self.sample()
        self.age()
        host = self.plain_host()
        self.db.execute("UPDATE threads SET wake_error='prior failure'")

        def snapshot():
            return [
                list(self.db.execute("SELECT * FROM threads")),
                list(self.db.execute("SELECT * FROM thread_polls")),
                list(self.db.execute("SELECT * FROM leases WHERE kind IN ('wake','observe')")),
                self.row("SELECT deaf_since FROM seats WHERE id=?", self.seat),
            ]

        before = snapshot()
        self.enterContext(patch.dict(catalog.DETECT, clear=True))
        for case, unavailable in (
            ("unregistered", patch.dict(catalog.THREADS, clear=True)),
            ("absent package", patch.dict(catalog.THREADS, t3="absent_provider:factory")),
            ("missing executable", patch.dict(os.environ, PATH="")),
        ):
            with self.subTest(case=case), unavailable:
                reach.refresh(host.store, host.providers["fake"], 120, force=True)
                text, _ = host.dispatch(("inbox", "ask", self.target, "check"), instance=self.people["a"])
                self.assertIn("not woken · thread provider unavailable (t3)", text)
                self.assertEqual(snapshot(), before)
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertEqual(self.calls(), [["read", "target"]])

    def test_wait_turns_only_launch_workers_for_available_providers(self):
        self.start()
        host = self.plain_host()
        duties = Duties(host)
        before = self.row("SELECT * FROM threads")
        with patch.object(duties, "launch") as launch:
            with patch.dict(os.environ, PATH=""):
                for _ in range(40):
                    duties.turn()
                duties.turn(foreground=True)
                self.assertFalse(duties.threads_due(force=True))
            with patch.dict(catalog.THREADS, clear=True), patch.dict(catalog.DETECT, clear=True):
                duties.turn()
            launch.assert_not_called()
        self.assertEqual(self.row("SELECT * FROM threads"), before)
        self.assertFalse(self.calls())
        # The same process can launch immediately once the provider returns.
        duties.turn()
        self.assertEqual(duties.active["threads"][0].wait(8), 0)
        self.assertEqual(self.calls(), [["read", "target"]])
        duties.turn()
        self.assertNotIn("threads", duties.active)

    def test_roster_displays_provider_and_returns_separate_json_fields(self):
        self.start()
        text = self.run_as("a", "seat", "list")
        self.assertIn(" · thread:t3:target · ", text)
        self.assertEqual(text.count("target"), 1)
        output = subprocess.check_output([LAUNCHER, "seat", "list", "--json"], cwd=self.cwd)
        rows = json.loads(output)["result"]
        owner = next(row for row in rows if row["alias"] == self.target)
        self.assertEqual((owner["provider"], owner["thread"]), ("t3", "target"))
        self.assertEqual(owner["route"], "thread:t3:target")
        self.assertIsNone(rows[0]["provider"])

    def test_t3_caller_does_not_give_a_local_seat_a_thread(self):
        self.run_as("c", "seat", "start", "owner")
        self.assertEqual(self.adapter.thread_provider, "t3")
        self.assertIsNone(self.row("SELECT thread FROM presence WHERE id=?", self.token("c").seat)[0])
        self.run_as("a", "inbox", "ask", self.alias("c"), "check")
        self.sample()
        self.assertFalse(self.calls())

    def test_provider_names_scope_identity_lists_and_sender_exclusion(self):
        self.enterContext(patch.dict(catalog.THREADS, other="tests.test_reach:OtherThreads"))
        self.start()
        self.people["c"] = replace(self.people["b"], thread_provider="other")
        self.run_as("c", "seat", "start", "reviewer")
        self.assertNotEqual(self.token("c").seat, self.seat)
        self.db.execute("UPDATE threads SET project='other'")
        self.age()
        with patch.dict(os.environ, PATH=""):
            self.assertTrue(reach.due(self.db, self.adapter, 120))
        self.sample()
        self.assertEqual(dict(self.db.execute("SELECT provider,availability FROM threads")),
                         {"t3": "dormant", "other": "working"})
        self.assertEqual(self.row("SELECT hint FROM threads WHERE provider='other'")[0], "other target")
        self.assertEqual(self.row("SELECT count(*) FROM thread_polls WHERE project='other'")[0], 2)
        self.assertEqual(self.adapter.routes["other"].threads.lists, ["other"])
        self.assertIn("woke " + self.target, self.run_as("c", "inbox", "ask", self.target, "check"))
        self.assertEqual(thread_state.count("target"), 1)

    def test_discover_and_batch_child_threads_across_projects(self):
        projects = {str(i): f"/clones/trial-{i // 2}" for i in range(6)}
        os.environ["TEST_PROJECTS"] = json.dumps(projects)
        for key in projects:
            self.host.dispatch(("seat", "start", "owner"),
                               instance=replace(self.people["b"], native=key, thread=key, child=True))
        self.age()
        self.db.execute("INSERT INTO thread_polls VALUES('t3','',?,600)", (time.time() + 500,))
        self.sample()
        self.assertEqual(dict(self.db.execute("SELECT thread,project FROM threads")), projects)
        self.assertEqual(self.run_as("a", "seat", "list", "--verbose").count("auto-retired"), 6)
        calls = self.calls()
        self.assertEqual(sum(c[0] == "read" for c in calls), 3)
        self.assertCountEqual([c[1] for c in calls if c[0] == "list"], set(projects.values()))
        self.assertFalse(reach.due(self.db, self.adapter, 120))
        self.age()
        self.sample()
        self.assertCountEqual(self.calls()[len(calls):], [
            ["list", project] for project in set(projects.values())
        ])

    def test_bounded_discovery_prioritizes_mail_and_continues_next_turn(self):
        projects = {str(i): f"/projects/{i}" for i in range(5)}
        os.environ["TEST_PROJECTS"] = json.dumps(projects)
        for key in projects:
            text, _ = self.host.dispatch(("seat", "start", "owner"),
                                         instance=replace(self.people["b"], native=key, thread=key))
        self.run_as("a", "inbox", "ask", text.split()[0], "please reply")
        self.age()
        self.sample()
        self.assertEqual(self.calls()[0][:2], ["read", "4"])
        self.assertEqual(sum(c[0] == "read" for c in self.calls()), reach.MAX_SHOWS)
        self.assertEqual(sum(c[0] == "list" for c in self.calls()), reach.MAX_LISTS)
        self.assertTrue(reach.due(self.db, self.adapter, 120))
        self.sample()
        self.assertFalse(reach.due(self.db, self.adapter, 120))
        self.assertEqual(dict(self.db.execute("SELECT thread,project FROM threads")), projects)
        self.assertEqual(self.run_as("a", "seat", "list", "--verbose").count("auto-retired"), 4)

    def test_known_project_omission_uses_show_and_updates_mapping(self):
        self.start()
        self.db.execute("UPDATE threads SET project='old'")
        os.environ["TEST_PROJECTS"] = json.dumps({"target": "/moved"})
        self.sample()
        self.assertEqual([c[0] for c in self.calls()], ["list", "read"])
        self.assertEqual(self.row("SELECT project FROM threads")[0], "/moved")
        self.assertIn("auto-retired", self.run_as("a", "seat", "list", "--verbose"))

    def test_working_threads_are_checked_before_quiet_projects(self):
        self.start()
        os.environ["TEST_MODE"] = "running"
        self.sample()
        self.age()
        self.sample()
        self.assertEqual(self.row("SELECT delay FROM thread_polls WHERE project='other'")[0], 60)
        os.environ["TEST_MODE"] = "settled"
        self.host.dispatch(("seat", "start", "owner"), instance=replace(self.people["c"], thread_provider="t3", thread="quiet"))
        # An older sample than the working thread's, but not one that is overdue.
        self.db.execute("UPDATE threads SET project='quiet',refreshed_at=?,availability='paused' WHERE thread='quiet'",
                        (time.time() - 300,))
        # Both executions have already been observed. A new request takes priority over either.
        self.db.execute("""UPDATE executions SET dispatch=json_set(dispatch,'$.requested',json('{"from":"t3","model":"m-b","effort":null}'))
                           WHERE id=(SELECT execution FROM seats JOIN threads ON threads.seat=seats.id WHERE thread='quiet')""")
        self.age()
        with patch.object(reach, "MAX_LISTS", 1):
            self.sample()
        self.assertIn("auto-retired", self.run_as("a", "seat", "list", "--verbose"))
        self.assertEqual(self.calls()[-1][1], "other")
        self.assertTrue(reach.due(self.db, self.adapter, 120))

    def test_refresh_error_is_visible_and_redacted_until_success(self):
        self.start(hold=True)
        for command in ("read", "list"):
            with self.subTest(command=command):
                self.age()
                os.environ["TEST_MODE"] = "fail-" + command
                self.sample()
                verb = "show" if command == "read" else command
                message = self.refresh_error(verb)
                roster = self.run_as("a", "seat", "list")
                if command == "read":
                    self.assertIn(message, roster)
                else:
                    self.assertNotIn("refresh failed", roster)
                    self.assertEqual(self.calls()[-1], ["read", "target"])
                logs = self.host.store.root / "logs"
                text = "".join(p.read_text() for p in logs.glob("poll-*.jsonl"))
                self.assertIn(message, text)
                self.assertNotIn("private", roster + text)
                self.age()
                os.environ["TEST_MODE"] = "unsettled"
                self.sample()
                self.assertNotIn("refresh failed", self.run_as("a", "seat", "list"))
                self.assertIsNone(self.token("b").check(self.db)["retired"])

    def test_seat_list_refresh_starts_only_a_detached_thread_duty(self):
        self.start()
        self.db.execute("UPDATE threads SET project='other'")
        self.db.execute("INSERT INTO thread_polls VALUES('t3','other',?,600)", (time.time() + 500,))
        self.host.duties = Duties(self.host)
        self.run_as("a", "seat", "list")
        self.run_as("a", "seat", "list", "--refresh", dry_run=True)
        self.assertFalse(self.host.duties.active)
        self.assertIn("unknown", self.run_as("a", "seat", "list", "--refresh"))
        self.assertEqual(self.host.duties.active["threads"][0].wait(5), 0)
        self.assertIn("auto-retired", self.run_as("a", "seat", "list", "--verbose"))
        self.assertEqual(self.calls(), [["list", "other"]])

    def test_detached_refresh_retirement_wake_and_same_process_resume(self):
        self.start()
        old = self.token("b")
        for cmd in [("seat", "list"), ("report", self.target), ("inbox",)]:
            self.run_as("a", *cmd)
        self.assertEqual(self.calls(), [])
        os.environ["DETACHED"] = "1"
        duties = Duties(self.host)
        duties.turn(foreground=True)
        self.assertEqual(duties.active["threads"][0].wait(5), 0)
        self.assertEqual(self.calls(), [["read", "target"]])
        self.assertIn("auto-retired", self.run_as("a", "seat", "list", "--verbose"))
        row = self.row("SELECT * FROM threads")
        self.assertEqual((row["settled_at"], row["archived"]), ("yesterday", 0))
        self.assertTrue(row["refreshed_at"])
        del os.environ["DETACHED"]
        receipt = self.run_as("a", "inbox", "ask", self.target, "private text")
        self.assertIn(f"woke {self.target} (auto-retired) (T3 thread target)", receipt)
        self.assertEqual(self.row("SELECT active_run FROM threads")[0], "next")
        self.run_as("a", "inbox", "send", self.target, "also private")
        self.assertEqual([c[0] for c in self.calls()], ["read", "read", "send", "read"])
        self.assertNotIn("private", str(self.calls()))
        self.assertIn("1 pending", self.calls()[2][-1])
        self.assertIn("private text", self.run_as("b", "inbox"))
        self.assertEqual(self.token("b").seat, old.seat)
        with self.assertRaisesRegex(Failure, "FENCED"):
            old.check(self.db)

    def idle_holder(self):
        """A claim holder with a live harness process. Its thread was never read."""
        self.start(hold=True)
        self.db.execute("UPDATE seats SET last_seen=? WHERE id=?", (time.time() - 420, self.seat))

    def plain(self):
        return self.run_as("a", "inbox", "send", "issue:7", "Fixes pushed", "--local")

    def test_receipt_gives_the_stored_state_of_each_claim_holder(self):
        self.idle_holder()
        silent = f"{self.target} · not woken · "
        hint = " · wake with T3 tool t3_thread_send thread=target"
        later = "AOS wakes it when its thread is idle"
        for availability, age, expected in (
            (None, None, silent + "state unknown · " + later),
            ("working", 90, silent + "state unknown · " + later),
            ("working", 0, "busy " + self.target),
            ("paused", 0, silent + "thread paused" + hint),
            ("idle-unsettled", 0, silent + "idle unsettled thread without confirmed harness exit after grace" + hint),
            ("archived", 0, silent + "thread archived · reassign its work"),
        ):
            with self.subTest(availability=availability, age=age):
                self.db.execute("UPDATE threads SET availability=?,refreshed_at=?",
                                (availability, None if age is None else time.time() - age))
                self.assertTrue(self.plain().endswith(" · " + expected))
        # An urgent message that finds no wake route is not silent either.
        self.db.execute("UPDATE threads SET availability=NULL,refreshed_at=NULL")
        for verb in ("send", "ask"):
            self.assertIn(silent + "state unknown · " + later, self.run_as("a", "inbox", verb, self.target, "ready?"))
        self.db.execute("UPDATE seats SET last_seen=? WHERE id=?", (time.time(), self.seat))
        self.assertIn("busy " + self.target, self.plain())
        self.assertFalse(self.calls())

    def test_receipt_reports_immediate_wake_for_claimed_topic(self):
        self.idle_holder()
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=?", (time.time(),))
        self.assertIn("woke " + self.target, self.plain())

    def test_receipt_promises_no_wake_that_cannot_happen(self):
        self.idle_holder()
        self.layers["runtime"]["wake"] = "off"
        self.assertIn(f"{self.target} · not woken · wake off · wake with T3 tool", self.plain())
        self.layers["runtime"]["wake"] = "auto"
        with patch.dict(os.environ, PATH=""), patch.object(self.adapter, "for_provider", return_value=None):
            self.assertIn(f"{self.target} · not woken · thread provider unavailable (t3)", self.plain())
        self.assertFalse(self.calls())

    def test_receipt_covers_readers_waiters_local_seats_and_edits(self):
        from aos.core import claims

        self.idle_holder()
        self.people["c"] = replace(self.people["c"], thread_provider="t3", thread="reader")
        reader = self.run_as("c", "seat", "start", "reviewer").split()[0]
        local = self.run_as("d", "seat", "start", "reviewer").split()[0]
        for name in "cd":
            self.run_as(name, "inbox", "follow", "issue:7", "--until", "closed")
        self.db.execute("UPDATE seats SET last_seen=1 WHERE alias IN (?,?)", (reader, local))
        self.db.execute("INSERT INTO waits VALUES(?,?,1,'live',?,?,?)",
                        (self.seat, self.token("b").execution, claims.identity(), claims.BOOT, time.monotonic() + 60))
        note = self.plain()
        self.assertIn("listening " + self.target, note)
        self.assertIn(f"{reader} · not woken · for information only · wake with T3 tool t3_thread_send thread=reader", note)
        self.assertIn(f"{local} · not woken · no thread to wake", note)
        self.db.execute("DELETE FROM waits")
        self.assertIn(f"{self.target} · not woken · an edit sends no wake",
                      self.run_as("a", "inbox", "edit", note.split()[0], "Fixes pushed again"))
        self.assertFalse(self.calls())

    def test_receipt_groups_recipients_with_the_same_result(self):
        aliases = []
        for name in "bcd":
            self.people[name] = replace(self.people[name], thread="", thread_provider="")
            aliases.append(self.run_as(name, "seat", "start", "owner").split()[0])
            self.run_as(name, "inbox", "follow", "issue:7", "--until", "closed")
        self.db.execute("UPDATE seats SET last_seen=1 WHERE role='owner'")
        text = self.plain()
        self.assertEqual(text.count("no thread to wake"), 1)
        self.assertIn(", ".join(aliases) + " · not woken · no thread to wake", text)
        for alias in aliases:
            self.assertEqual(text.count(alias), 1)

    def test_finished_seat_retires_after_each_follow_up(self):
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "designer").split()[2]
        self.run_as("b", "seat", "start", "designer", "--assignment", key)
        self.run_as("b", "board", "complete", key)
        seat = self.token("b").seat
        alias = self.alias("b")
        for turn in range(4):
            with self.subTest(turn=turn):
                if turn:
                    if turn == 2:
                        os.environ["TEST_MODE"] = "quick"
                        self.run_as("a", "inbox", "send", alias, "For information")
                    page = self.run_as("b", "seat", "start", "designer")
                    self.assertEqual(self.token("b").seat, seat)
                    if turn == 2:
                        self.assertIn("For information", page)
                self.db.execute("UPDATE thread_polls SET due=0")
                reach.refresh(self.host.store, self.adapter, 0)
                self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
                self.assertIsNotNone(self.row("SELECT retired FROM seats WHERE id=?", seat)[0])

    def check_shown_reply(self, kind):
        self.start()
        ref = self.posting("b", kind, self.alias("a"), "Ready")
        self.run_as("a", "inbox", "reply", ref, "Thanks, merged")
        self.assertIn("Thanks, merged", self.run_as("b", "inbox"))
        reach.refresh(self.host.store, self.adapter, 0)
        self.assertIsNotNone(self.row("SELECT retired FROM seats WHERE id=?", self.seat)[0])
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))

    def test_shown_reply_allows_retirement(self):
        self.check_shown_reply("send")

    def test_shown_answer_allows_retirement(self):
        self.check_shown_reply("ask")

    def test_cancelled_turn_keeps_shown_mail(self):
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        self.start()
        with patch.object(reach, "deliver", return_value=[]):
            self.run_as("a", "inbox", "send", self.target, "Fix lint")
        self.assertIn("Fix lint", self.run_as("b", "inbox"))
        os.environ["TEST_MODE"] = "cancelled"
        reach.refresh(self.host.store, self.adapter, 0)
        self.assertIn("STRANDED " + self.target + " · cancelled", self.run_as("a", "inbox"))
        self.assertIsNone(self.row("SELECT closed FROM obligations WHERE seat=?", self.seat)[0])

    def test_releasing_one_shown_message_preserves_alert_for_unread_mail(self):
        os.environ["TEST_MODE"] = "quick"
        self.start()
        self.run_as("a", "inbox", "send", self.target, "First")
        self.assertIn("First", self.run_as("b", "inbox"))
        self.run_as("a", "inbox", "send", self.target, "Second")
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=1")
        self.host.store.write(lambda tx: waits.supervise(tx, self.seat, 0))
        self.assertIsNotNone(self.row("SELECT deaf_since FROM seats WHERE id=?", self.seat)[0])
        reach.refresh(self.host.store, self.adapter, 0)
        self.assertEqual(self.row("SELECT count(*) FROM obligations WHERE seat=? AND closed='released'", self.seat)[0], 1)
        self.assertEqual(self.run_as("a", "inbox").count("STRANDED " + self.target), 1)

    def test_background_wait_needs_later_activity_before_release(self):
        os.environ["TEST_MODE"] = "quick"
        self.start()
        self.run_as("a", "inbox", "send", self.target, "Check build")
        self.assertIn("Check build", self.run_as("b", "inbox", "--wait", "--timeout", "1", "--batch-window", "0"))
        reach.refresh(self.host.store, self.adapter, 0)
        self.assertIn("STRANDED " + self.target, self.run_as("a", "inbox"))
        self.assertIn("Check build", self.run_as("b", "inbox"))
        self.db.execute("UPDATE thread_polls SET due=0")
        reach.refresh(self.host.store, self.adapter, 0)
        self.assertIsNotNone(self.row("SELECT retired FROM seats WHERE id=?", self.seat)[0])

    def check_dormant(self, alerts=1):
        for _ in range(2):
            self.age()
            self.sample()
            waits.duties(self.host.store, 120)
        self.assertIsNone(self.token("b").check(self.db)["retired"])
        self.assertEqual(self.run_as("a", "inbox").count("STRANDED " + self.target), alerts)

    def test_dormant_seat_with_active_child_stays_quiet(self):
        self.start()
        self.run_as("c", "seat", "start", "reviewer", "--return-to", self.target)
        self.check_dormant(alerts=0)

    def test_dormant_seat_with_open_follow_stays_quiet(self):
        self.start()
        self.run_as("b", "inbox", "follow", "pr:8", "--until", "merged")
        self.check_dormant(alerts=0)

    def test_dormant_seat_with_claim_alerts_once(self):
        self.start(hold=True)
        self.check_dormant()

    def test_retirement_ends_unread_alert_and_supervisor_deaf_finding(self):
        self.start(hold=True)
        self.sample()
        supervisor = self.token("a").seat
        finding = self.alias("a") + " deaf"

        def age_supervisor():
            self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (supervisor,))
            self.db.execute("UPDATE obligations SET opened=1 WHERE seat=?", (supervisor,))

        age_supervisor()
        self.assertIn(finding, self.problems())
        self.run_as("a", "seat", "retire", self.target)
        age_supervisor()
        self.assertNotIn(finding, self.problems())
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertIsNone(self.row("SELECT acknowledged FROM obligations WHERE seat=?", supervisor)[0])

    def test_supervisors_last_open_item_was_the_alert(self):
        self.start(hold=True)
        supervisor = self.token("a").seat
        self.run_as("c", "seat", "start", "director")
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (supervisor,))
        warning = "open work, no waiter"
        for _ in range(3):
            self.age()
            self.sample()
            self.db.execute("UPDATE obligations SET opened=1 WHERE seat=?", (supervisor,))
            waits.duties(self.host.store, 120)
            self.assertIn(warning, self.run_as("c", "inbox"))
            self.run_as("b", "inbox")
        self.assertEqual(self.row("SELECT count(*) FROM mail WHERE instr(title,?)", warning)[0], 1)
        self.db.execute("UPDATE maintenance SET probe_due=0")
        self.db.execute("UPDATE seats SET probed=0 WHERE id=?", (supervisor,))
        waits.duties(self.host.store, 120)
        self.assertNotIn(warning, self.run_as("c", "inbox"))
        self.assertIsNone(self.token("a").check(self.db)["deaf_since"])

    def test_acknowledged_alert_keeps_its_ack(self):
        self.start(hold=True)
        self.check_dormant()
        number = self.row("SELECT number FROM messages WHERE topic=?", "system:" + self.token("a").seat)[0]
        self.run_as("a", "ack", f"m{number}")
        self.run_as("b", "inbox")
        self.assertEqual(self.row("SELECT closed FROM obligations WHERE seat=?", self.token("a").seat)[0], "ack")

    def test_last_open_mail_expires(self):
        self.start()
        self.db.execute("DELETE FROM threads WHERE seat=?", (self.seat,))
        self.posting("a", "send", self.target, "Check this")
        self.db.execute("UPDATE obligations SET opened=1 WHERE seat=?", (self.seat,))
        self.host.store.write(lambda tx: waits.supervise(tx, self.seat, 120))
        self.assertIn("open work, no waiter", self.run_as("a", "inbox"))
        self.db.execute("UPDATE obligations SET expires=1 WHERE seat=?", (self.seat,))
        self.host.store.write(lambda tx: mail.expire(tx, time.time()))
        self.assertNotIn("open work, no waiter", self.run_as("a", "inbox"))

    def test_seat_without_a_role_retires_after_its_thread_settles(self):
        self.start()
        self.db.execute("UPDATE seats SET role=NULL WHERE id=?", (self.seat,))
        os.environ["TEST_MODE"] = "unsettled"
        self.sample()
        state = "SELECT s.retired,t.availability FROM seats s JOIN threads t ON t.seat=s.id WHERE s.id=?"
        self.assertEqual(tuple(self.row(state, self.seat)), (None, "idle-unsettled"))
        os.environ["TEST_MODE"] = "settled"
        self.age()
        self.sample()
        retired, availability = self.row(state, self.seat)
        self.assertIsNotNone(retired)
        self.assertEqual(availability, "dormant")
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        # Unlike a seat with a role, nothing can wake it, so its thread is not read again.
        self.age()
        self.assertFalse(reach.due(self.db, self.adapter, 120))

    def test_auto_retirement_ends_alert(self):
        self.start()
        os.environ["TEST_MODE"] = "question"
        self.sample()
        self.assertIn("STRANDED", self.run_as("a", "inbox"))
        os.environ["TEST_MODE"] = "settled"
        self.age()
        self.sample()
        self.assertIsNotNone(self.row("SELECT retired FROM seats WHERE id=?", self.seat)[0])
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))

    def test_resuming_then_stalling_again_opens_a_new_notice(self):
        self.start(hold=True)
        self.check_dormant()
        self.run_as("b", "inbox")
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.check_dormant()
        self.assertEqual(self.row("SELECT count(*) FROM mail WHERE title LIKE 'STRANDED %'")[0], 2)

    def stall_again(self):
        """The seat takes a turn and goes idle with the same open work."""
        self.run_as("b", "inbox")
        self.check_dormant_count()
        return self.row("SELECT count(*) FROM mail WHERE title LIKE 'STRANDED %'")[0]

    def check_dormant_count(self):
        for _ in range(2):
            self.age()
            self.sample()
            waits.duties(self.host.store, 120)

    def acknowledge_alert(self):
        number = self.row("""SELECT g.number FROM mail m JOIN messages g ON g.id=m.subject
                             WHERE m.title LIKE 'STRANDED %' ORDER BY m.created DESC LIMIT 1""")[0]
        self.run_as("a", "inbox")
        self.run_as("a", "ack", f"m{number}")
        self.assertEqual(self.row("""SELECT o.closed FROM obligations o JOIN messages g ON g.id=o.subject
                                     WHERE g.number=?""", number)[0], "ack")

    def test_acknowledged_dormant_alert_waits_before_it_repeats(self):
        self.start(hold=True)
        self.check_dormant()
        self.acknowledge_alert()
        self.assertEqual(self.stall_again(), 1)
        self.assertEqual(self.stall_again(), 1)
        self.assertIsNone(self.token("b").check(self.db)["deaf_since"])
        # The alert is late, not lost. No turn of the seat is necessary.
        self.db.execute("UPDATE obligations SET closed_at=closed_at-? WHERE closed='ack'", (waits.ALERT_REPEAT,))
        self.check_dormant()
        self.assertEqual(self.row("SELECT count(*) FROM mail WHERE title LIKE 'STRANDED %'")[0], 2)

    def quiet(self):
        row = self.row("SELECT * FROM presence WHERE id=?", self.seat)
        return waits.acknowledged(self.host.store, row, time.time())

    def test_acknowledged_alert_repeats_at_once_after_new_work(self):
        self.start(hold=True)
        self.check_dormant()
        self.acknowledge_alert()
        self.assertEqual(self.stall_again(), 1)
        self.db.execute("UPDATE assignments SET updated=? WHERE claimant=?", (time.time(), self.seat))
        self.assertEqual(self.stall_again(), 2)

    def test_acknowledged_alert_repeats_at_once_for_a_new_supervisor(self):
        self.start(hold=True)
        self.check_dormant()
        self.acknowledge_alert()
        self.run_as("c", "seat", "start", "coordinator")
        self.db.execute("UPDATE seats SET parent=? WHERE id=?", (self.token("c").seat, self.seat))
        self.assertEqual(self.stall_again(), 2)

    def test_acknowledged_alert_does_not_hide_a_new_question(self):
        self.start(hold=True)
        self.check_dormant()
        self.acknowledge_alert()
        self.assertTrue(self.quiet())
        self.run_as("a", "inbox", "ask", self.target, "Is it ready?")
        self.run_as("b", "inbox")
        self.db.execute("UPDATE threads SET availability='dormant',status='completed',wake_error=NULL")
        self.assertFalse(self.quiet())
        self.db.execute("UPDATE obligations SET closed='acted' WHERE needs_response")
        self.assertTrue(self.quiet())

    def test_acknowledged_alert_does_not_hide_a_failed_run_or_wake(self):
        self.start(hold=True)
        self.check_dormant()
        self.acknowledge_alert()
        self.assertEqual(self.stall_again(), 1)
        self.assertTrue(self.quiet())
        self.db.execute("UPDATE threads SET status='failed'")
        self.assertFalse(self.quiet())
        self.db.execute("UPDATE threads SET status='completed',wake_error='lost'")
        self.assertFalse(self.quiet())

    def test_acknowledged_seat_does_not_block_the_check_of_other_seats(self):
        self.start(hold=True)
        self.check_dormant()
        self.acknowledge_alert()
        self.assertEqual(self.stall_again(), 1)
        other = self.run_as("a", "board", "assign", "issue:8", "--role", "owner").split()[2]
        self.run_as("c", "seat", "start", "owner", "--assignment", other)
        self.db.execute("DELETE FROM threads WHERE seat=?", (self.token("c").seat,))
        self.db.execute("UPDATE seats SET last_seen=1 WHERE role='owner'")
        for _ in range(3):
            waits.duties(self.host.store, 120)
        self.assertIsNotNone(self.token("c").check(self.db)["deaf_since"])
        self.assertIsNone(self.token("b").check(self.db)["deaf_since"])

    def test_supervisor_completes_last_claim(self):
        self.start(hold=True)
        self.check_dormant()
        key = self.row("SELECT id FROM assignments WHERE claimant=?", self.seat)[0]
        self.run_as("a", "board", "complete", key)
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertIsNone(self.token("b").check(self.db)["deaf_since"])

    def test_takeover_ends_legacy_alerts_only_for_exact_alias(self):
        self.start()
        supervisor = self.token("a").seat
        titles = [
            f"STRANDED {self.target} · dormant · reassign its work",
            f"{self.target} · claimed work, no waiter · check progress",
            f"STRANDED {self.target}9 · dormant · reassign its work",
            f"Duplicate instance on {self.target} · execution 1",
        ]
        for title in titles:
            self.host.store.write(lambda tx: mail.notice(tx, supervisor, title))
        self.run_as("c", "seat", "takeover", self.target)
        page = self.run_as("a", "inbox")
        for title in titles[:2]:
            self.assertNotIn(title, page)
        for title in titles[2:]:
            self.assertIn(title, page)
        self.assertIn("Takeover on " + self.target, page)

    def test_return_to_work_ends_notice_at_retired_supervisor(self):
        self.start(hold=True)
        self.check_dormant()
        old = self.token("a").seat
        self.run_as("a", "seat", "retire")
        self.run_as("c", "seat", "start", "director")
        self.run_as("b", "inbox")
        self.assertEqual(self.row("SELECT closed FROM obligations WHERE seat=?", old)[0], "acted")
        self.assertNotIn("STRANDED", self.run_as("c", "inbox"))

    def test_question_received_while_retired_still_needs_an_answer(self):
        self.start()
        self.sample()
        self.assertIsNotNone(self.row("SELECT retired FROM seats WHERE id=?", self.seat)[0])
        os.environ["TEST_MODE"] = "quick"
        self.run_as("a", "inbox", "ask", self.target, "Ready?")
        self.assertIn(self.target, self.run_as("a", "seat", "list"))
        self.assertIn("Ready?", self.run_as("b", "seat", "start", "owner"))
        self.check_dormant()

    def test_settled_claim_alert_and_wake(self):
        self.start(hold=True)
        waits.duties(self.host.store, 120)
        self.sample()
        for text in [self.run_as("a", "seat", "list"), self.run_as("a", "report", self.target),
                     self.run_as("a", "inbox", "--wait", "--timeout", "0.1", "--batch-window", "0")]:
            self.assertIn("dormant", text)
            self.assertIn("t3_thread_send thread=target", text)
        self.assertIn("STRANDED " + self.target, self.run_as("a", "inbox"))
        self.assertIn("woke " + self.target, self.run_as("a", "inbox", "send", self.target, "wake"))
        self.assertIn("working · thread target", self.run_as("a", "report", self.target))

    def test_unsettled_restart_alert_once_and_wake(self):
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        self.start(hold=True)
        self.db.execute("UPDATE seats SET parent=NULL WHERE id=?", (self.seat,))
        os.environ["TEST_MODE"] = "unsettled"
        self.sample()
        self.age()
        self.sample()
        waits.duties(self.host.store, 120)
        alert = self.run_as("a", "inbox")
        self.assertEqual(alert.count("STRANDED " + self.target), 1)
        self.assertIn("reassign its work", alert)
        self.assertNotIn("t3_thread_send", alert)
        self.db.execute("UPDATE seats SET parent=? WHERE id=?", (self.token("a").seat, self.seat))
        os.environ["TEST_MODE"] = "running"
        self.age()
        self.sample()
        self.assertIsNone(self.row("SELECT deaf_since FROM seats WHERE id=?", self.seat)[0])
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        os.environ["TEST_MODE"] = "unsettled"
        self.age()
        self.sample()
        self.assertIn("t3_thread_send thread=target", self.run_as("a", "inbox"))
        text = self.run_as("a", "inbox", "ask", self.target, "please respond")
        self.assertIn("woke " + self.target, text)
        self.assertEqual([c[0] for c in self.calls()][-3:], ["read", "send", "read"])

    def test_unsettled_live_process_saves_with_hint(self):
        self.start(hold=True)
        os.environ["TEST_MODE"] = "unsettled"
        self.sample()
        waits.duties(self.host.store, 120)
        roster = self.run_as("a", "seat", "list")
        self.assertIn("idle-unsettled · thread ", roster)
        self.assertEqual(roster.count("target"), 1)
        text = self.run_as("a", "inbox", "ask", self.target, "please respond")
        self.assertIn("not woken", text)
        self.assertIn("t3_thread_send thread=target", text)
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertNotIn("send", [c[0] for c in self.calls()])

    def test_unsettled_question_wake_requires_grace_and_fresh_sample(self):
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        self.start()
        os.environ["TEST_MODE"] = "unsettled"
        self.sample()
        self.db.execute("UPDATE seats SET last_seen=? WHERE id=?", (time.time(), self.seat))
        text = self.run_as("a", "inbox", "ask", self.target, "please respond")
        self.assertIn("not woken", text)
        self.assertNotIn("send", [c[0] for c in self.calls()])
        self.age()
        self.db.execute("UPDATE threads SET refreshed_at=1")
        waits.duties(self.host.store, 120)
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertIn("woke " + self.target, " ".join(self.sample_and_deliver()))
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))

    def test_restart_cancelled_turn_alerts_once_without_a_wake(self):
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        self.start(hold=True)
        os.environ["TEST_MODE"] = "cancelled"
        for _ in range(2):
            self.age()
            self.sample()
            waits.duties(self.host.store, 120)
        self.assertEqual(self.run_as("a", "inbox").count(f"STRANDED {self.target} · cancelled"), 1)
        text = self.run_as("a", "inbox", "ask", self.target, "please respond")
        self.assertIn("not woken · last turn cancelled", text)
        self.assertIn("t3_thread_send thread=target", text)
        self.assertNotIn("send", [c[0] for c in self.calls()])
        self.assertIsNone(self.token("b").check(self.db)["retired"])

    def test_cancelled_live_process_and_deliberate_pauses_stay_quiet(self):
        for mode, process in (("cancelled", None), ("interrupted", "old/ns/1/1"), ("snoozed", "old/ns/1/1")):
            with self.subTest(mode=mode):
                if process:
                    self.db.execute("UPDATE executions SET instance=json_set(instance,'$[1]',?) WHERE seat=?",
                                    (process, self.seat))
                else:
                    self.start(hold=True)
                os.environ["TEST_MODE"] = mode
                self.age()
                self.sample()
                waits.duties(self.host.store, 120)
                self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
                self.run_as("a", "inbox", "ask", self.target, "please respond")
                self.assertNotIn("send", [c[0] for c in self.calls()])

    def test_auto_retired_seat_with_unsettled_thread_wakes_from_cached_state(self):
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        self.start()
        self.sample()
        self.db.execute("UPDATE threads SET availability='idle-unsettled'")
        os.environ["TEST_MODE"] = "unsettled"
        text = self.run_as("a", "inbox", "ask", self.target, "please respond")
        self.assertIn("woke " + self.target, text)

    def test_unsettled_stale_sample_and_background_do_not_alert(self):
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        self.start(hold=True)
        self.db.execute("UPDATE threads SET availability='idle-unsettled',refreshed_at=1")
        waits.duties(self.host.store, 120)
        os.environ["TEST_MODE"] = "background"
        text = self.run_as("a", "inbox", "ask", self.target, "please respond")
        self.assertIn("thread paused", text)
        waits.duties(self.host.store, 120)
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertNotIn("send", [c[0] for c in self.calls()])

    def test_dead_process_with_unsettled_thread_and_missing_tool(self):
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        self.start()
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (self.seat,))
        os.environ["TEST_MODE"] = "unsettled"
        self.sample()
        waits.duties(self.host.store, 120)
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        roster = self.run_as("a", "seat", "list")
        self.assertIn("wakeable-unsettled · thread ", roster)
        self.assertEqual(roster.count("target"), 1)
        self.age()
        before = self.row("SELECT * FROM threads")
        with patch.dict(os.environ, PATH=""):
            self.sample()
            self.assertEqual(self.row("SELECT * FROM threads"), before)
            self.host.store.write(lambda tx: waits.retire_idle(tx, self.seat, time.time()))
            self.assertIsNone(self.token("b").check(self.db)["retired"])

    def test_bounded_refresh_and_failure_backoff(self):
        ids = [str(i) for i in range(45)]
        os.environ["LIST_IDS"] = " ".join(ids)
        for i in ids:
            self.host.dispatch(("seat", "start", "owner"),
                               instance=replace(self.people["b"], native=i, thread=i))
        self.sample()
        self.assertFalse(self.calls())
        self.age()
        self.sample()
        self.sample()
        self.assertEqual([c[0] for c in self.calls()], ["read", "list"])
        self.assertEqual(self.row("SELECT count(*) FROM seats WHERE retired IS NOT NULL")[0], 45)
        self.assertGreater(self.row("SELECT due FROM thread_polls")[0], time.time() + 50)
        for expected in [120, 240, 480, 600, 600]:
            self.age()
            self.sample()
            self.assertEqual(self.row("SELECT delay FROM thread_polls")[0], expected)
        os.environ["TEST_MODE"] = "fail-list"
        self.age()
        self.sample()
        self.assertEqual(self.row("SELECT count(*) FROM threads WHERE status='unknown'")[0], 45 - reach.MAX_SHOWS)
        self.assertEqual([c[0] for c in self.calls()[-4:]], ["list", "read", "read", "read"])

    def test_list_timeout_rotates_reads_across_batches_and_retries(self):
        for i in range(7):
            self.host.dispatch(("seat", "start", "owner"),
                               instance=replace(self.people["b"], native=str(i), thread=str(i)))
        self.start(hold=True)
        self.db.execute("UPDATE threads SET project='other', refreshed_at=1")
        os.environ["TEST_MODE"] = "running"
        with (
            patch.object(reach, "BATCH", 4),
            patch.object(self.adapter.threads, "using_mcp", return_value=False),
            patch.object(self.adapter, "summaries", side_effect=T3Error("T3 list timed out")) as listing,
        ):
            # One claim per poll leaves two reads for the seven other seats.
            for _ in range(4):
                self.age()
                before = len(self.calls())
                self.sample()
                self.assertLessEqual(len(self.calls()) - before, reach.MAX_SHOWS)
            listing.assert_called_once_with("other", 20)
            self.assertEqual(self.calls()[0], ["read", "target"])
            self.assertEqual(self.row("SELECT count(*) FROM threads WHERE availability='working'")[0], 8)
            self.db.execute("UPDATE leases SET until=0 WHERE kind='list:t3'")
            self.age()
            self.sample()
            self.assertEqual(listing.call_count, 2)

    def test_claims_share_reads_with_older_retired_seats(self):
        for i in range(10):
            self.host.dispatch(("seat", "start", "owner"),
                               instance=replace(self.people["b"], native=str(i), thread=str(i)))
        self.age()
        self.db.execute("UPDATE threads SET project='other', refreshed_at=100-cast(thread AS INTEGER)")
        self.db.execute("UPDATE seats SET retired=1 WHERE id IN (SELECT seat FROM threads WHERE thread>='6')")
        self.db.execute("""INSERT INTO assignments(id,claimant,status)
                           SELECT thread,seat,'claimed' FROM threads WHERE thread<'6'""")
        os.environ["TEST_MODE"] = "running"
        with patch.object(self.adapter.threads, "using_mcp", return_value=False), patch.object(
            self.adapter, "summaries", side_effect=T3Error("T3 list timed out")
        ) as listing:
            for _ in range(3):
                self.age()
                self.sample()
            self.assertEqual(listing.call_count, 1)
        self.assertEqual([c[1] for c in self.calls() if c[1] < "6"], list("543210"))
        self.assertEqual([c[1] for c in self.calls() if c[1] >= "6"], list("987"))
        self.assertIn("list paused", self.row("SELECT restriction FROM threads WHERE thread='6'")[0])
        self.assertEqual(self.row("SELECT count(*) FROM threads WHERE availability='working'")[0], 9)

    def test_seats_with_mail_do_not_take_every_read(self):
        """A list omits settled threads, so each needs its own read."""
        for i in range(8):
            self.host.dispatch(("seat", "start", "owner"),
                               instance=replace(self.people["b"], native=str(i), thread=str(i)))
        for i in "34":
            alias = self.row("SELECT alias FROM seats JOIN threads ON seat=id WHERE thread=?", i)[0]
            self.run_as("a", "inbox", "ask", alias, "please reply")
        self.db.execute("""INSERT INTO assignments(id,claimant,status)
                           SELECT thread,seat,'claimed' FROM threads WHERE thread<'3'""")
        self.db.execute("UPDATE seats SET retired=1 WHERE id IN (SELECT seat FROM threads WHERE thread>='6')")
        for paused in (False, True):
            with self.subTest(paused=paused):
                now = time.time()
                self.db.execute("UPDATE threads SET project='other',refreshed_at=?", (now - 60,))
                self.db.execute("UPDATE threads SET refreshed_at=? WHERE thread='5'", (now - 700,))
                self.db.execute("UPDATE threads SET refreshed_at=1 WHERE thread>='6'")
                if paused:
                    self.db.execute("INSERT INTO leases VALUES('list:t3','other','x',?,?,1)",
                                    (reach.claims.BOOT, time.monotonic() + 600))
                os.environ["TEST_MODE"] = "running"
                before = len(self.calls())
                with patch.object(self.adapter.threads, "using_mcp", return_value=False), \
                        patch.object(self.adapter, "summaries", return_value={}):
                    self.age()
                    self.sample()
                    first = [c[1] for c in self.calls()[before:]]
                    self.assertEqual(len(first), reach.MAX_SHOWS)
                    self.assertEqual(first[2], "5")
                    if not paused:
                        # Nobody is overdue now, so mail goes first again.
                        self.age()
                        self.sample()
                        self.assertIn(self.calls()[-1][1], ("3", "4"))

    def test_short_list_budget_and_protocol_errors_do_not_pause_listing(self):
        self.start(hold=True)
        self.db.execute("UPDATE threads SET project='other'")
        os.environ["TEST_MODE"] = "running"
        with patch.object(self.adapter, "summaries", side_effect=[
            T3Error("T3 list timed out"), T3Error("T3 MCP protocol error")
        ]) as listing:
            reach.refresh(self.host.store, self.adapter, 120, started_at=time.monotonic()-30)
            self.assertLess(listing.call_args.args[1], 20)
            self.age()
            self.sample()
            self.assertEqual(listing.call_count, 2)
            self.assertIsNone(self.row("SELECT 1 FROM leases WHERE kind='list:t3'"))
        self.age()
        self.sample()
        self.assertEqual(self.calls()[-1], ["list", "other"])

    def test_prolonged_show_timeouts_warn_once_and_allow_later_stall(self):
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        self.start(hold=True)
        self.db.execute("UPDATE threads SET project='other'")
        warning = "claimed work · state unknown · check T3"
        with patch.object(self.adapter, "summaries", side_effect=T3Error("T3 list timed out")), patch.object(
            self.adapter, "observe", side_effect=T3Error("T3 show timed out")
        ) as show:
            self.db.execute("UPDATE seats SET last_seen=? WHERE id=?", (time.time()-300, self.seat))
            self.sample()
            self.assertNotIn(warning, self.run_as("a", "inbox"))
            for _ in range(3):
                self.age()
                self.sample()
                waits.duties(self.host.store, 120)
            self.assertEqual([call.args for call in show.call_args_list], [("target", 4)] * 4)
        self.assertEqual(self.run_as("a", "inbox").count(warning), 1)
        self.assertIsNone(self.row("SELECT deaf_since FROM seats WHERE id=?", self.seat)[0])
        problems = self.problems()
        self.assertIn(f"{self.target} {warning}", problems)
        self.age()
        self.sample()
        self.assertIn(warning, self.run_as("a", "inbox"))
        self.assertIn("STRANDED " + self.target, self.run_as("a", "inbox"))
        key = self.row("SELECT id FROM assignments WHERE claimant=?", self.seat)[0]
        self.run_as("a", "board", "complete", key)
        self.assertNotIn(warning, self.run_as("a", "inbox"))

    def test_ask_verifies_and_wakes_after_failed_refresh(self):
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        self.start()
        os.environ["TEST_MODE"] = "fail-read"
        self.sample()
        os.environ["TEST_MODE"] = "settled"
        receipt = self.run_as("a", "inbox", "ask", self.target, "check")
        self.assertIn("woke " + self.target, receipt)
        self.assertEqual([c[0] for c in self.calls()], ["read", "read", "send", "read"])

    def test_ask_never_wakes_a_retired_seat_after_failed_refresh(self):
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        self.start()
        os.environ["TEST_MODE"] = "fail-read"
        self.sample()
        self.db.execute("UPDATE seats SET retired=? WHERE id=?", (time.time(), self.seat))
        os.environ["TEST_MODE"] = "settled"
        with contextlib.suppress(Failure):
            receipt = self.run_as("a", "inbox", "ask", self.target, "check")
            self.assertNotIn("woke " + self.target, receipt)
            self.assertIn(self.target + " · not woken · retired", receipt)
        self.assertNotIn("send", [c[0] for c in self.calls()])

    def test_one_failed_refresh_of_a_busy_seat_is_silent(self):
        self.start(hold=True)
        os.environ["TEST_MODE"] = "running"
        self.sample()

        def outage():
            self.age()
            with patch.object(self.adapter, "summaries", side_effect=T3Error("T3 list exit 1")), patch.object(
                self.adapter, "observe", side_effect=T3Error("T3 show exit 1")
            ):
                self.sample()
            self.assertIsNone(self.row("SELECT availability FROM threads")[0])
            problems = self.problems()
            return self.run_as("a", "inbox").count("state unknown"), str(problems).count("state unknown")

        for _ in range(2):
            self.assertEqual(outage(), (0, 0))
            self.age()
            self.sample()
            self.assertEqual(self.row("SELECT availability FROM threads")[0], "working")
        outage()
        self.assertEqual(outage(), (1, 1))
        self.age()
        self.sample()
        self.assertEqual(self.row("SELECT availability FROM threads")[0], "working")
        self.assertIn("state unknown", self.run_as("a", "inbox"))
        self.assertEqual(outage(), (1, 1))
        self.assertEqual(outage(), (1, 1))
        self.assertEqual(self.row("SELECT count(*) FROM mail WHERE instr(title,'state unknown')")[0], 1)
        self.run_as("b", "inbox")
        self.assertNotIn("state unknown", self.run_as("a", "inbox"))

    def test_unknown_state_adds_no_warning_to_an_alerted_seat(self):
        self.start(hold=True)
        os.environ["TEST_MODE"] = "fail-read"
        self.db.execute("UPDATE seats SET deaf_since=? WHERE id=?", (time.time(), self.seat))
        for _ in range(3):
            self.age()
            self.sample()
        self.assertNotIn("state unknown", self.run_as("a", "inbox"))

    def test_failed_refresh_defers_claim_alert_until_observed_stall(self):
        self.start(hold=True)
        self.db.execute("UPDATE threads SET project='other'")
        with patch.object(self.adapter, "summaries", side_effect=TimeoutError):
            os.environ["TEST_MODE"] = "fail-read"
            self.sample()
        for gone in (False, True):
            with patch("aos.core.seats.gone", return_value=gone):
                waits.duties(self.host.store, 120)
                self.host.store.write(lambda tx: waits.supervise(tx, self.seat, 120))
                self.assertEqual(waits.health(self.db, self.seat, 120), "unknown")
                report = self.run_as("a", "report", self.target)
                self.assertIn("unknown", report)
                self.assertNotIn("no waiter", report)
                inbox = self.run_as("a", "inbox")
                self.assertNotIn("no waiter", inbox)
                self.assertNotIn("STRANDED", inbox)
        for mode in ("running", "settled"):
            self.age()
            os.environ["TEST_MODE"] = mode
            self.sample()
            waits.duties(self.host.store, 120)
            self.assertEqual(self.run_as("a", "inbox").count("STRANDED " + self.target), int(mode == "settled"))

    def test_failed_refresh_does_not_retire_idle_seat(self):
        self.start()
        os.environ["TEST_MODE"] = "fail-read"
        self.sample()
        with patch("aos.core.seats.gone", return_value=True):
            self.host.store.write(lambda tx: waits.retire_idle(tx, self.seat, time.time()))
        self.assertIsNone(self.token("b").check(self.db)["retired"])

    def test_missing_seat_learns_its_project_once(self):
        self.people["b"] = replace(self.people["b"], thread="elsewhere")
        self.start()
        self.sample()
        self.assertEqual(self.row("SELECT project FROM threads")[0], "other")
        self.age()
        self.sample()
        self.assertEqual([c[0] for c in self.calls()], ["read", "list"])
        self.assertEqual(self.calls()[-1][1], "other")

    def test_06_09_failure_alert_and_no_retry(self):
        self.start()
        self.sample()
        self.layers["runtime"]["wake_verify_seconds"] = 0.12
        os.environ["TEST_MODE"] = "fail-send"
        receipt = self.run_as("a", "inbox", "ask", self.target, "secret")
        self.assertIn("wake uncertain", receipt)
        alert = self.run_as("a", "inbox")
        self.assertIn(f"STRANDED {self.target} · wake uncertain", alert)
        self.assertNotIn("t3_thread_send", alert)
        self.assertEqual(self.row("SELECT wake_error FROM threads")[0], "uncertain")
        for text in (receipt, self.run_as("a", "seat", "list"), self.run_as("a", "inbox", "send", self.target, "another")):
            self.assertIn("wake uncertain", text)
            self.assertNotIn("t3_thread_send", text)
        self.assertEqual(sum(c[0] == "send" for c in self.calls()), 1)
        for _ in range(2):
            self.db.execute("DELETE FROM leases WHERE kind='wake'")
            self.run_as("a", "inbox", "ask", self.target, "more")
        self.assertEqual(self.run_as("a", "inbox").count("STRANDED " + self.target), 1)
        self.assertIn("secret", self.run_as("b", "inbox"))

    def test_wake_off_and_source(self):
        self.start()
        self.sample()
        self.assertIn("built-in default", self.layers["sources"]["runtime.wake"])
        path = self.config / "runtime.local.jsonc"
        path.write_text('{"wake":"off"}')
        self.host.layers = fake_layers(self.cwd)
        self.assertEqual(self.host.layers["sources"]["runtime.wake"], str(path))
        self.assertIn("wake off", self.run_as("a", "inbox", "send", self.target, "secret"))
        self.assertEqual(len(self.calls()), 1)
        for value in [{"wake": "later"}, {"wake_verify_seconds": 0}]:
            with self.assertRaises(ValueError):
                config.validate("runtime", value)

    def test_08_verification_deadline_and_same_thread(self):
        self.start()
        self.sample()
        self.people["c"] = replace(self.people["c"], thread_provider="t3", thread="target", child=True)
        self.run_as("c", "inbox", "send", self.target, "same thread")
        self.assertEqual(len(self.calls()), 1)
        self.layers["runtime"]["wake_verify_seconds"] = 0.2
        os.environ["TEST_MODE"] = "stuck"
        receipt = self.run_as("a", "inbox", "send", self.target, "still asleep")
        self.assertIn("wake uncertain", receipt)
        # How many verification reads fit in 0.2 s depends on machine load.
        kinds = [c[0] for c in self.calls()]
        self.assertEqual(kinds[:3], ["read", "read", "send"])
        self.assertEqual(set(kinds[3:]), {"read"})

    def dormant_reviewer(self):
        alias = self.run_as("b", "seat", "start", "reviewer").split()[0]
        seat = self.token("b").seat
        self.db.execute(
            "INSERT INTO workflow(event,actor,kind,category) VALUES('review',?,'pr review','review')",
            (seat,),
        )
        self.age()
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=? WHERE seat=?", (time.time(), seat))
        return alias, seat

    def test_re_review_mention_wakes_dormant_finished_reviewer(self):
        alias, seat = self.dormant_reviewer()
        receipt = self.run_as("a", "inbox", "send", "board:main", "Fixed, please re-review " + alias)
        self.assertIn("woke " + alias, receipt)
        self.assertTrue(self.row("SELECT 1 FROM obligations WHERE seat=? AND closed IS NULL", seat))
        self.assertIn("please re-review", self.run_as("b", "inbox"))

    def test_failed_wake_reports_unread_re_review_to_sender(self):
        alias, seat = self.dormant_reviewer()
        self.layers["runtime"]["wake"] = "off"
        receipt = self.run_as("a", "inbox", "send", "board:main", "Please re-review " + alias)
        self.assertIn("not delivered · wake failed (wake off)", receipt)
        inbox = self.run_as("a", "inbox")
        self.assertNotIn("STRANDED", inbox)
        self.assertIn("not acknowledged: " + alias + " · Please re-review", inbox)
        self.assertEqual(self.row("SELECT closed FROM obligations WHERE seat=?", seat)[0], "released")
        self.assertNotIn("Please re-review", self.run_as("b", "inbox"))

    def test_stale_reviewer_sample_defers_until_fresh_wake(self):
        alias, seat = self.dormant_reviewer()
        self.run_as("c", "seat", "start", "owner")
        with patch.object(reach, "deliver", return_value=[]):
            self.posting("c", "send", "board:main", "Landed with " + alias)
        self.db.execute("UPDATE threads SET refreshed_at=? WHERE seat=?", (time.time() - 300, seat))
        self.db.execute("UPDATE obligations SET opened=? WHERE seat=?", (time.time() - 180, seat))
        waits.duties(self.host.store, 120)
        self.assertIsNone(self.row("SELECT deaf_since FROM seats WHERE id=?", seat)[0])
        self.assertIn("woke " + alias, " ".join(self.sample_and_deliver()))
        self.assertIn("Landed with", self.run_as("b", "inbox"))
        self.assertNotIn("not acknowledged", self.run_as("c", "inbox"))

    def test_stale_missing_reviewer_still_alerts_during_duties(self):
        alias, seat = self.dormant_reviewer()
        with patch.object(reach, "deliver", return_value=[]):
            self.posting("a", "send", "board:main", "Review " + alias)
        self.db.execute("UPDATE threads SET availability='missing',refreshed_at=? WHERE seat=?",
                        (time.time() - 300, seat))
        self.db.execute("UPDATE obligations SET opened=? WHERE seat=?", (time.time() - 180, seat))
        waits.duties(self.host.store, 120)
        self.assertIn("STRANDED " + alias + " · missing", self.run_as("a", "inbox"))
        self.assertIsNone(self.row("SELECT closed FROM obligations WHERE seat=?", seat)[0])

    def test_stale_reviewer_sample_defers_stranded_after_failed_wake(self):
        alias, seat = self.dormant_reviewer()
        self.layers["runtime"]["wake"] = "off"
        self.db.execute("UPDATE threads SET refreshed_at=? WHERE seat=?", (time.time() - 120, seat))
        receipt = self.run_as("a", "inbox", "send", "board:main", "Please re-review " + alias)
        self.assertIn("wake failed (wake off)", receipt)
        self.check_deferred_release(seat, "a")

    def test_stale_reviewer_sample_still_alerts_for_an_unanswered_question(self):
        alias, seat = self.dormant_reviewer()
        self.db.execute("UPDATE threads SET refreshed_at=? WHERE seat=?", (time.time() - 300, seat))
        with patch.object(reach, "deliver", return_value=[]):
            self.posting("a", "send", "board:main", "Review " + alias)
            self.posting("a", "ask", alias, "Can we ship?")
        self.db.execute("UPDATE obligations SET opened=? WHERE seat=?", (time.time() - 180, seat))
        waits.duties(self.host.store, 120)
        self.assertIn("STRANDED " + alias, self.run_as("a", "inbox"))
        self.assertEqual(self.row("SELECT count(*) FROM obligations WHERE seat=? AND closed IS NULL", seat)[0], 2)

    def check_deferred_release(self, seat, sender):
        self.assertIsNone(self.row("SELECT deaf_since FROM seats WHERE id=?", seat)[0])
        self.assertIsNone(self.row("SELECT closed FROM obligations WHERE seat=?", seat)[0])
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.sample()
        self.assertEqual(self.row("SELECT closed FROM obligations WHERE seat=?", seat)[0], "released")
        self.assertIn("not acknowledged", self.run_as(sender, "inbox"))
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))

    def test_supervision_keeps_re_review_until_delivery(self):
        alias, seat = self.dormant_reviewer()
        with patch.object(reach, "deliver", return_value=[]):
            self.posting("a", "send", "board:main", "Please re-review " + alias)
        now = time.time()
        for refreshed, seen in ((None, 1), (now - 61, 1), (now - 2, now - 1)):
            self.db.execute("UPDATE threads SET refreshed_at=? WHERE seat=?", (refreshed, seat))
            self.db.execute("UPDATE seats SET last_seen=? WHERE id=?", (seen, seat))
            self.host.store.write(lambda tx: waits.supervise(tx, seat, 0))
            self.assertIsNone(self.row("SELECT closed FROM obligations WHERE seat=?", seat)[0])
        self.db.execute("UPDATE threads SET refreshed_at=? WHERE seat=?", (time.time(), seat))
        self.host.store.write(lambda tx: waits.supervise(tx, seat, 0))
        self.assertIsNone(self.row("SELECT closed FROM obligations WHERE seat=?", seat)[0])
        self.assertIn("woke " + alias, " ".join(self.sample_and_deliver()))

    def test_unattempted_wake_reports_release_only_after_fresh_idle_check(self):
        alias, seat = self.dormant_reviewer()
        self.run_as("c", "seat", "start", "owner")
        with patch.object(reach, "deliver", return_value=[]):
            self.posting("c", "send", "board:main", "Please re-review " + alias)
        self.assertFalse(self.calls())
        for wake, refreshed in ((None, 1), ("pending", time.time()), ("uncertain", time.time())):
            self.db.execute("UPDATE threads SET wake_error=?,refreshed_at=?", (wake, refreshed))
            self.assertFalse(self.host.store.write(lambda tx: waits.retire_idle(tx, seat, time.time())))
            self.assertTrue(self.row("SELECT 1 FROM obligations WHERE seat=? AND closed IS NULL", seat))
        self.db.execute("UPDATE threads SET wake_error=NULL")
        self.assertTrue(self.host.store.write(lambda tx: waits.retire_idle(tx, seat, time.time())))
        self.assertIn("not acknowledged: " + alias + " · Please re-review", self.run_as("c", "inbox"))
        self.assertNotIn("not acknowledged", self.run_as("a", "inbox"))
        self.assertNotIn("not acknowledged", self.run_as("c", "inbox"))

    def review_claim(self, role="reviewer", *extra, request=True):
        self.run_as("c", "seat", "start", "owner")
        self.run_as("c", "pr", "claim", "12")
        key = self.run_as("a", "board", "assign", "pr:12", *extra, "--role", role).split()[2]
        self.run_as("b", "seat", "start", role, "--assignment", key)
        self.target = self.alias("b")
        self.review_role = role
        self.seat = self.token("b").seat
        if request:
            self.run_as("b", "pr", "request-changes", "12", "--body", "Fix the boundary")
        self.run_as("b", "inbox")

    def check_review_wait(self, parked, *, sample=True):
        if sample:
            self.age()
            self.sample()
        for _ in range(2):
            waits.duties(self.host.store, 120)
        state = "parked · waits for a fix on pr:12" if parked else "dormant"
        for args in (("seat", "list"), ("report", self.target)):
            page = self.run_as("a", *args)
            line = next(line for line in page.splitlines() if line.startswith(f"{self.target} · {self.review_role} ·"))
            self.assertIn(state, line)
        self.assertEqual(waits.health(self.db, self.seat, 120) == "parked", parked)
        self.assertEqual(self.run_as("a", "inbox").count("STRANDED " + self.target), int(not parked))

    def test_reviewer_waits_for_fix_across_heads(self):
        self.review_claim()
        self.check_review_wait(True)
        self.assertFalse(any(self.target in item for item in self.problems()))
        self.db.execute("UPDATE topics SET head=? WHERE id='pr:12'", ("b" * 40,))
        self.check_review_wait(True)
        with patch.object(reach, "deliver", return_value=[]):
            self.posting("c", "send", "pr:12", "Please recheck", "--local")
            self.assertTrue(waits.unread(self.db, self.seat))
            self.assertNotIn("parked", self.run_as("a", "seat", "list"))
        self.sample_and_deliver()
        self.assertNotIn("STRANDED " + self.target, self.run_as("a", "inbox"))
        self.assertEqual([c[0] for c in self.calls()].count("send"), 1)

        self.assertIn("Please recheck", self.run_as("b", "inbox"))
        self.log.with_suffix(".target").unlink()
        self.check_review_wait(False)
        self.assertEqual([c[0] for c in self.calls()].count("send"), 1)

    def test_reviewer_waits_for_an_owner_that_claimed_only_the_issue(self):
        self.review_claim()
        self.db.execute("""UPDATE assignment_scopes SET topic='issue:7' WHERE assignment IN
                           (SELECT id FROM assignments WHERE role='owner')""")
        owner = self.token("c").seat
        started = time.time()

        def mark(kind, topic="pr:12", actor=owner, at=started):
            self.db.execute("INSERT INTO workflow(event,topic,kind,actor,at) VALUES(?,?,?,?,?)",
                            (f"{kind}/{topic}/{actor}/{at}", topic, kind, actor, at))

        def parked():
            return waits.parked(self.db, self.row("SELECT * FROM presence WHERE id=?", self.seat))

        # Sample while the seat is parked, so that no earlier notice hides a new one.
        mark("pr ready")
        self.check_review_wait(True)
        self.db.execute("DELETE FROM workflow WHERE kind='pr ready'")
        mark("pr review")
        mark("pr ready", "pr:13")
        mark("pr ready", at=1)
        self.assertIsNone(parked())
        for kind in ("pr create", "pr ready"):
            with self.subTest(kind=kind):
                mark(kind)
                self.check_review_wait(True, sample=False)
                self.db.execute("DELETE FROM workflow WHERE topic='pr:12' AND kind=? AND at=?", (kind, started))
                self.assertIsNone(parked())
        mark("pr ready")
        self.assertTrue(parked())
        # Another seat took over the PR.
        mark("pr ready", actor=self.token("a").seat, at=started + 1)
        self.assertIsNone(parked())
        self.db.execute("DELETE FROM workflow WHERE at=?", (started + 1,))
        self.db.execute("UPDATE seats SET retired=1 WHERE id=?", (owner,))
        self.assertIsNone(parked())
        self.db.execute("UPDATE seats SET retired=NULL WHERE id=?", (owner,))
        self.db.execute("UPDATE assignments SET status='done' WHERE claimant=?", (owner,))
        self.check_review_wait(False, sample=False)

    def test_former_author_is_not_a_dependency_after_a_handover(self):
        self.review_claim()
        reviewer, current = self.seat, self.token("c").seat
        former = self.token("a").seat
        self.age()
        self.sample()
        self.db.execute("INSERT INTO assignments(id,claimant,role,status,created) VALUES('old',?,'owner','claimed',1)",
                        (former,))
        self.db.execute("INSERT INTO workflow(event,topic,kind,actor,at) VALUES('old','pr:12','pr ready',?,?)",
                        (former, time.time()))
        self.db.execute("INSERT INTO subscriptions(topic,seat,condition,directive) VALUES('pr:12',?,'merged','')",
                        (current,))
        self.assertEqual(waits.dependencies(self.db, current, "owner", {})[0], [])
        self.assertEqual([seat for seat, _ in waits.dependencies(self.db, reviewer, "owner", {})[0]], [current])
        # The current owner's claim counts even when that owner cannot continue.
        self.db.execute("INSERT INTO threads(seat,provider,thread,status) VALUES(?,'t3','current','failed')", (current,))
        self.assertEqual(waits.dependencies(self.db, reviewer, "owner", {}), ([], False))
        # An owner assignment that nobody claimed yet also ends the former author's part.
        work = "UPDATE assignments SET claimant=?,status=? WHERE id IN (SELECT assignment FROM assignment_scopes) AND role='owner'"
        self.db.execute(work, (None, "pending"))
        self.assertEqual(waits.dependencies(self.db, reviewer, "owner", {}), ([], False))
        self.db.execute(work, (current, "done"))
        self.assertEqual([seat for seat, _ in waits.dependencies(self.db, reviewer, "owner", {})[0]], [former])

    def test_silent_reviewer_alerts_once_after_one_hour(self):
        self.review_claim()
        self.age()
        self.sample()
        recorded = self.row("SELECT at FROM workflow WHERE actor=? AND category='review'", self.seat)[0]
        for elapsed in (3599, 3600, 7200):
            with self.subTest(elapsed=elapsed), patch.object(time, "time", return_value=recorded + elapsed):
                self.db.execute("UPDATE threads SET refreshed_at=?", (time.time(),))
                self.check_review_wait(elapsed < 3600, sample=False)
                self.assertEqual(f"{self.target} stranded" in self.problems(), elapsed >= 3600)

    def test_reviewer_resumed_without_mail_needs_a_verdict(self):
        current = self.people["b"]
        self.people["b"] = replace(current, process="old/ns/1/1")
        self.review_claim()
        self.check_review_wait(True)
        previous = self.token("b")
        self.people["b"] = current
        self.run_as("b", "inbox")
        resumed = self.token("b")
        self.assertEqual(resumed.seat, previous.seat)
        self.assertNotEqual(resumed.execution, previous.execution)
        self.check_review_wait(False)

    def test_imported_request_uses_first_local_observation_across_resumes(self):
        current = self.people["b"]
        self.people["b"] = replace(current, process="old/ns/1/1")
        self.review_claim(request=False)
        source = Source("fake-github", "", 0, "pr:12", "test")
        facts = dict(head="old", author="shared", seat=self.seat, state="CHANGES_REQUESTED", url="review/1")
        item = Observation("fixture", "review:1", "1", "1", "review", facts)
        # The remote timestamp predates this execution. A later poll updates
        # last seen but must not make the old request look new again.
        self.host.store.write(lambda tx: imports.accept(tx, source, item, None, time.time()))
        self.check_review_wait(True)
        self.people["b"] = current
        self.run_as("b", "inbox")
        self.host.store.write(lambda tx: imports.accept(tx, source, item, None, time.time()))
        self.check_review_wait(False)

    def test_reviewer_who_read_a_direct_message_needs_a_verdict(self):
        self.review_claim()
        self.check_review_wait(True)
        previous = self.token("b")
        self.posting("c", "send", self.target, "Please recheck")
        self.assertIn("Please recheck", self.run_as("b", "inbox"))
        self.assertEqual(self.token("b"), previous)
        self.log.with_suffix(".target").unlink()
        self.check_review_wait(False)

    def test_review_claim_with_issue_and_pr_parks(self):
        self.review_claim("reviewer", "issue:7")
        self.check_review_wait(True)

    def test_failed_reviewer_does_not_park(self):
        self.review_claim()
        self.age()
        self.db.execute("UPDATE threads SET status='failed',availability='dormant',refreshed_at=?", (time.time(),))
        self.check_review_wait(False, sample=False)
        for status in ("interrupted", "cancelled"):
            self.db.execute("UPDATE threads SET status=?", (status,))
            self.assertNotIn("parked", self.run_as("a", "seat", "list"))

    def test_review_comment_and_system_notice_leave_owner_responsible(self):
        from aos.core import mail

        self.review_claim()
        self.run_as("b", "pr", "review", "12", "--body", "More detail")
        self.host.store.write(lambda tx: mail.notice(tx, self.seat, "pr:12 · failure", reason="pr-result"))
        self.run_as("b", "inbox")
        self.check_review_wait(True)

    def test_new_change_request_returns_turn_to_owner(self):
        self.review_claim()
        message = self.posting("c", "send", "pr:12", "Please recheck", "--local")
        self.run_as("b", "inbox")
        self.run_as("b", "ack", message)
        self.run_as("b", "pr", "review", "12", "--body", "Checking")
        self.db.execute("UPDATE threads SET availability='dormant'")
        self.assertNotIn("parked", self.run_as("a", "seat", "list"))
        self.run_as("b", "pr", "request-changes", "12", "--body", "Another fix")
        self.run_as("b", "inbox")
        self.check_review_wait(True)

    def test_reviewer_without_verdict_needs_work(self):
        self.review_claim(request=False)
        self.check_review_wait(False)

    def test_reviewer_without_owner_needs_help(self):
        self.review_claim()
        self.db.execute("UPDATE assignments SET status='done' WHERE role='owner'")
        self.check_review_wait(False)

    def test_reviewer_cannot_wait_on_itself(self):
        self.review_claim()
        self.db.execute("UPDATE assignments SET claimant=? WHERE role='owner'", (self.seat,))
        self.check_review_wait(False)

    def test_imported_request_parks_only_the_named_security_reviewer(self):
        self.review_claim("security-reviewer", request=False)
        source = Source("fake-github", "", 0, "pr:12", "test")

        def review(number, seat, state):
            facts = dict(head="old", author="shared", seat=seat, state=state, url=f"review/{number}")
            item = Observation("fixture", f"review:{number}", str(number), str(number), "review", facts)
            self.host.store.write(lambda tx: imports.accept(tx, source, item, None, time.time()))

        review(1, self.seat, "CHANGES_REQUESTED")
        review(2, self.token("a").seat, "APPROVED")
        self.check_review_wait(True)
        review(3, self.seat, "APPROVED")
        review(4, self.token("a").seat, "CHANGES_REQUESTED")
        self.check_review_wait(False)

    def test_ended_pr_does_not_park_reviewer(self):
        self.review_claim()
        self.db.execute("UPDATE topics SET verdict='closed' WHERE id='pr:12'")
        self.check_review_wait(False)

    def test_retired_owner_does_not_park_reviewer(self):
        self.review_claim()
        self.db.execute("UPDATE seats SET retired=1 WHERE id=?", (self.token("c").seat,))
        self.check_review_wait(False)

    def test_failed_or_interrupted_owner_does_not_park_reviewer(self):
        self.review_claim()
        self.age()
        self.sample()
        self.db.execute("""INSERT INTO threads(seat,provider,thread,status,availability)
                           VALUES(?,'t3','upstream','failed','paused')""",
                        (self.token("c").seat,))
        self.check_review_wait(False, sample=False)
        self.db.execute("UPDATE threads SET status='interrupted' WHERE thread='upstream'")
        self.assertNotIn("parked", self.run_as("a", "seat", "list"))

    def test_reviewer_with_another_claim_needs_work(self):
        self.review_claim()
        self.run_as("b", "issue", "claim", "7")
        self.check_review_wait(False)

    def test_each_review_claim_needs_its_own_request(self):
        self.review_claim()
        self.run_as("c", "pr", "claim", "13")
        key = self.run_as("a", "board", "assign", "pr:13", "--role", "reviewer").split()[2]
        self.run_as("b", "seat", "start", "reviewer", "--assignment", key)
        self.run_as("b", "inbox", "follow", "pr:13", "--until", "merged")
        self.db.execute("UPDATE threads SET availability='dormant'")
        self.assertNotIn("parked", self.run_as("a", "seat", "list"))
        self.run_as("b", "inbox", "unfollow", "pr:13")
        self.run_as("b", "pr", "request-changes", "13", "--body", "Fix this too")
        self.run_as("b", "inbox")
        self.check_review_wait(True)

    def test_review_and_follow_cycle_stays_visible(self):
        self.review_claim()
        self.run_as("b", "issue", "claim", "7")
        self.run_as("d", "seat", "start", "owner")
        self.run_as("d", "issue", "claim", "8")
        self.run_as("b", "inbox", "follow", "issue:8", "--until", "closed")
        self.run_as("c", "inbox", "follow", "issue:7", "--until", "closed")
        self.run_as("c", "inbox")
        self.db.execute("""INSERT INTO threads(seat,provider,thread,status,availability,refreshed_at)
                           VALUES(?,'t3','upstream','completed','dormant',?)""",
                        (self.token("c").seat, time.time()))
        self.age()
        self.db.execute("UPDATE threads SET availability='dormant'")
        self.assertNotIn("parked", self.run_as("a", "seat", "list"))
        for _ in range(2):
            waits.duties(self.host.store, 120)
        page = self.run_as("a", "inbox")
        for name in ("b", "c"):
            self.assertEqual(page.count("STRANDED " + self.alias(name)), 1)

    def follow_external(self, *, claim=True):
        self.start(hold=claim)
        self.run_as("c", "seat", "start", "owner")
        self.run_as("c", "issue", "claim", "8")
        self.run_as("b", "inbox", "follow", "issue:8", "--until", "closed")
        self.age()

    def poll_follow(self, state="closed", version="1"):
        source = Source("fake-github", "", 0, "issue:8", "test")
        item = Observation("fixture", "state", version, version, "state", dict(state=state))
        self.host.store.write(lambda tx: imports.accept(tx, source, item, None, time.time()))
        return reach.deliver(self.host.store, self.layers, sender=())

    def test_follow_end_wakes_dormant_thread_without_claim(self):
        self.follow_external(claim=False)
        self.sample()
        self.assertEqual(self.row("SELECT availability FROM threads")[0], "dormant")
        self.assertNotIn("parked", self.run_as("a", "seat", "list"))
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertIn("woke " + self.target, " ".join(self.poll_follow()))
        self.poll_follow()
        self.assertEqual([c[0] for c in self.calls()].count("send"), 1)
        self.run_as("b", "seat", "start", "owner")
        self.assertIn("issue:8", self.run_as("b", "inbox"))

    def park(self):
        self.follow_external()
        self.sample()
        waits.duties(self.host.store, 120)
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertIn("parked · waits for issue:8 until closed", self.run_as("a", "seat", "list"))

    def test_owner_with_failed_thread_keeps_follow_after_an_hour(self):
        self.park()
        with patch.object(time, "time", return_value=time.time() + 7200):
            self.db.execute("UPDATE threads SET status='failed',refreshed_at=?", (time.time(),))
            waits.duties(self.host.store, 120)
            self.assertIn("parked · waits for issue:8", self.run_as("a", "seat", "list"))
            self.assertNotIn("STRANDED " + self.target, self.run_as("a", "inbox"))

    def test_parked_claim_wakes_on_poll_and_reads_news(self):
        self.park()
        report = self.run_as("a", "report", self.target)
        self.assertIn("parked · waits for issue:8 until closed", report)
        self.assertNotIn("no waiter", report)
        self.assertEqual(waits.health(self.db, self.seat, 120), "parked")
        self.assertIn("woke " + self.target, " ".join(self.poll_follow()))
        self.assertEqual([c[0] for c in self.calls()].count("send"), 1)
        self.assertNotIn("parked", self.run_as("a", "seat", "list"))
        self.run_as("b", "seat", "start", "owner")
        self.assertIn("Follow ended · issue:8 · closed", self.run_as("b", "inbox"))

    def test_old_writer_follow_end_wakes_on_next_sample(self):
        self.park()
        with patch("aos.core.mail.wake_news"):
            self.assertEqual(self.poll_follow(), [])
        self.assertNotIn("send", [c[0] for c in self.calls()])
        waits.duties(self.host.store, 120)
        self.assertIn("woke " + self.target, " ".join(self.sample_and_deliver()))
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))

    def test_failed_follow_wake_alerts(self):
        self.park()
        with patch.object(self.adapter, "wake", side_effect=ValueError("refused")):
            self.poll_follow()
        self.assertIn("wake failed (refused)", self.run_as("a", "inbox"))

    def test_uncertain_follow_wake_alerts_once(self):
        self.park()
        os.environ["TEST_MODE"] = "fail-send"
        self.poll_follow()
        waits.duties(self.host.store, 120)
        self.db.execute("DELETE FROM leases WHERE kind='wake'")
        self.sample_and_deliver()
        self.assertEqual([c[0] for c in self.calls()].count("send"), 1)
        self.assertEqual(self.run_as("a", "inbox").count("wake uncertain"), 1)

    def test_disabled_wakes_prevent_parking(self):
        self.layers["runtime"]["wake"] = "off"
        self.follow_external()
        self.sample()
        self.assertNotIn("parked", self.run_as("a", "seat", "list"))
        self.assertIn("wake off", " ".join(self.poll_follow()))
        self.assertIn("STRANDED " + self.target, self.run_as("a", "inbox"))

    def test_working_follower_only_gets_news(self):
        self.follow_external()
        os.environ["TEST_MODE"] = "running"
        self.sample()
        self.assertEqual(self.poll_follow(), [])
        self.assertEqual(waits.wake_kind(self.db, self.seat), "news")
        self.assertIn("NEWS issue:8", self.run_as("b", "inbox"))

    def test_listening_follower_only_gets_news(self):
        self.follow_external()
        self.sample()
        waiter = self.arm("b", "--timeout", "5", "--batch-window", "0")
        self.assertEqual(self.poll_follow(), [])
        page = waiter.result(8)
        self.assertIn("NEWS issue:8", page)
        self.assertNotIn("Follow ended", page)

    def test_unanswered_question_prevents_parking(self):
        self.follow_external()
        self.run_as("a", "inbox", "ask", self.target, "Ready?")
        self.run_as("b", "inbox")
        self.age()
        self.sample()
        self.assertIn("STRANDED " + self.target, self.run_as("a", "inbox"))

    def test_follow_of_own_claim_or_unowned_topic_does_not_park(self):
        self.start(hold=True)
        for topic in ("issue:7", "issue:8"):
            self.run_as("b", "inbox", "follow", topic, "--until", "closed")
        self.age()
        self.sample()
        self.assertIn("STRANDED " + self.target, self.run_as("a", "inbox"))

    def check_pr_problems(self, parked):
        from aos.core import verdicts

        self.start()
        self.run_as("b", "pr", "claim", "12")
        self.run_as("b", "inbox", "follow", "pr:12", "--until", "merged")
        if parked:
            self.run_as("c", "seat", "start", "owner")
            self.run_as("c", "issue", "claim", "8")
            self.run_as("b", "inbox", "follow", "issue:8", "--until", "closed")
        for n, outcome in enumerate(("changes_requested", "failure", "merge conflict"), 1):
            self.sample_and_deliver()
            self.assertEqual("parked" in self.run_as("a", "seat", "list"), parked)
            self.host.store.write(lambda tx: verdicts.notify(
                tx, "pr:12", "head", outcome, news=outcome != "changes_requested"))
            reach.deliver(self.host.store, self.layers, sender=())
            self.assertNotIn("parked", self.run_as("a", "seat", "list"))
            self.assertEqual([c[0] for c in self.calls()].count("send"), n)
            self.assertIn(outcome, self.run_as("b", "inbox"))
            self.db.execute("DELETE FROM leases WHERE kind='wake'")
            self.log.with_suffix(".target").unlink()

    def test_parked_claimant_wakes_for_pr_problems(self):
        self.check_pr_problems(True)

    def test_ordinary_claimant_wakes_for_pr_problems(self):
        self.check_pr_problems(False)

    def test_old_unread_claim_mail_alerts_instead_of_parking(self):
        self.follow_external()
        self.posting("a", "send", "issue:7", "Still blocked", "--local")
        self.db.execute("UPDATE obligations SET opened=? WHERE seat=?", (time.time() - 25 * 3600, self.seat))
        self.sample_and_deliver()
        self.assertNotIn("send", [c[0] for c in self.calls()])
        self.assertNotIn("parked", self.run_as("a", "seat", "list"))
        self.assertIn("STRANDED " + self.target, self.run_as("a", "inbox"))

    def test_interrupted_or_failed_owner_cannot_keep_follower_parked(self):
        self.people["c"] = replace(self.people["c"], thread_provider="t3", thread="upstream")
        self.follow_external()
        self.db.execute("UPDATE threads SET availability='dormant' WHERE seat=?", (self.seat,))
        for status in ("interrupted", "failed"):
            self.db.execute("UPDATE threads SET availability='paused',status=? WHERE seat=?",
                            (status, self.token("c").seat))
            waits.duties(self.host.store, 120)
            self.assertIn("STRANDED " + self.target, self.run_as("a", "inbox"))
            self.db.execute("UPDATE threads SET status='snoozed' WHERE seat=?", (self.token("c").seat,))
            self.host.store.write(lambda tx: waits.supervise(tx, self.seat, 120))
            self.assertIn("parked", self.run_as("a", "seat", "list"))

    def test_dense_follow_graph_bounds_recursive_steps(self):
        self.start(hold=True)
        self.db.execute("UPDATE threads SET availability='dormant'")
        for i in range(200):
            self.db.execute("INSERT INTO seats(id) VALUES(?)", (str(i),))
            self.db.execute("INSERT INTO assignments(id,claimant,role,status) VALUES(?,?,'owner','claimed')",
                            (str(i), str(i)))
            for j in range(4):
                topic = str(4 * i + j)
                self.db.execute("INSERT INTO topics(id) VALUES(?)", (topic,))
                self.db.execute("INSERT INTO assignment_scopes VALUES(?,?)", (str(i), topic))
        self.db.executemany("INSERT INTO subscriptions(topic,seat,condition) VALUES(?,?,'closed')",
                            [(str(4 * ((i + k) % 200) + j), str(i))
                             for i in range(200) for j, k in enumerate((1, 7, 31, 79))]
                            + [("0", self.seat)])
        row = self.row("SELECT * FROM presence WHERE id=?", self.seat)
        # Abort if SQLite spends over 100,000 VM instructions on one seat.
        self.db.set_progress_handler(lambda: 1, 100000)
        try:
            self.assertIsNone(waits.parked(self.db, row))
        finally:
            self.db.set_progress_handler(None, 0)

    def test_mutual_follows_report_both_owners(self):
        self.people["c"] = replace(self.people["c"], thread_provider="t3", thread="other-owner")
        self.follow_external()
        self.run_as("b", "inbox", "follow", "issue:7", "--until", "closed")
        self.db.execute("UPDATE threads SET availability='dormant' WHERE seat=?", (self.seat,))
        self.assertIn("parked · waits for issue:8", self.run_as("a", "seat", "list"))
        self.run_as("c", "inbox", "follow", "issue:7", "--until", "closed")
        self.age()
        os.environ["LIST_IDS"] = "target other-owner"
        self.sample()
        for _ in range(2):
            waits.duties(self.host.store, 120)
        page = self.run_as("a", "inbox")
        for alias in (self.target, self.alias("c")):
            self.assertEqual(page.count("STRANDED " + alias), 1)

    def test_failed_recovery_does_not_fail_a_sent_message(self):
        self.start()
        self.db.execute("UPDATE threads SET wake_error='pending',wake_boot='old',wake_until=0 WHERE seat=?", (self.seat,))
        self.host.store.wake_targets.add(self.seat)
        with patch.object(reach, "recover", side_effect=Failure("BUDGET", bound=1)):
            receipts = reach.deliver(self.host.store, self.layers, sender=())
        self.assertIn("wake state unavailable (BUDGET)", " ".join(receipts))

    def test_confirmed_deletion_wakes_follower(self):
        self.park()
        self.poll_follow("open")
        source = Source("fake-github", "", 0, "issue:8", "test")
        item = Observation("fixture", "state", "2", "2", "deleted", {})
        self.host.store.write(lambda tx: imports.accept(tx, source, item, None, time.time()))
        self.assertIn("woke " + self.target, " ".join(reach.deliver(self.host.store, self.layers)))

    def test_self_unfollow_does_not_wake(self):
        self.park()
        self.run_as("b", "inbox", "unfollow", "issue:8")
        self.assertNotIn("send", [c[0] for c in self.calls()])

    def test_other_seat_lifting_deferral_wakes_author(self):
        self.run_as("b", "seat", "start", "director")
        ref = self.run_as("b", "board", "defer", "pr:8", "WAIT", "--until", "merged").split()[0]
        self.age()
        self.sample()
        self.run_as("a", "board", "resume", ref)
        self.assertEqual([c[0] for c in self.calls()].count("send"), 1)

    def test_immediate_settlement_after_follow_wake_gets_listener_grace(self):
        self.park()
        os.environ["TEST_MODE"] = "quick"
        self.poll_follow()
        waits.duties(self.host.store, 120)
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.db.execute("UPDATE obligations SET opened=1 WHERE seat=?", (self.seat,))
        waits.duties(self.host.store, 120)
        self.assertIn("STRANDED " + self.target, self.run_as("a", "inbox"))

    def test_parked_seat_is_not_a_doctor_problem(self):
        self.park()
        problems = self.problems()
        self.assertFalse(any(self.target in item for item in problems), problems)

    def test_unreachable_thread_is_not_parked(self):
        self.park()
        for state in ("archived", "missing"):
            self.db.execute("UPDATE threads SET availability=? WHERE seat=?", (state, self.seat))
            self.assertNotIn("parked", self.run_as("a", "seat", "list"))

    def test_merge_wakes_dormant_follower(self):
        self.start()
        self.run_as("b", "inbox", "follow", "pr:12", "--until", "merged")
        self.age()
        self.sample()
        self.run_as("a", "pr", "merge", "12")
        self.assertEqual([c[0] for c in self.calls()].count("send"), 1)

    def test_follow_closed_before_first_sample_wakes_on_settlement(self):
        self.follow_external()
        self.assertEqual(self.poll_follow(), [])
        self.assertEqual(waits.wake_kind(self.db, self.seat), "news")
        self.assertIn("woke " + self.target, " ".join(self.sample_and_deliver()))
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))

    def test_pr_closed_without_merge_wakes_follower(self):
        self.start()
        self.run_as("b", "inbox", "follow", "pr:12", "--until", "merged")
        self.age()
        self.sample()
        source = Source("fake-github", "", 0, "pr:12", "test")
        item = Observation("fixture", "state", "1", "1", "state", dict(state="closed", head="head"))
        self.host.store.write(lambda tx: imports.accept(tx, source, item, None, time.time()))
        self.assertIn("woke " + self.target, " ".join(reach.deliver(self.host.store, self.layers)))

    def test_parked_seat_does_not_hide_another_dormant_claim(self):
        self.park()
        self.people["d"] = replace(self.people["d"], thread_provider="t3", thread="other")
        self.run_as("d", "seat", "start", "owner")
        self.run_as("d", "issue", "claim", "9")
        self.db.execute("UPDATE threads SET availability='dormant', refreshed_at=?", (time.time(),))
        self.age()
        waits.duties(self.host.store, 120)
        self.assertIn("STRANDED " + self.alias("d"), self.run_as("a", "inbox"))

    def sample_and_deliver(self):
        self.age()
        self.sample()
        return reach.deliver(self.host.store, self.layers, sender=())

    def test_claim_follow_dormant_then_unknown_wake_and_finish(self):
        self.people["c"] = replace(self.people["c"], thread_provider="t3", thread="upstream")
        self.follow_external()
        key = self.row("SELECT id FROM assignments WHERE claimant=?", self.seat)[0]
        os.environ["LIST_IDS"] = "target upstream"
        self.log.with_suffix(".upstream").write_text("x")
        self.assertIsNone(self.row("SELECT availability FROM threads WHERE seat=?", self.seat)[0])
        self.sample_and_deliver()
        self.assertIn("parked", self.run_as("a", "seat", "list"))
        self.run_as("c", "inbox")
        self.db.execute("UPDATE seats SET last_seen=? WHERE id=?", (time.time() - 600, self.token("c").seat))
        waits.duties(self.host.store, 120)
        self.sample_and_deliver()
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertIn("parked", self.run_as("a", "seat", "list"))
        self.run_as("b", "inbox")
        self.assertEqual(self.poll_follow(), [])
        self.assertIn("woke " + self.target, " ".join(self.sample_and_deliver()))
        self.assertIn("issue:8", self.run_as("b", "seat", "start", "owner"))
        self.run_as("b", "board", "complete", key)
        self.log.with_suffix(".target").unlink()
        self.db.execute("UPDATE thread_polls SET due=0")
        reach.refresh(self.host.store, self.adapter, 0)
        self.assertIsNotNone(self.row("SELECT retired FROM seats WHERE id=?", self.seat)[0])
        self.assertEqual([c[0] for c in self.calls()].count("send"), 1)
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))

    def test_hour_of_owner_commands_keeps_claim_parked(self):
        self.people["c"] = replace(self.people["c"], thread_provider="t3", thread="upstream")
        self.follow_external()
        self.db.execute("UPDATE threads SET availability='dormant', refreshed_at=? WHERE seat=?", (time.time(), self.seat))
        now = time.time()
        for interval in (60, 100, 150, 200, 300):
            for elapsed in range(0, 3600, 60):
                self.db.execute("UPDATE seats SET last_seen=? WHERE id=?",
                                (now + elapsed - elapsed % interval, self.token("c").seat))
                with patch.object(time, "time", return_value=now + elapsed):
                    self.host.store.write(lambda tx: waits.supervise(tx, self.seat, 120))
                    self.assertEqual(waits.health(self.db, self.seat, 120), "parked", (interval, elapsed))
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        key = self.row("SELECT id FROM assignments WHERE claimant=?", self.token("c").seat)[0]
        self.run_as("c", "board", "release", key)
        waits.duties(self.host.store, 120)
        self.assertIn("STRANDED " + self.target, self.run_as("a", "inbox"))

    def test_chain_of_three_only_alerts_when_it_becomes_a_cycle(self):
        self.people["c"] = replace(self.people["c"], thread_provider="t3", thread="middle")
        self.people["d"] = replace(self.people["d"], thread_provider="t3", thread="end")
        self.follow_external()
        self.run_as("c", "inbox", "follow", "issue:9", "--until", "closed")
        self.run_as("d", "seat", "start", "owner")
        self.run_as("d", "issue", "claim", "9")
        os.environ["LIST_IDS"] = "target middle end"
        self.log.with_suffix(".end").write_text("x")
        self.sample_and_deliver()
        self.assertEqual(self.run_as("a", "seat", "list").count("parked"), 2)
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.run_as("d", "inbox", "follow", "issue:7", "--until", "closed")
        self.log.with_suffix(".end").unlink()
        self.sample_and_deliver()
        page = self.run_as("a", "inbox")
        for name in "bcd":
            self.assertEqual(page.count("STRANDED " + self.alias(name)), 1)

    def check_wake_batch(self, count):
        for name in "bcd"[:count]:
            self.people[name] = replace(self.people[name], thread_provider="t3", thread=name)
            self.run_as(name, "seat", "start", "owner")
            self.run_as("a", "inbox", "ask", self.alias(name), "Ready?")
        os.environ["LIST_IDS"] = "b c d"
        self.db.execute("UPDATE obligations SET opened=?", (time.time() - 180,))
        self.age()
        self.sample()
        other = self.plain_host()
        wake = self.adapter.wake
        def during_send(*args, **kwargs):
            waits.duties(other.store, 120)
            return wake(*args, **kwargs)
        with patch.object(self.adapter, "wake", during_send):
            reach.deliver(self.host.store, self.layers, sender=())
        self.assertEqual([c[0] for c in self.calls()].count("send"), count)
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))

    def test_two_wakes_before_supervision(self):
        self.check_wake_batch(2)

    def test_three_wakes_before_supervision(self):
        self.check_wake_batch(3)

    def test_upgrade_skips_old_mail_and_already_reported_items(self):
        names = [str(i) for i in range(30)]
        for name in names:
            self.people[name] = replace(self.people["b"], native=name, thread=name)
            self.run_as(name, "seat", "start", "owner")
            self.run_as("a", "inbox", "send", self.alias(name), "FYI")
        self.db.execute("UPDATE obligations SET opened=?", (time.time() - 86401,))
        self.db.execute("UPDATE threads SET project='other'")
        os.environ["LIST_IDS"] = " ".join(names)
        self.sample_and_deliver()
        self.assertEqual(self.row("SELECT count(*) FROM threads WHERE availability='dormant'")[0], 30)
        self.db.execute("UPDATE obligations SET opened=? WHERE seat IN (SELECT seat FROM threads)", (time.time() - 60,))
        self.sample_and_deliver()
        self.assertNotIn("send", [c[0] for c in self.calls()])

    def test_retired_seats_do_not_wake_for_old_news(self):
        names = [str(i) for i in range(20)]
        for name in names:
            self.people[name] = replace(self.people["b"], native=name, thread=name)
            self.run_as(name, "seat", "start", "owner")
        self.db.execute("UPDATE threads SET project='other'")
        os.environ["LIST_IDS"] = " ".join(names)
        self.sample_and_deliver()
        self.assertEqual(self.row("SELECT count(*) FROM seats WHERE retired IS NOT NULL")[0], 20)
        self.db.execute("INSERT INTO topics(id) VALUES('issue:8')")
        self.db.execute("""INSERT INTO news(seat,topic,kind,summary,wake)
                           SELECT seat,'issue:8','closed','closed',1 FROM threads""")
        self.sample_and_deliver()
        self.assertNotIn("send", [c[0] for c in self.calls()])
        self.assertEqual(self.row("SELECT count(*) FROM news WHERE wake")[0], 20)

    def test_other_claim_and_board_hold_do_not_wake(self):
        self.follow_external()
        self.run_as("a", "board", "hold", "issue:7", "WAIT")
        self.posting("a", "send", "issue:8", "FYI", "--local")
        self.sample_and_deliver()
        self.assertNotIn("send", [c[0] for c in self.calls()])
        self.assertIn("parked", self.run_as("a", "seat", "list"))

    def claim_pr_and_follow_issue(self):
        self.start()
        self.run_as("b", "pr", "claim", "12")
        self.run_as("c", "seat", "start", "owner")
        self.run_as("c", "issue", "claim", "8")
        self.run_as("b", "inbox", "follow", "issue:8", "--until", "closed")

    def test_parked_owner_wakes_once_for_each_approval(self):
        from aos.core import verdicts

        self.claim_pr_and_follow_issue()
        for n, outcome in enumerate(("approved", "approved-comment", "approved"), 1):
            if n == 3:
                self.run_as("b", "inbox", "follow", "pr:12", "--until", "approved")
            self.sample_and_deliver()
            self.assertIn("parked", self.run_as("a", "seat", "list"))
            self.host.store.write(lambda tx: verdicts.notify(tx, "pr:12", "head", outcome))
            reach.deliver(self.host.store, self.layers, sender=())
            self.assertEqual([c[0] for c in self.calls()].count("send"), n)
            self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
            self.assertIn(outcome, self.run_as("b", "inbox"))
            self.db.execute("DELETE FROM leases WHERE kind='wake'")
            self.log.with_suffix(".target").unlink()

    def test_owner_news_does_not_claim_a_follow_ended(self):
        from aos.core import verdicts

        self.claim_pr_and_follow_issue()
        for n, outcome in enumerate(("failure", "green") * 3, 1):
            self.sample_and_deliver()
            self.assertIn("parked", self.run_as("a", "seat", "list"))
            self.host.store.write(lambda tx: verdicts.notify(tx, "pr:12", "head", outcome, news=True))
            reach.deliver(self.host.store, self.layers, sender=())
            with patch.object(time, "time", return_value=time.time() + 600):
                waits.duties(self.host.store, 120)
            self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
            self.assertEqual([c[0] for c in self.calls()].count("send"), n)
            inbox = self.run_as("b", "inbox")
            self.db.execute("DELETE FROM leases WHERE kind='wake'")
            self.log.with_suffix(".target").unlink()
        self.assertIn("pr:12 · green", inbox)
        self.assertNotIn("Follow ended", inbox)

    def test_edit_does_not_initiate_a_wake(self):
        self.start(hold=True)
        msg = self.posting("a", "send", "issue:7", "First", "--local")
        self.posting("a", "edit", msg, "Updated")
        self.sample_and_deliver()
        self.assertNotIn("send", [c[0] for c in self.calls()])

    def test_parking_clears_old_alert_before_a_new_stall(self):
        self.follow_external()
        self.db.execute("UPDATE seats SET deaf_since=1 WHERE id=?", (self.seat,))
        self.sample()
        self.assertIsNone(self.row("SELECT deaf_since FROM seats WHERE id=?", self.seat)[0])
        self.db.execute("DELETE FROM subscriptions")
        waits.duties(self.host.store, 120)
        self.assertIn("STRANDED " + self.target, self.run_as("a", "inbox"))

    def test_late_follow_wake_after_working_or_paused_without_claim(self):
        self.start()
        for n, mode in enumerate(("running", "blocked"), 8):
            self.run_as("b", "inbox", "follow", f"issue:{n}", "--until", "closed")
            os.environ["TEST_MODE"] = mode
            self.sample_and_deliver()
            from aos.core import mail
            self.host.store.write(lambda tx: mail.observe(tx, f"issue:{n}", "", "closed"))
            self.assertFalse(reach.deliver(self.host.store, self.layers))
            os.environ["TEST_MODE"] = "quick"
            self.db.execute("DELETE FROM leases WHERE kind='wake'")
            self.assertIn("woke " + self.target, " ".join(self.sample_and_deliver()))
            self.assertIn(f"issue:{n}", self.run_as("b", "inbox"))
            self.log.with_suffix(".target").unlink()

    def test_unattended_unsettled_follow_wakes_immediately(self):
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        self.follow_external(claim=False)
        os.environ["TEST_MODE"] = "unsettled"
        self.sample()
        self.assertIn("woke " + self.target, " ".join(self.poll_follow()))

    def test_late_mail_wakes_once_per_unread_batch(self):
        self.start(hold=True)
        os.environ["TEST_MODE"] = "quick"
        for kind in ("send", "ask", "send"):
            self.run_as("b", "inbox")
            if kind == "send":
                self.posting("a", kind, "issue:7", "Please check", "--local")
            else:
                self.posting("a", kind, self.target, "Ready?")
            self.db.execute("DELETE FROM leases WHERE kind='wake'")
            self.assertIn("woke " + self.target, " ".join(self.sample_and_deliver()))
            self.db.execute("DELETE FROM leases WHERE kind='wake'")
            self.assertFalse(self.sample_and_deliver())
            self.log.with_suffix(".target").unlink()
        self.assertEqual([c[0] for c in self.calls()].count("send"), 3)

    def test_failed_late_send_does_not_repeat_after_lease_expires(self):
        self.follow_external()
        self.poll_follow()
        with patch.object(self.adapter, "wake", side_effect=ValueError("refused")) as wake:
            self.sample_and_deliver()
            self.db.execute("DELETE FROM leases WHERE kind='wake'")
            self.sample_and_deliver()
            self.assertEqual(wake.call_count, 1)
        self.assertEqual(self.run_as("a", "inbox").count("STRANDED " + self.target), 1)

    def test_follow_and_deferral_create_one_notice(self):
        self.run_as("b", "seat", "start", "director")
        self.run_as("b", "board", "defer", "issue:8", "WAIT", "--until", "closed")
        self.run_as("b", "inbox", "follow", "issue:8", "--until", "closed")
        self.sample_and_deliver()
        self.poll_follow()
        self.assertEqual(self.run_as("b", "inbox").count("Follow ended · issue:8"), 1)

    def test_deletion_wakes_listener_with_news(self):
        self.follow_external()
        self.poll_follow("open")
        waiter = self.arm("b", "--timeout", "4", "--batch-window", "0")
        source = Source("fake-github", "", 0, "issue:8", "test")
        item = Observation("fixture", "state", "2", "2", "deleted", {})
        self.host.store.write(lambda tx: imports.accept(tx, source, item, None, time.time()))
        self.assertIn("NEWS issue:8 · deleted", waiter.result(6))

    def test_skipped_send_releases_lease_for_later_sample(self):
        self.start()
        self.sample()
        os.environ["TEST_MODE"] = "running"
        self.run_as("a", "inbox", "ask", self.target, "Ready?")
        self.assertNotIn("send", [c[0] for c in self.calls()])
        os.environ["TEST_MODE"] = "settled"
        self.assertIn("woke " + self.target, " ".join(self.sample_and_deliver()))

    def test_unknown_urgent_mail_wakes_once_without_claim(self):
        self.start()
        self.run_as("b", "inbox")
        self.run_as("a", "inbox", "send", self.target, "Check build")
        os.environ["TEST_MODE"] = "quick"
        self.assertIn("woke " + self.target, " ".join(self.sample_and_deliver()))
        self.db.execute("DELETE FROM leases WHERE kind='wake'")
        self.assertFalse(self.sample_and_deliver())
        self.assertEqual([c[0] for c in self.calls()].count("send"), 1)

    def test_unread_plain_mail_without_claim_does_not_wake(self):
        self.follow_external(claim=False)
        self.posting("a", "send", "issue:8", "FYI", "--local")
        self.assertFalse(self.sample_and_deliver())
        self.assertNotIn("send", [c[0] for c in self.calls()])
        self.assertIn("FYI", self.run_as("b", "inbox"))

    def test_shared_topic_answer_wakes_only_the_dormant_asker(self):
        self.start()
        self.people["c"] = replace(self.people["c"], thread_provider="t3", thread="c")
        self.run_as("c", "seat", "start", "owner")
        for name in "bc":
            self.run_as(name, "inbox", "follow", "pr:8", "--until", "merged")
        question = self.posting("b", "ask", "pr:8", "ready?", "--local")
        note = self.posting("c", "send", "pr:8", "FYI", "--local")
        self.age()
        os.environ["LIST_IDS"] = "target c"
        self.sample()
        self.run_as("a", "inbox", "reply", note, "thanks", "--local")
        self.assertNotIn("send", [call[0] for call in self.calls()])
        self.run_as("a", "inbox", "reply", question, "ready now", "--local")
        self.assertEqual([call[1] for call in self.calls() if call[0] == "send"], ["target"])
        self.assertIn("ready now", self.run_as("c", "inbox"))

    def test_reply_and_actionable_notice_wake_after_commit(self):
        self.start()
        message = self.posting("b", "ask", self.alias("a"), "question")
        self.age()
        self.sample()
        self.assertIn("woke " + self.target, self.run_as("a", "inbox", "reply", message, "answer"))
        self.assertNotIn("answer", str(self.calls()))
        self.run_as("b", "inbox")
        self.run_as("c", "seat", "start", "reviewer", "--return-to", self.target)
        self.db.execute("DELETE FROM leases WHERE kind='wake'")
        self.log.with_suffix(".target").unlink()
        self.age()
        self.sample()
        _, warnings = self.host.dispatch(("pr", "approve", "12"), instance=self.people["c"])
        self.assertNotIn("woke " + self.target, " ".join(warnings))
        self.assertEqual([c[0] for c in self.calls()].count("send"), 1)
        self.assertIn("approved", self.run_as("b", "inbox"))

    def test_live_wait_outweighs_settlement(self):
        from aos.core import claims

        self.start()
        self.db.execute(
            "INSERT INTO waits VALUES(?,?,1,'live',?,?,?)",
            (self.seat, self.token("b").execution, claims.identity(), claims.BOOT, time.monotonic() + 60),
        )
        self.sample()
        self.assertIn("listening", self.run_as("a", "seat", "list"))
        with patch.object(reach, "reserve") as reserve:
            self.run_as("a", "inbox", "send", self.target, "hello")
            reserve.assert_not_called()
        self.assertFalse(self.calls())

    def test_concurrent_sends_share_one_lease(self):
        from threading import Barrier

        self.start()
        self.sample()
        barrier = Barrier(2)
        sends = [
            self.pool.submit(self.concurrent, actor, "inbox", "send", self.target, "hello", barrier=barrier)
            for actor in ("a", "c")
        ]
        results = [future.result(5) for future in sends]
        self.assertEqual(sum("woke " in text for text in results), 1)
        self.assertEqual([c[0] for c in self.calls()], ["read", "read", "send", "read"])

    def test_late_settlement_cannot_retire_after_activity(self):
        self.start()
        self.db.execute("UPDATE threads SET project='other'")
        observe = self.adapter.summaries

        def active(project, timeout):
            sample = observe(project, timeout)
            self.run_as("b", "inbox")
            return sample

        with patch.object(self.adapter, "summaries", active):
            self.sample()
        self.assertIsNone(self.token("b").check(self.db)["retired"])
        self.assertFalse(reach.due(self.db, self.adapter, 120))

    def test_fresh_check_rejects_busy_paused_and_waiting_even_if_cached_settled(self):
        self.start()
        for mode in ("running", "active", "preparing", "queued", "starting", "blocked",
                     "background", "unsettled", "cancelled", "interrupted", "snoozed", "waiting", "waiting-background", "waiting-blocked", "input", "question"):
            with self.subTest(mode=mode):
                self.age()
                self.db.execute("DELETE FROM leases WHERE kind='wake'")
                os.environ["TEST_MODE"] = "settled"
                self.sample()
                os.environ["TEST_MODE"] = mode
                text = self.run_as("a", "inbox", "ask", self.target, "please respond")
                self.assertIn("not woken", text)
                self.assertIn("t3_thread_send thread=target", text)
                self.assertEqual(self.calls()[-1][0], "read")
                if mode in ("question", "input"):
                    self.assertIn("waiting on a question in T3", text)
                    self.assertIn("needs an operator answer", self.run_as("a", "inbox"))
                elif mode.startswith("waiting"):
                    self.assertIn("thread paused", text)
                    self.assertNotIn("operator answer", text)
                self.assertNotIn("send", [c[0] for c in self.calls()])

    def test_waiting_owner_with_a_claim_is_quiet_on_show_list_and_supervision(self):
        self.start(hold=True)
        # Discovery uses show, then the known project uses list.
        for mode in ("waiting-background", "waiting-background", "waiting-blocked", "waiting"):
            with self.subTest(mode=mode):
                self.age()
                os.environ["TEST_MODE"] = mode
                self.sample()
                waits.duties(self.host.store, 120)
                self.assertEqual(self.row("SELECT availability FROM threads")[0], "paused")
                text = self.run_as("a", "inbox", "send", self.target, "read on return")
                self.assertNotIn("question", text + self.run_as("a", "seat", "list"))
                self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertEqual([c[0] for c in self.calls()], ["read", "list", "list", "list"])
        self.assertIn("read on return", self.run_as("b", "inbox"))

    def test_auto_retired_seat_with_only_a_stale_directive_is_quiet(self):
        self.start()
        self.sample()
        self.assertIsNotNone(self.row("SELECT retired FROM seats WHERE id=?", self.seat)[0])
        plan = self.run_as("a", "board", "plan", "FIRST").split()[0]
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE seat=?", self.seat))
        self.run_as("b", "seat", "start", "owner")
        self.run_as("a", "board", "plan", "SECOND", "--revise", plan)
        self.assertTrue(self.row("SELECT 1 FROM obligations WHERE seat=?", self.seat))
        self.db.execute("UPDATE obligations SET opened=1")
        self.db.execute("UPDATE seats SET retired=1,auto_memberships='[]',last_seen=1 WHERE id=?", (self.seat,))
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=1")
        waits.duties(self.host.store, 120)
        self.host.store.write(lambda tx: waits.supervise(tx, self.seat, 120))
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertIsNone(self.row("SELECT deaf_since FROM seats WHERE id=?", self.seat)[0])

    def test_dormant_ruler_still_holding_claim_after_decision_is_stranded(self):
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "ruler").split()[2]
        alias = self.run_as("b", "seat", "start", "ruler", "--assignment", key).split()[0]
        q = self.posting("a", "ask", "issue:7", "Merge?", "--local")
        self.run_as("b", "board", "decide", "YES", "--answers", q)
        self.age()
        self.sample()
        self.assertEqual(self.row("SELECT status FROM assignments WHERE id=?", key)[0], "claimed")
        self.assertIn("STRANDED " + alias + " · dormant", self.run_as("a", "inbox"))

    def test_completed_ruler_with_a_follow_has_nothing_to_reassign(self):
        child = "thread:delegated-task:command%3Amcp%3Aexample%3Adelegate-task%3Achild"
        self.people["b"] = replace(self.people["b"], thread=child)
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "ruler").split()[2]
        self.run_as("b", "seat", "start", "ruler", "--assignment", key)
        self.run_as("b", "inbox", "follow", "issue:7", "--until", "closed")
        q = self.posting("a", "ask", "issue:7", "Merge?", "--local")
        self.run_as("b", "board", "decide", "YES", "--answers", q)
        self.run_as("b", "board", "complete", key)
        self.age()
        self.sample()
        self.assertEqual(self.row("SELECT availability FROM threads")[0], "dormant")
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertIsNone(self.token("b").check(self.db)["deaf_since"])
        self.run_as("a", "inbox", "ask", self.alias("b"), "New question")
        self.assertIn(["send", child], [call[:2] for call in self.calls()])

    def test_finished_owner_sees_controls_without_a_wake_or_stranded_alert(self):
        self.start()
        key = self.run_as("a", "board", "assign", "issue:7", "--role", "owner").split()[2]
        self.run_as("b", "seat", "start", "owner", "--assignment", key)
        self.run_as("b", "board", "complete", key)
        self.age()
        ref = self.run_as("a", "board", "defer", "issue:7", "WAIT").split()[0]
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE seat=?", self.seat))
        self.assertFalse(waits.pending(self.db, self.seat))
        self.assertIn("CONTROL " + ref, self.run_as("a", "inbox", "--seat", self.target))
        self.assertFalse(self.calls())
        self.sample()
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertIn("CONTROL " + ref, self.run_as("b", "seat", "start", "owner"))
        self.run_as("a", "board", "resume", ref)
        self.assertFalse(self.row("SELECT 1 FROM obligations WHERE seat=?", self.seat))
        self.assertNotIn("CONTROL ", self.run_as("b", "inbox"))
        self.assertEqual([c[0] for c in self.calls()], ["read"])

    def test_roleless_thread_is_never_sampled_woken_or_supervised(self):
        self.run_as("b", "inbox", "follow", "pr:1", "--until", "merged")
        self.age()
        self.db.execute("UPDATE threads SET availability='waiting', restriction='question'")
        self.sample()
        seat = self.token("b").seat
        self.host.store.write(lambda tx: waits.supervise(tx, seat, 120))
        self.assertIsNone(reach.target(self.db, seat, None, 120, self.host.store.machine_id))
        self.assertEqual(self.calls(), [])
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        self.assertNotIn(self.people["b"].thread, self.run_as("a", "seat", "list"))
        self.assertNotIn(self.people["b"].thread, self.run_as("a", "report", self.alias("b")))
        self.run_as("c", "seat", "takeover", self.alias("b"))
        self.assertNotIn("Takeover", self.run_as("a", "inbox"))

    def test_question_hint_only_goes_to_explicit_parent(self):
        self.start()
        os.environ["TEST_MODE"] = "question"
        self.sample()
        alert = self.run_as("a", "inbox")
        self.assertIn("STRANDED", alert)
        self.assertNotIn(self.people["b"].thread, alert)
        self.assertIn("reassign its work", alert)
        self.db.execute("UPDATE seats SET parent=?, deaf_since=NULL WHERE id=?",
                        (self.token("a").seat, self.seat))
        self.host.store.write(lambda tx: waits.supervise(tx, self.seat, 120))
        self.assertIn("t3_thread_send", self.run_as("a", "inbox"))

    def test_background_and_questions_prevent_retirement(self):
        self.start()
        modes = (("blocked", "paused"), ("background", "paused"), ("input", "waiting"), ("question", "waiting"))
        for index, (mode, status) in enumerate(modes):
            with self.subTest(mode=mode):
                self.age()
                os.environ["TEST_MODE"] = mode
                self.sample()
                self.assertIsNone(self.token("b").check(self.db)["retired"])
                self.assertIn(status, self.run_as("a", "report", self.target))
                self.run_as("a", "inbox", "ask", self.target, "hello")
                self.assertEqual([c[0] for c in self.calls()], ["read"] + ["list"] * index)

    def test_archived_and_deleted_never_send(self):
        self.start()
        self.people["c"] = replace(self.people["c"], thread_provider="t3", thread="another")
        other = self.run_as("c", "seat", "start", "owner").split()[0]
        os.environ["LIST_IDS"] = "target another"
        self.age()
        self.sample()
        for alias, mode, expected in [(self.target, "archived", "thread archived"), (other, "deleted", "thread not found")]:
            os.environ["TEST_MODE"] = mode
            for _ in range(2):
                self.db.execute("DELETE FROM leases WHERE kind='wake'")
                text = self.run_as("a", "inbox", "ask", alias, "hello")
                self.assertIn(expected, text)
                self.assertIn("reassign its work", text)
            self.assertEqual(self.run_as("a", "inbox").count("STRANDED " + alias), 1)
        self.assertEqual([c[0] for c in self.calls()], ["read", "list", "read", "read"])

    def test_fast_run_verifies_by_latest_id(self):
        self.start()
        self.sample()
        os.environ["TEST_MODE"] = "quick"
        receipt = self.run_as("a", "inbox", "ask", self.target, "ping")
        self.assertIn("woke " + self.target, receipt)
        self.assertIn("Run `aos inbox`", self.calls()[2][-1])
        self.assertEqual(self.row("SELECT settled FROM threads")[0], 1)

    def test_inherited_thread_has_one_owner_and_gone_claimant_alerts(self):
        self.start()
        self.people["c"] = replace(self.people["c"], thread_provider="t3", thread="target", child=True, process="old/ns/1/1")
        key = self.run_as("b", "board", "assign", "issue:7", "--role", "reviewer").split()[2]
        child = self.run_as("c", "seat", "start", "reviewer", "--assignment", key).split()[0]
        self.people["d"] = replace(self.people["d"], thread_provider="t3", thread="different", child=True, agent="native")
        self.run_as("d", "seat", "start", "reviewer")
        self.assertEqual(self.row("SELECT count(*) FROM threads")[0], 1)
        self.db.execute("UPDATE seats SET last_seen=1 WHERE alias=?", (child,))
        os.environ["TEST_MODE"] = "running"
        self.age()
        self.sample()
        waits.duties(self.host.store, 120)
        self.assertIn(child + " · harness process ended", self.run_as("b", "inbox"))
        self.run_as("a", "inbox", "ask", child, "ping")
        self.assertEqual([c[0] for c in self.calls()], ["read"])
        delegated = replace(self.people["c"], thread_provider="t3", thread="own", native="other")
        self.host.dispatch(("seat", "start", "owner"), instance=delegated)
        self.assertEqual(self.row("SELECT count(*) FROM threads WHERE thread='own'")[0], 1)

    def test_10_fyi_followers_and_budget_across_urgent_recipients(self):
        self.start()
        aliases = [self.target]
        for name in "cd":
            self.people[name] = replace(self.people[name], thread_provider="t3", thread=name)
            aliases.append(self.run_as(name, "seat", "start", "owner").split()[0])
        for name in "bcd":
            self.run_as(name, "inbox", "follow", "pr:8", "--until", "merged")
        self.age()
        os.environ["LIST_IDS"] = "target c d"
        self.sample()
        self.run_as("a", "inbox", "send", "pr:8", "FYI", "--local")
        self.assertEqual([c[0] for c in self.calls()], ["read", "list"])
        original = self.adapter.wake
        clock = Mock(wraps=time)
        def exhaust(*args):
            result = original(*args)
            clock.monotonic.return_value = self.host.store.wake_deadline + .1
            return result
        with patch.object(self.adapter, "wake", exhaust), patch.object(reach, "time", clock):
            text = self.run_as("a", "inbox", "ask", "pr:8", " ".join(aliases), "--local")
        self.assertEqual(text.count("not woken · wake budget"), 2)
        self.assertEqual([c[0] for c in self.calls()].count("send"), 1)

    def test_long_wait_has_a_new_wake_budget_in_each_turn(self):
        self.start()
        self.people["c"] = replace(self.people["c"], thread_provider="t3", thread="c")
        other = self.run_as("c", "seat", "start", "owner").split()[0]
        self.age()
        os.environ["LIST_IDS"] = "target c"
        self.sample()
        store = self.host.store
        with patch.object(reach, "deliver", return_value=[]):
            self.run_as("a", "inbox", "ask", "pr:8", f"{self.target} {other}", "--local")
        store.wake_targets.clear()
        seats = [row[0] for row in self.db.execute("SELECT seat FROM threads WHERE thread IN ('target','c') ORDER BY thread")]
        wait = Duties(self.host)
        wait.helper = Mock(**{"poll.return_value": None})

        def due(*args, **options):
            store.wake_targets.add(seats.pop(0))

        from aos.host import duties
        with patch.object(wait, "launch"), patch.object(duties.waits, "duties", due):
            wait.tick()
            self.assertEqual([c[0] for c in self.calls()].count("send"), 1)
            # The next wake of this wait comes long after the first one.
            store.wake_deadline = time.monotonic() - 1
            wait.scan_at = 0
            os.utime(wait.scan_path, (0, 0))
            wait.tick()
        self.assertEqual(seats, [])
        self.assertEqual([c[0] for c in self.calls()].count("send"), 2)

    def test_worker_wakes_supervisor_even_with_inherited_thread(self):
        self.people["b"] = replace(self.people["b"], thread="sender")
        self.start(hold=True)
        self.sample()
        from aos.core import mail
        self.host.store.write(lambda tx: mail.notice(tx, self.seat, "urgent", urgent=True))
        receipts = reach.deliver(self.host.store, self.layers, sender=())
        self.assertIn("woke " + self.target, " ".join(receipts))

    def test_bad_thread_identifier(self):
        for value in ("--help", "line\nbreak", "tab\there"):
            with patch.dict(os.environ, T3CODE_THREAD_ID=value):
                with self.assertRaisesRegex(ValueError, "invalid T3 identifier"):
                    self.adapter.identify("local")
        self.assertFalse(self.calls())

    def test_supervisor_page_skips_working_and_empty_auto_retired_seats(self):
        self.start()
        self.sample()
        self.run_as("c", "seat", "start", "owner")
        self.run_as("d", "seat", "start", "owner")
        self.db.execute("UPDATE seats SET last_seen=1 WHERE alias=?", (self.alias("d"),))
        page = self.run_as("a", "inbox", "--wait", "--timeout", "0.1")
        self.assertNotIn(self.target, page)
        self.assertNotIn(self.alias("c"), page)
        self.assertIn(self.alias("d") + " · unknown", page)

    def test_09_crash_and_late_proof(self):
        self.start()
        self.sample()
        self.db.execute("UPDATE threads SET wake_error='old'")
        store = self.host.store
        with patch.object(reach, "attempt", return_value="crash"):
            self.run_as("a", "inbox", "ask", self.target, "work")
        self.assertEqual(self.row("SELECT wake_error FROM threads")[0], "pending")
        self.assertNotIn("t3_thread_send", self.run_as("a", "seat", "list"))
        self.db.execute("UPDATE threads SET wake_until=1")
        self.db.execute("UPDATE seats SET deaf_since=1 WHERE id=?", (self.seat,))
        self.assertIn("wake uncertain", self.run_as("a", "inbox", "send", self.target, "more"))
        self.assertEqual(self.row("SELECT wake_error FROM threads")[0], "uncertain")
        self.assertEqual(self.run_as("a", "inbox").count("wake uncertain"), 1)
        self.db.execute("UPDATE threads SET wake_until=?", (time.monotonic() + 60,))
        os.environ["TEST_MODE"] = "running"
        self.age()
        self.sample()
        self.assertEqual(self.row("SELECT availability FROM threads")[0], "working")
        self.assertIn("wake uncertain", self.run_as("a", "inbox"))
        self.db.execute("UPDATE threads SET wake_until=1")
        lease = reach.claims.Lease("wake", self.seat, "old", 1, 1)
        store.write(lambda tx: reach.finish(tx, replace(lease, until=2), None))
        self.assertEqual(self.row("SELECT wake_error FROM threads")[0], "uncertain")
        self.assertIn("wake uncertain", self.run_as("a", "inbox"))
        store.write(lambda tx: reach.finish(tx, lease, None))
        self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])
        self.assertNotIn("wake uncertain", self.run_as("a", "inbox"))

    def lose_wake(self):
        """A send that the provider never got."""
        os.environ["TEST_MODE"] = "fail-send"
        with patch.dict(self.layers["runtime"], wake_verify_seconds=0.12):
            self.assertIn("wake uncertain", self.run_as("a", "inbox", "ask", self.target, "work"))
        os.environ["TEST_MODE"] = "settled"

    def expire_hold(self, age=reach.ARRIVAL + 1):
        past = time.monotonic() - age
        self.db.execute("UPDATE threads SET wake_until=?", (past,))
        self.db.execute("UPDATE leases SET until=? WHERE kind IN ('wake','wake-run')", (past,))
        self.host.store.wake_deadline = None
        self.age()

    def sends(self):
        return sum(c[0] == "send" for c in self.calls())

    def test_09_lost_wake_is_settled_and_repeated_once(self):
        self.start()
        self.sample()
        self.lose_wake()
        self.expire_hold(reach.ARRIVAL - 30)
        self.sample()
        self.assertEqual(self.row("SELECT wake_error FROM threads")[0], "uncertain")  # It can still arrive.
        self.expire_hold()
        self.db.execute("UPDATE obligations SET opened=opened-600")
        os.environ["TEST_MODE"] = "fail-send"
        with patch.dict(self.layers["runtime"], wake_verify_seconds=0.12):
            self.sample_and_deliver()
        self.assertEqual(self.sends(), 2)
        self.assertEqual(self.row("SELECT wake_error FROM threads")[0], "uncertain")
        self.expire_hold()
        self.sample_and_deliver()
        self.assertEqual(self.sends(), 2)  # The same item does not loop.
        self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])
        alerts = self.run_as("a", "inbox")
        self.assertNotIn("wake uncertain", alerts)
        self.assertIn(f"STRANDED {self.target} · dormant", alerts)
        os.environ["TEST_MODE"] = "settled"
        self.assertIn("woke", self.run_as("a", "inbox", "ask", self.target, "new mail"))

    def test_09_lost_wake_alerts_in_spite_of_an_acknowledged_alert(self):
        self.start(hold=True)
        self.check_dormant()
        self.acknowledge_alert()
        self.assertEqual(self.stall_again(), 1)
        self.assertTrue(self.quiet())
        self.lose_wake()
        self.expire_hold()
        self.db.execute("UPDATE obligations SET needs_response=0,opened=opened-600 WHERE seat=?", (self.seat,))
        os.environ["TEST_MODE"] = "fail-send"
        with patch.dict(self.layers["runtime"], wake_verify_seconds=0.12):
            self.sample_and_deliver()
        self.assertEqual(self.sends(), 2)
        self.expire_hold()
        self.sample_and_deliver()
        self.assertEqual(self.sends(), 2)
        self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])
        self.assertTrue(self.quiet())  # Only the proof of the loss gives this alert.
        self.assertIn(f"STRANDED {self.target} · dormant", self.run_as("a", "inbox"))

    def test_09_lost_wake_skips_the_listener_grace(self):
        self.start(hold=True)
        self.sample()
        self.run_as("a", "inbox", "send", self.target, "result")
        now = time.time()
        self.db.execute("UPDATE obligations SET opened=?,shown_at=NULL WHERE seat=?", (now, self.seat))
        self.db.execute("UPDATE obligation_reasons SET reason='pr-result'")
        self.db.execute("UPDATE threads SET availability='dormant',status='completed',wake_error=NULL")
        row = self.row("SELECT * FROM presence WHERE id=?", self.seat)
        with patch.object(waits, "unread", lambda *a, **k: None), patch.object(waits, "pending_news", lambda *a: None):
            self.assertTrue(waits.defer_dormant(self.host.store, row, 600))
            self.assertFalse(waits.defer_dormant(self.host.store, row, 600, lost=True))

    def test_09_lost_wake_reaches_the_seat_on_the_second_try(self):
        self.start()
        self.sample()
        self.lose_wake()
        self.expire_hold()
        self.sample_and_deliver()
        self.assertEqual(self.sends(), 2)
        self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))

    def test_09_hold_stays_without_proof(self):
        self.start()
        self.sample()
        self.lose_wake()
        original = self.adapter.threads.evidence
        for change in (dict(latest_run=None), dict(availability="idle-unsettled"), dict(latest_run="later")):
            with self.subTest(change), patch.object(
                    type(self.adapter.threads), "evidence", lambda _, *a, **k: original(*a, **k) | change):
                self.expire_hold()
                self.sample_and_deliver()
                self.assertEqual(self.row("SELECT wake_error FROM threads")[0], "uncertain")
        # Another run started. This and a hold of an earlier release cost no more reads.
        self.assertIsNone(self.row("SELECT 1 FROM leases WHERE kind='wake-run'"))
        reads = sum(c[0] == "read" for c in self.calls())
        self.expire_hold()
        self.sample_and_deliver()
        self.assertEqual(self.row("SELECT wake_error FROM threads")[0], "uncertain")
        self.assertEqual(self.sends(), 1)
        self.assertEqual(sum(c[0] == "read" for c in self.calls()), reads)

    def test_09_reboot_keeps_the_time_for_a_late_arrival(self):
        self.start()
        self.sample()
        self.lose_wake()
        row = dict(self.row("SELECT *,id AS seat FROM presence WHERE id=?", self.seat))
        settle = lambda uptime: self.host.store.write(
            lambda tx: reach.settle_absent(tx, row["seat"], "old", ("new-boot", uptime)))
        self.assertFalse(settle(reach.ARRIVAL - 1))
        self.assertTrue(settle(reach.ARRIVAL + 1))

    def test_09_sample_from_before_an_outage_settles_nothing(self):
        self.start()
        self.sample()
        self.lose_wake()
        self.expire_hold()
        with patch.object(reach.claims, "away", lambda row, here, *, sample=True: "outage" if sample else None):
            self.sample()
        self.assertEqual(self.row("SELECT wake_error FROM threads")[0], "uncertain")

    def test_09_threads_without_a_listing_do_not_keep_out_a_lost_wake(self):
        self.start()
        self.sample()
        self.lose_wake()
        self.expire_hold()
        project = self.row("SELECT project FROM threads")[0]
        for name in "wxyz":
            self.people[name] = replace(self.people["b"], native="n-" + name, thread=name)
            self.run_as(name, "seat", "start", "owner")
            self.db.execute("UPDATE threads SET project=?,availability='working' WHERE seat=?", (project, self.token(name).seat))
        self.db.execute("UPDATE threads SET refreshed_at=1")
        self.db.execute("UPDATE threads SET refreshed_at=2 WHERE seat=?", (self.seat,))
        self.age()
        os.environ["LIST_IDS"] = "target"
        before = len(self.calls())
        self.sample()
        reads = [c[1] for c in self.calls()[before:] if c[0] == "read"]
        self.assertEqual(len(reads), reach.MAX_SHOWS + 1)
        self.assertIn("target", reads)
        self.assertIsNone(self.row("SELECT wake_error FROM threads WHERE seat=?", self.seat)[0])

    def test_09_one_read_gives_the_launch_and_settles_the_wake(self):
        self.start()
        self.sample()
        self.lose_wake()
        self.expire_hold()
        original = self.adapter.threads.evidence
        def evidence(_, data, *, summary=False):
            state = original(data, summary=summary)
            return {k: v for k, v in state.items() if k != "launch"} if summary else state
        before = len(self.calls())
        with patch.object(reach, "DUE", reach.DUE.replace("AS unobserved", "*0+1 AS unobserved")), \
                patch.object(type(self.adapter.threads), "evidence", evidence):
            self.sample()
        self.assertEqual([c[0] for c in self.calls()[before:]].count("read"), 1)
        self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])

    def test_09_failing_reads_do_not_keep_out_other_lost_wakes(self):
        self.start()
        self.sample()
        self.lose_wake()
        # Three more seats whose reads always fail come first.
        names = [c for c in "xyz"]
        row = dict(self.row("SELECT * FROM threads"))
        for name in names:
            self.people[name] = replace(self.people["b"], native="n-" + name, thread=name)
            self.run_as(name, "seat", "start", "owner")
            seat = self.token(name).seat
            self.db.execute("""UPDATE threads SET project=?,availability='dormant',refreshed_at=1,wake_error='uncertain',
                               wake_boot=?,wake_until=? WHERE seat=?""",
                            (row["project"], row["wake_boot"], row["wake_until"], seat))
            self.db.execute("INSERT OR REPLACE INTO leases VALUES('wake-run',?,?,?,?,1)",
                            (seat, '["old",0,0,1]', row["wake_boot"], row["wake_until"]))
        os.environ["LIST_IDS"] = " ".join(names + ["target"])
        original = type(self.adapter).observe
        tried = []

        def observe(adapter, thread, timeout=4):
            tried.append(thread)
            if thread != "target":
                raise ValueError("no answer")
            return original(adapter, thread, timeout)
        with patch.object(type(self.adapter), "observe", observe):
            for _ in range(60):
                self.expire_hold()
                self.db.execute("UPDATE threads SET refreshed_at=1")
                count = len(tried)
                self.sample()
                self.assertEqual(len(tried) - count, 1)
                if self.row("SELECT wake_error FROM threads WHERE seat=?", self.seat)[0] is None:
                    break
        self.assertIsNone(self.row("SELECT wake_error FROM threads WHERE seat=?", self.seat)[0])

    def test_09_failed_gate_clears_pending(self):
        self.start()
        self.sample()
        with patch.object(reach, "before_send", return_value=False):
            receipt = self.run_as("a", "inbox", "ask", self.target, "work")
        self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])
        self.assertIn("not woken · wake not reserved", receipt)
        self.assertNotIn("send", [c[0] for c in self.calls()])

    def test_09_rebind_hold_only_on_same_thread_before_expiry(self):
        self.start()
        for actor, thread, expiry, expected in (
            ("c", "target", time.monotonic()+30, "pending"),
            ("d", "target", 0, None),
            ("b", "replacement", time.monotonic()+30, None),
        ):
            self.db.execute("UPDATE threads SET wake_error='pending',wake_boot=?,wake_until=?",
                            (reach.claims.BOOT, expiry))
            instance = replace(self.people[actor], thread_provider="t3", thread=thread, native="new-"+actor)
            self.host.dispatch(("seat", "takeover", self.target), instance=instance)
            self.assertEqual(tuple(self.row("SELECT thread,wake_error FROM threads")), (thread, expected))

    def test_09_hold_evidence_and_wall_clock_steps(self):
        self.start(hold=True)
        self.sample()
        self.db.execute("UPDATE threads SET wake_error='pending',wake_boot=?,wake_until=?",
                        (reach.claims.BOOT, time.monotonic()+30))
        os.environ["TEST_MODE"] = "running"
        for step in (3600, -3600):
            self.age()
            self.db.execute("UPDATE threads SET refreshed_at=NULL")
            with patch("time.time", return_value=time.time()+step):
                self.sample()
            self.assertEqual(self.row("SELECT wake_error FROM threads")[0], "pending")
        self.run_as("b", "inbox")
        self.assertEqual(self.row("SELECT wake_error FROM threads")[0], "pending")
        self.db.execute("UPDATE threads SET wake_until=0")
        self.age()
        self.sample()
        self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])
        self.db.execute("UPDATE threads SET wake_error='uncertain'")
        self.run_as("b", "inbox")
        self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])

    def test_expired_cli_launch_reports_budget_after_reservation(self):
        from aos.integrations.t3.transport.t3_cli import T3CLI

        self.start()
        self.sample()
        transport = self.adapter.threads.transport
        send = T3CLI.thread_send

        def expired(cli, thread, text, timeout, until):
            return send(cli, thread, text, timeout, 0)

        with patch.object(transport, "select", return_value=None), patch.object(T3CLI, "thread_send", expired):
            text = self.run_as("a", "inbox", "ask", self.target, "check")
        self.assertIn("not woken · wake budget ·", text)
        self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])
        self.assertFalse(thread_state.count("target"))

    def test_09_fenced_record_and_timeout(self):
        self.start()
        self.sample()
        with patch.object(self.adapter, "wake", side_effect=TimeoutError):
            self.run_as("a", "inbox", "ask", self.target, "check")
        self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])
        self.assertFalse(thread_state.count("target"))
        self.db.execute("DELETE FROM leases WHERE kind='wake'")
        with patch.object(reach, "record", return_value=False):
            self.run_as("a", "inbox", "ask", self.target, "check")
        self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])
        self.assertEqual(thread_state.count("target"), 1)

    def test_17_threads_budget_includes_stranded_wake(self):
        from aos.host import duties
        from aos.adapters.harness import Harness
        self.start(hold=True)
        self.db.execute("INSERT INTO threads(seat,provider,thread) VALUES(?, 't3', 'supervisor')", (self.token("a").seat,))
        self.age()
        clock = time.monotonic
        elapsed = 0
        runner = Duties(self.host)
        with patch.object(duties.subprocess, "Popen") as launch:
            runner.launch("threads", force=True)
            spec = json.loads(launch.call_args.args[0][-1])
        child, end = runner.active["threads"]
        child.poll.return_value = None
        sample = reach.sample_batch
        wake = Harness.wake

        def maintain(adapter, deadline):
            nonlocal elapsed
            self.assertLessEqual(deadline-clock(), 15)
            elapsed = 14

        def late_sample(store, lease, adapter, batch, started, deadline, grace):
            nonlocal elapsed
            self.assertLessEqual(deadline-clock(), reach.BATCH_SECONDS-2)
            elapsed = 41
            sample(store, lease, adapter, batch, started, deadline, grace)
            self.assertTrue(store.wake_targets)

        def slow_wake(adapter, *args):
            nonlocal elapsed
            elapsed += 4  # Later than this, no time to verify remains and AOS sends nothing.
            runner.reap()
            child.kill.assert_not_called()
            return wake(adapter, *args)

        with patch("time.monotonic", lambda: clock()+elapsed), patch.object(Harness, "maintain", maintain), \
                patch.object(reach, "sample_batch", late_sample), patch.object(Harness, "wake", slow_wake):
            with patch.object(duties, "Writer", return_value=Mock()):
                duties.run(spec)
            self.assertLess(time.monotonic(), end)
        self.assertEqual(thread_state.count("supervisor"), 1)
        self.assertIsNone(self.row("SELECT wake_error FROM threads WHERE thread='supervisor'")[0])

    def test_17_off_in_detached_duty(self):
        from aos.host import duties

        self.start()
        self.layers["runtime"]["t3"]["mcp"] = "off"
        runner = Duties(self.host)
        before = len(self.transport_requests)
        start = time.monotonic()
        with patch("aos.host.duties.time.monotonic", return_value=start), patch.object(subprocess, "Popen") as launch:
            runner.launch("threads", force=True)
        _, deadline = runner.active["threads"]
        budget = reach.BATCH_SECONDS + 1 + 5 + self.layers["runtime"]["wake_verify_seconds"]
        self.assertAlmostEqual(deadline, start + budget)

        # Exercise the worker's pinned transport without the later, budgeted sample write.
        spec = json.loads(launch.call_args.args[0][-1])
        with patch.dict(os.environ, launch.call_args.kwargs["env"], clear=True):
            with patch.object(reach, "refresh") as refresh:
                duties.run(spec)
            adapter = refresh.call_args.args[1].for_provider("t3")
            adapter.observe("target")
        self.assertEqual(self.calls(), [["read", "target"]])
        self.assertEqual(len(self.transport_requests), before)

    def test_19_health_surfaces(self):
        from contextlib import redirect_stderr
        from io import StringIO
        self.start()
        self.sample()
        with patch.object(self.adapter, "health", return_value=["transport warning"]):
            for args in (("seat", "list"), ("inbox", "ask", self.target, "wake")):
                result, warnings = self.host.dispatch(args, instance=self.people["a"])
                self.assertIn("transport warning", str(result)+str(warnings))
            stream = StringIO()
            with redirect_stderr(stream):
                self.run_as("a", "inbox", "--wait", "--timeout", "0.1")
            self.assertEqual(stream.getvalue().count("transport warning"), 1)

    def test_20_backup_and_config(self):
        from aos.core import backup
        bundle = self.cwd.parent / "backup"
        backup.snapshot(self.host.store, bundle)
        data = json.dumps(config.printable(self.layers)).encode()
        for path in bundle.rglob("*"):
            self.assertNotEqual(path.name, "t3")
            if path.is_file():
                data += path.read_bytes()
        secrets = ["session-private", "pair-private"]
        secrets.extend(self.private_values)
        self.assertFalse(any(secret.encode() in data for secret in secrets))
