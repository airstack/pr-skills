"""Seats on another machine, as hub processes see them. The other machine is a record with its own boot ID."""

from dataclasses import replace
import json
import os
import shutil
from pathlib import Path
import stat
import tempfile
import time
import unittest
from unittest.mock import patch

from aos.core import claims, machines, retention, router, seats, waits
from aos.core.store import Failure
from aos.host import doctor, reach
from aos.host.wait import listen
from aos.sdk import Instance, WakeUncertain
from tests.test_coordination import CoordinationCase

SPOKE = "d" * 32
BOOT = "5b0e5b0e-0000-4000-8000-000000000001"
LATER = "5b0e5b0e-0000-4000-8000-000000000002"
PROCESS = BOOT + "/pid:[1]/77/1000"


def silent(seconds):
    now = machines.contact()
    # A fresh test machine can be up for less time than this. The clock never goes below zero.
    return now | dict(mono=max(0, now["mono"] - seconds), wall=now["wall"] - seconds)


class Records(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = machines.directory(home)
        self.here = claims.Here("hub", home, "p7")

    def write(self, **fields):
        return machines.write(self.folder, SPOKE, **fields)

    def gone(self, process=PROCESS):
        return seats.gone(Instance(SPOKE, process, "s").key, self.here)

    def test_only_the_link_proves_that_a_process_ended(self):
        self.assertFalse(self.gone())  # No server at all.
        self.write(name="server3", generation=1, boot=BOOT, contact=machines.contact())
        self.assertFalse(self.gone())
        self.write(contact=silent(9999))
        self.assertFalse(self.gone())
        self.write(gone=[PROCESS])
        self.assertTrue(self.gone())
        # The same process ID with another start time is another process.
        self.assertFalse(self.gone(PROCESS.rpartition("/")[0] + "/1001"))
        self.assertFalse(seats.gone(Instance("e" * 32, PROCESS).key, self.here))

    def test_new_boot_needs_a_newer_generation(self):
        self.write(name="server3", generation=2, boot=BOOT)
        self.assertIsNone(self.write(boot=LATER))
        self.assertIsNone(self.write(generation=1, boot=LATER, gone=[PROCESS]))
        self.assertFalse(self.gone())
        self.assertTrue(self.write(generation=3, boot=LATER))
        self.assertTrue(self.gone())
        self.assertFalse(self.gone(PROCESS.replace(BOOT, LATER)))

    def test_missing_or_unreadable_record_is_unknown(self):
        self.write(name="server3", generation=1, boot=LATER, gone=[PROCESS])
        self.assertTrue(self.gone())
        path = self.folder / "machines" / f"{SPOKE}.json"
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        for text in ("{", "[]", '{"v":2}', '{"v":1}', json.dumps(json.loads(path.read_text()) | {"contact": {}})):
            path.write_text(text)
            self.assertIsNone(machines.read(self.folder, SPOKE))
            self.assertFalse(self.gone())
            self.assertEqual(str(machines.outage(claims.Here("hub", self.folder.parents[1], "p7"), SPOKE)), "unreachable")
        path.unlink()
        self.assertFalse(self.gone())

    def test_invalid_boot_or_process_proves_nothing(self):
        self.write(name="server3", generation=1, boot=BOOT, contact=machines.contact())
        path = self.folder / "machines" / f"{SPOKE}.json"
        good = json.loads(path.read_text())
        for bad in (dict(boot=7), dict(boot=""), dict(boot="a/b"), dict(boot=" "), dict(boot=BOOT + " "), dict(boot=BOOT.upper()),
                    dict(boot=BOOT[:-1]), dict(gone=[PROCESS.replace(BOOT, " ")]), dict(gone=[PROCESS, 7]), dict(gone=[PROCESS, "x"]),
                    dict(projects=[1]), dict(returned="now"), dict(contact=machines.contact() | dict(boot=None)),
                    dict(contact=machines.contact() | dict(mono="1"))):
            with self.subTest(bad=bad):
                path.write_text(json.dumps(good | bad))
                self.assertIsNone(machines.read(self.folder, SPOKE))
                self.assertFalse(self.gone())
                path.write_text(json.dumps(good))
                with self.assertRaises(ValueError):
                    self.write(**dict(generation=2) | bad)
                self.assertEqual(json.loads(path.read_text()), good)

    def test_new_boot_is_a_return(self):
        first = self.write(name="server3", generation=1, boot=BOOT, contact=silent(5))
        again = self.write(generation=2, boot=LATER, contact=machines.contact())
        self.assertGreater(again["returned"], first["returned"])

    def test_writes_keep_other_fields_and_mark_a_return(self):
        first = self.write(name="server3", projects=["p7"], contact=silent(100), later="kept")
        self.assertEqual(self.write(contact=silent(80))["returned"], first["returned"])
        back = self.write(contact=machines.contact())
        self.assertGreater(back["returned"], first["returned"])
        self.assertEqual((back["name"], back["projects"], back["later"]), ("server3", ["p7"], "kept"))

    def test_outage_time_and_reason(self):
        def found():
            return machines.outages(claims.Here("hub", self.folder.parents[1], "p7"))

        self.write(name="server3", projects=["p7"], contact=silent(20))
        self.assertEqual(found(), [])
        self.write(contact=silent(31))
        self.assertTrue(str(found()[0]).startswith("aos serve is down since "))
        machines.write_server(self.folder)
        self.assertRegex(str(found()[0]), r"^unreachable since .*\d\d:\d\d UTC$")
        # The monotonic clock of an earlier boot says nothing.
        self.write(contact=machines.contact() | {"boot": "5b0e5b0e-0000-4000-8000-000000000003"})
        self.assertEqual([item.name for item in found()], ["server3"])
        self.assertEqual(str(machines.Outage("m", "n", 0)), "unreachable since 1970-01-01 00:00 UTC")


class RemoteSeats(CoordinationCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, T3CODE_THREAD_ID=""))
        self.store = self.host.store
        self.home = self.store.root.parents[1]
        self.folder = machines.directory(self.home)
        now = time.time()
        self.db.execute("UPDATE maintenance SET swept=?,backed=?", (now, now))
        self.people["c"] = Instance(SPOKE, PROCESS, "c", "far", thread_provider="t3@server3", remote=True)
        self.people["b"] = replace(self.people["b"], process="old/ns/1/1")
        machines.write_server(self.folder)
        self.contact(0)
        self.run_as("a", "seat", "start", "director")

    def contact(self, seconds, **fields):
        machines.write(self.folder, SPOKE, name="server3", generation=1, boot=BOOT,
                       **dict(projects=["p7"], contact=silent(seconds)) | fields)
        self.fresh()

    def fresh(self):
        # Another process has no memory of the last second.
        self.store.machine_id = str(self.store.machine_id)

    def start(self, p, role="owner", topic=None):
        args = []
        if topic:
            args = ["--assignment", self.run_as("a", "board", "assign", topic, "--role", role).split()[2]]
        self.run_as(p, "seat", "start", role, *args)
        return self.token(p).seat

    def presence(self, seat):
        return self.row("SELECT * FROM presence WHERE id=?", seat)

    def sampled(self, seat, availability="dormant"):
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (seat,))
        self.db.execute("UPDATE threads SET availability=?,status='completed',settled=1,project='p',refreshed_at=? "
                        "WHERE seat=?", (availability, time.time(), seat))

    def inbox(self):
        return self.run_as("a", "inbox")

    def test_unreachable_seat_does_not_stop_the_check_of_a_stalled_hub_seat(self):
        far = self.start("c", topic="issue:1")
        near = self.start("b", topic="issue:2")
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id IN (?,?)", (far, near))
        self.sampled(far)
        self.contact(31)
        for _ in range(2):
            waits.duties(self.store, 120)
        page = self.inbox()
        self.assertIn(self.alias("b") + " · ", page)
        self.assertNotIn("STRANDED " + self.alias("c"), page)
        self.assertIsNone(self.presence(far)["deaf_since"])
        # The same state counts after a new read.
        self.contact(0)
        waits.duties(self.store, 120)
        self.assertIsNone(self.presence(far)["availability"])
        self.sampled(far)
        waits.duties(self.store, 120)
        self.assertIn("STRANDED " + self.alias("c"), self.inbox())

    def test_no_path_judges_an_unreachable_seat(self):
        far = self.start("c", topic="issue:1")
        self.sampled(far)
        # Its process ended, so each local rule would act.
        self.contact(31, gone=[PROCESS])
        self.run_as("a", "inbox", "ask", self.alias("c"), "question")
        store, row, now = self.store, self.presence(far), time.time()

        def state():
            return (tuple(self.presence(far)), self.row("SELECT count(*) FROM mail")[0],
                    list(map(tuple, self.db.execute("SELECT event,closed FROM obligations"))))

        before = state()
        adapter = self.layers.providers["fake"]

        def write(fn):
            return store.write(fn)

        write(lambda tx: waits.supervise(tx, far, 120))
        write(lambda tx: waits.stranded(tx, row))
        self.db.execute("UPDATE threads SET availability=NULL,restriction='refresh failed (x)'")
        with patch.object(waits, "unknown_claim", return_value=True):
            write(lambda tx: waits.warn_unknown(tx, self.presence(far)))
        self.db.execute("UPDATE threads SET availability='dormant',restriction=NULL")
        self.db.execute("UPDATE assignments SET status='done'")
        self.assertIsNone(write(lambda tx: waits.retire_idle(tx, far, now)))
        write(lambda tx: retention.retire(tx, now, 16, now))
        self.db.execute("UPDATE maintenance SET probe_due=0")
        write(lambda tx: waits.probe_idle(tx, now, 120))
        self.db.execute("UPDATE seats SET probed=0")
        self.db.execute("UPDATE assignments SET status='claimed'")
        self.assertIsNone(write(lambda tx: router.settle_notices(tx, far)))
        self.assertEqual(router.releasable_notices(store, far), [])
        self.assertEqual(waits.reachability(row, 0, store.machine_id), "unreachable")
        self.assertEqual(list(reach.candidates(self.db, adapter, 120, {}, store.machine_id, force=True)), [])
        self.assertIsNone(reach.target(self.db, far, None, 120, store.machine_id))
        self.assertIsNone(write(lambda tx: reach.reserve(tx, dict(row, seat=far), None, 120, 1)))
        self.assertEqual(before, state())

    def test_a_sample_from_before_the_return_cannot_retire_a_seat(self):
        far = self.start("c")
        now = time.time()

        def sweep(sampled, availability="dormant"):
            self.sampled(far, availability)
            self.db.execute("UPDATE threads SET refreshed_at=?", (sampled,))
            self.fresh()
            # A sweep can come before the duty turn that drops the sample.
            self.db.execute("UPDATE maintenance SET retire_cursor=0")
            self.store.write(lambda tx: retention.retire(tx, now, 16, now))
            row, here = self.presence(far), self.store.machine_id
            return row["retired"], waits.can_wake(row, 0, here), waits.reachability(row, 0, here)

        self.contact(35)
        self.contact(0)
        self.assertEqual(sweep(now - 40), (None, False, "unreachable"))
        # A quick restart of that machine causes no silence, but it ends every run there.
        self.db.execute("UPDATE leases SET until=0")
        machines.write(self.folder, SPOKE, generation=2, boot=LATER, contact=machines.contact())
        self.assertEqual(sweep(now - 1, "missing"), (None, False, "unreachable"))
        # The seat still gets its new read, and that one counts.
        found = [row["seat"] for row in reach.candidates(
            self.db, unittest.mock.Mock(), 120, {}, self.store.machine_id, force=True)]
        self.assertEqual(found, [])  # A missing thread is dropped first.
        waits.duties(self.store, 120)
        found = [row["seat"] for row in reach.candidates(
            self.db, unittest.mock.Mock(), 120, {}, self.store.machine_id, force=True)]
        self.assertEqual(found, [far])
        now = time.time()
        self.assertIsNotNone(sweep(now)[0])

    def test_removed_project_neither_reads_nor_wakes(self):
        far = self.start("c")
        self.sampled(far)
        self.contact(0)
        row, here = self.presence(far), self.store.machine_id
        self.assertIsNotNone(reach.target(self.db, far, None, 120, here))
        self.contact(0, projects=["another"])
        here = self.store.machine_id
        self.assertIsNone(reach.target(self.db, far, None, 120, here))
        self.assertEqual(list(reach.candidates(self.db, unittest.mock.Mock(), 120, {}, here, force=True)), [])
        self.assertIn("removed from this project", waits.describe(row, 120, here))

    def test_outage_during_a_wake_becomes_visible_after_the_return(self):
        far = self.start("c", topic="issue:1")
        self.sampled(far)
        self.db.execute("UPDATE seats SET last_seen=1")

        class Adapter:
            threads = unittest.mock.Mock()
            hint = staticmethod(lambda thread: "T3 call")
            reason = staticmethod(str)

            def wake(this, *args):
                self.assertTrue(args[-1]())
                self.contact(31)
                raise WakeUncertain

        harness = self.layers.providers["fake"]
        with patch.object(harness, "for_provider", return_value=Adapter()):
            receipt = self.run_as("a", "inbox", "ask", self.alias("c"), "question")
        self.assertIn("wake uncertain", receipt)
        row = self.presence(far)
        self.assertEqual((row["wake_error"], row["deaf_since"]), ("pending", None))
        self.assertNotIn("STRANDED", self.inbox())
        self.db.execute("UPDATE threads SET wake_until=0")
        self.store.write(lambda tx: reach.recover(tx, far))
        self.assertEqual(self.presence(far)["wake_error"], "pending")
        self.contact(0)
        waits.duties(self.store, 120)
        lease = self.store.write(lambda tx: claims.acquire(tx, "observe", "threads", "w", 30))
        [sample] = reach.candidates(self.db, unittest.mock.Mock(), 120, {}, self.store.machine_id, force=True)
        state = dict(availability="dormant", status="completed", settled=True)
        self.store.write(lambda tx: reach.apply_sample(
            tx, lease, Adapter(), sample, state, time.time(), (claims.BOOT, time.monotonic()), 120))
        self.assertEqual(self.presence(far)["wake_error"], "uncertain")
        self.assertIn("STRANDED " + self.alias("c") + " · wake uncertain", self.inbox())

    def test_unreachable_supervisor_replaces_nobody(self):
        far = self.start("c", "director")
        self.sampled(far)
        near = self.token("a").seat
        self.sampled(self.start("b"))
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (near,))
        self.db.execute("INSERT INTO threads(seat,provider,thread,availability,refreshed_at) "
                        "VALUES(?,'t3','near','dormant',?)", (near, time.time()))
        self.db.execute("UPDATE threads SET availability='idle-unsettled' WHERE seat=?", (far,))
        check = lambda: self.store.write(lambda tx: (
            router.replaced(tx, near, "director", "main", ""), router.reachable(tx, far),
            router.reachable(tx, far, candidate=True)))
        self.assertEqual(check(), (True, True, True))
        self.contact(31)
        self.assertEqual(check(), (False, True, False))
        self.db.execute("INSERT OR IGNORE INTO topics(id,address) VALUES('issue:9','issue:9')")
        self.db.execute("INSERT INTO topic_links VALUES('issue:9','main','')")
        self.assertEqual(self.store.write(lambda tx: router.release_recipient(tx, far, "issue:9")), near)

    def test_server_without_machines_costs_nothing(self):
        self.start("b")
        alias = self.alias("b")
        seen = []
        # Only the first machine creates this directory.
        shutil.rmtree(self.folder)
        machines.write_server(self.folder)
        self.fresh()
        self.assertFalse(claims.serving(self.store.machine_id))
        self.db.set_trace_callback(seen.append)
        self.addCleanup(self.db.set_trace_callback, None)
        used = AssertionError("used without machines")
        with patch.object(machines, "attend", side_effect=used), patch.object(machines, "summary", side_effect=used), \
                patch.object(machines, "outage", side_effect=used), patch.object(claims, "machine_of", side_effect=used):
            waits.duties(self.store, 120)
            self.run_as("a", "report", "board:main")
            key = self.run_as("a", "board", "assign", "issue:5", "--role", "owner").split()[2]
            self.run_as("b", "seat", "start", "owner", "--assignment", key)
            self.run_as("a", "board", "assign", "issue:5", "--role", "owner", "--from", alias)
            self.run_as("b", "seat", "start", "owner", "--assignment", key)
            self.run_as("a", "board", "release", key)
            self.store.write(lambda tx: seats.alert(tx, self.token("b").seat, "text", child_hint="hint"))
            self.run_as("a", "seat", "retire", alias)
        extra = [sql for sql in seen if "outage" in sql or "alias,instance FROM presence" in sql
                 or "instance,refreshed_at FROM presence" in sql or sql.startswith("SELECT project_id FROM project")]
        self.assertEqual(extra, [])
        self.assertGreater(len(seen), 50)
        # A wait turn makes no JSON of its own identity.
        ticket = self.store.write(lambda tx: waits.arm(tx, self.token("a"), {}, 0.05, 0, False, claims.identity()))
        with patch.object(Instance, "key", unittest.mock.PropertyMock(side_effect=used)):
            listen(self.store, ticket, self.duties(), 0.01, self.people["a"])

    def duties(self):
        result = unittest.mock.Mock()
        result.host.layers = self.layers
        return result

    def test_a_decision_reads_the_current_record(self):
        self.people["c"] = replace(self.people["c"], thread="", thread_provider="")
        far = self.start("c")
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (far,))
        # This process read the record of a moment ago, and then the machine stopped to answer.
        self.assertIsNone(machines.outage(self.store.machine_id, SPOKE))
        machines.write(self.folder, SPOKE, contact=silent(31), gone=[PROCESS])
        self.assertIsNone(self.store.write(lambda tx: waits.retire_idle(tx, far, time.time())))
        self.assertIsNone(self.presence(far)["retired"])

    def test_a_reboot_outdates_the_sample_at_once(self):
        far = self.start("c")
        self.sampled(far)
        self.assertIsNone(machines.outage(self.store.machine_id, SPOKE))
        machines.write(self.folder, SPOKE, generation=2, boot=LATER, contact=machines.contact())
        self.assertIsNone(self.store.write(lambda tx: waits.retire_idle(tx, far, time.time())))

    def test_a_reboot_during_a_batch_of_retirements(self):
        far = self.start("c")
        self.sampled(far)

        def batch(tx):
            self.assertIsNone(machines.outage(tx.machine_id, SPOKE))
            machines.write(self.folder, SPOKE, generation=2, boot=LATER, contact=machines.contact())
            return waits.retire_idle(tx, far, time.time())

        self.assertIsNone(self.store.write(batch))
        self.assertIsNone(self.presence(far)["retired"])

    def test_every_end_of_a_wake_keeps_the_hold_during_an_outage(self):
        far = self.start("c")
        lease = self.store.write(lambda tx: claims.acquire(tx, "wake", far, "w", 30))
        for error in (None, "machine unreachable", "uncertain"):
            with self.subTest(error=error):
                self.db.execute("UPDATE threads SET wake_error='pending',wake_boot=?,wake_until=?", (claims.BOOT, lease.until))
                self.contact(31)
                self.store.write(lambda tx: reach.finish(tx, lease, error))
                self.assertEqual(self.presence(far)["wake_error"], "pending")
                self.contact(0)
                self.store.write(lambda tx: reach.finish(tx, lease, error))
                self.assertEqual(self.presence(far)["wake_error"], error)

    def test_outage_during_a_wake_keeps_the_hold_and_sends_nothing(self):
        far = self.start("c")
        self.sampled(far)
        row = dict(self.presence(far), seat=far, through=None)
        lease = self.store.write(lambda tx: claims.acquire(tx, "wake", far, "w", 30))
        self.db.execute("UPDATE threads SET wake_error='pending',wake_boot=?,wake_until=?", (claims.BOOT, lease.until))
        self.contact(31)
        self.assertFalse(self.store.write(lambda tx: reach.before_send(tx, lease, row, 120)))
        self.store.write(lambda tx: reach.record_wake(
            tx, lease, row, None, time.time(), dict(availability="archived"), None, False))
        self.assertEqual((self.presence(far)["wake_error"], self.presence(far)["availability"]), ("pending", "dormant"))

    def test_only_a_reported_process_frees_a_seat(self):
        self.people["c"] = replace(self.people["c"], thread="", thread_provider="")
        far = self.start("c")
        self.db.execute("UPDATE seats SET last_seen=1 WHERE id=?", (far,))
        retire = lambda: self.store.write(lambda tx: waits.retire_idle(tx, far, time.time()))
        self.assertIsNone(retire())
        self.contact(0, gone=[PROCESS])
        self.assertTrue(retire())

    def test_wait_ends_with_its_agent_and_not_with_the_link(self):
        self.start("c")
        instance = self.people["c"]
        ticket = self.store.write(lambda tx: waits.arm(
            tx, self.token("c"), {}, 0.05, 0, False, claims.identity()))
        duties = unittest.mock.Mock()
        self.contact(31)
        self.assertIn("timed out", listen(self.store, ticket, duties, 0.01, instance).render(self.store))
        self.contact(0, gone=[PROCESS])
        with self.assertRaisesRegex(Failure, "FENCED"):
            listen(self.store, ticket, duties, 0.01, instance)

    def test_same_session_on_two_machines(self):
        near = Instance(self.layers["machine_id"], claims.identity(), "same")
        far = Instance(SPOKE, PROCESS, "same", remote=True)
        # Local routes are stored in live databases.
        self.assertEqual(near.route, "session:same")
        self.assertEqual(replace(near, child=True).route, 'child:["session:same", "same", ""]')
        self.people.update(x=near, y=far, z=replace(far, child=True, agent="reader"))
        self.start("x")
        self.start("y")
        self.assertNotEqual(self.alias("x"), self.alias("y"))
        self.assertIn(SPOKE, self.people["z"].route)
        self.assertNotIn("Duplicate instance", self.inbox())

    def test_parent_and_live_child_on_a_spoke_keep_their_seats(self):
        for thread in ("shared", ""):
            with self.subTest(thread=thread):
                parent = replace(self.people["c"], native="n" + thread, thread=thread,
                                 thread_provider="t3@server3" if thread else "")
                child = replace(parent, process=BOOT + "/pid:[1]/78/1000", child=True)
                self.people.update(p=child, q=replace(parent, process=BOOT + "/pid:[1]/79/1000"))
                seat = self.start("p", "reviewer")
                self.start("q")
                self.assertNotEqual(self.token("q").seat, seat)
                self.token("p").check(self.db)
        # The link reported the child, so its next process continues the seat.
        self.contact(0, gone=[child.process])
        self.people["r"] = replace(child, process=BOOT + "/pid:[1]/80/1000")
        self.run_as("r", "inbox")
        self.assertEqual(self.token("r").seat, seat)
        self.assertNotIn("Duplicate instance", self.inbox())

    def test_text_for_an_unreachable_machine(self):
        self.start("c", topic="issue:1")
        far = self.token("c").seat
        self.sampled(far)
        alias = self.alias("c")
        self.contact(31)
        listed = next(line for line in self.run_as("a", "seat", "list").splitlines() if alias in line)
        self.assertIn(" · unreachable since ", listed)
        self.assertNotIn("dormant", listed)
        report = self.run_as("a", "report", "board:main")
        self.assertRegex(report, r"server3 · unreachable since .* UTC · 1 seat, 1 assignment\n")
        self.assertNotIn("no waiter", next(x for x in report.splitlines() if x.startswith(alias + " · owner")))
        self.assertIn(f"{alias} · not woken · unreachable since ", self.run_as("a", "inbox", "ask", alias, "there?"))
        page = self.run_as("a", "inbox", "--wait", "--timeout", "0.05")
        self.assertRegex(page, r"server3 · unreachable since .* · 1 seat, 1 assignment")
        # The page can also have a notice about the T3 copy of the question, which names the seat.
        self.assertFalse([line for line in page.splitlines() if line.startswith(alias + " · ")])
        found = []
        for _ in range(50):
            found.clear()
            try:
                doctor.state(self.layers, {}, lambda text, step: found.append((text, step)))
                break
            except doctor.ConcurrentWrite:
                time.sleep(0.05)
        self.assertEqual([step for text, step in found if text.startswith("server3 · unreachable")], ["aos serve status"])
        self.assertFalse([text for text, _ in found if text.startswith(alias)])
        moved = self.run_as("a", "board", "assign", "issue:1", "--role", "owner", "--from", alias)
        self.assertRegex(moved, rf"pending · server3 · unreachable since .* · {alias} may still work and has not been told")

    def test_one_notice_for_an_outage(self):
        self.start("c", topic="issue:1")
        titles = lambda: [r[0] for r in self.db.execute("SELECT title FROM mail WHERE instr(title,'server3')=1")]

        def turn(seconds):
            self.contact(seconds)
            waits.duties(self.store, 120)

        turn(299)
        self.assertEqual(titles(), [])
        turn(301)
        self.assertRegex(titles()[0], r"unreachable since .* · 1 seat, 1 assignment · .*aos serve status")
        # Neither a later turn nor a restart of the hub repeats it.
        self.db.execute("UPDATE leases SET boot='earlier' WHERE kind='outage'")
        turn(400)
        self.assertEqual(len(titles()), 1)
        self.assertIn("server3 · unreachable", self.inbox())
        turn(0)
        self.assertNotIn("server3 · unreachable", self.inbox())
        self.assertEqual(self.row("SELECT count(*) FROM leases WHERE kind='outage'")[0], 0)
        (self.folder / "server.json").unlink()
        turn(301)
        self.assertIn("aos serve is down since", titles()[1])

    def test_removal_ends_the_notice(self):
        self.start("c", topic="issue:1")
        opened = lambda: self.row("SELECT count(*) FROM leases WHERE kind='outage'")[0]
        for fields in (dict(projects=[]), dict(projects=["another"])):
            with self.subTest(fields=fields):
                self.contact(301)
                waits.duties(self.store, 120)
                self.assertEqual(opened(), 1)
                path = self.folder / "machines" / f"{SPOKE}.json"
                text = path.read_text()
                path.write_text("{")  # An unreadable record proves nothing.
                self.fresh()
                waits.duties(self.store, 120)
                self.assertEqual(opened(), 1)
                path.write_text(text)
                machines.write(self.folder, SPOKE, **fields)
                self.fresh()
                waits.duties(self.store, 120)
                self.assertEqual(opened(), 0)
                self.assertNotIn("server3 · unreachable", self.inbox())

    def test_provider_name_and_hints(self):
        self.assertTrue(claims.t3("t3") and claims.t3("t3@server3"))
        self.assertFalse(claims.t3(None) or claims.t3("t3x") or claims.t3("other@t3"))
        for name, expected in (("t3", 1), ("t3@server3", 1), ("t3x", 0), (None, None)):
            self.assertEqual(self.db.execute(
                f"SELECT {claims.t3_sql('p')} FROM (SELECT ? AS p)", (name,)).fetchone()[0], expected)
        far = self.start("c")
        self.sampled(far, "waiting")
        self.db.execute("UPDATE threads SET hint='wake with T3 tool'")
        row, here = self.presence(far), self.store.machine_id
        here.caller = str(here)
        self.assertIn("aos inbox send " + row["alias"], waits.describe(row, 120, here))
        # An agent on that machine can use its own T3. It cannot reach a thread of the hub.
        here.caller = SPOKE
        self.assertIn("wake with T3 tool", waits.describe(row, 120, here))
        near = dict(row, provider="t3", instance=self.people["a"].key)
        self.assertEqual(claims.hint(near, here, "T3 call"), "aos inbox send " + row["alias"])

    def test_remote_reads_have_their_own_limit(self):
        read = []

        class Adapter:
            threads = unittest.mock.Mock(**{"using_mcp.return_value": True})

            def __init__(self, name):
                self.name = name

            def observe(self, thread, timeout):
                read.append((self.name, thread))
                raise ValueError

        def rows(name):
            return [dict(provider=name, project="", thread=f"{name}{i}", seat=f"{name}{i}", unobserved=0, claimed=0,
                         instance=None, availability=None, active_run=None, settled_at=None, archived=None, wake_error=None, delay=None,
                         pending=0, restriction=None) for i in range(5)]

        batch = [row for pair in zip(rows("t3@server3"), rows("t3")) for row in pair]
        harness = unittest.mock.Mock(**{"for_provider.side_effect": Adapter})
        with patch.object(reach, "candidates", side_effect=lambda *a, **k: self.found(batch, a[3], harness)), \
                patch.object(reach, "apply_sample"), \
                patch.object(Adapter, "maintain", create=True):
            reach.refresh(self.store, harness, 120)
        self.assertEqual([name for name, _ in read], ["t3"] * reach.MAX_SHOWS + ["t3@server3"] * reach.MAX_SHOWS)

    def test_full_hub_batch_does_not_starve_remote_seats(self):
        def row(name, i):
            return dict(provider=name, thread=f"{name}{i}", claimed=0)

        def rows(*args, **kwargs):
            yield from (row("t3", i) for i in range(200))
            yield row("t3@server3", 0)

        for serving, count in ((True, 1), (False, 0)):
            with patch.object(reach, "candidates", side_effect=rows), patch.object(reach, "sample_batch") as sample, \
                    patch.object(claims, "serving", return_value=serving):
                reach.refresh(self.store, None, 120)
            batch = sample.call_args.args[3]
            self.assertEqual(len(batch), reach.BATCH + count)
            self.assertEqual(sum(claims.remote(item["provider"]) for item in batch), count)

    def found(self, batch, routes, harness):
        for row in batch:
            routes.setdefault(row["provider"], harness.for_provider(row["provider"]))
            yield row


if __name__ == "__main__":
    unittest.main()
