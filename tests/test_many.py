"""One command, several seats: one direct message each."""

import io
import json
import os
from pathlib import Path
import shlex
import sqlite3
import subprocess
import threading
import time
from unittest.mock import patch

from aos.core import claims, seats
from aos.core.store import Failure
from aos.host import duties, many, reach
from aos.plugins import coordination
from aos.sdk import Instance
from tests import thread_state
from tests.test_coordination import CoordinationCase

TEXT = "HOLD until 05:50: full runs"


class Many(CoordinationCase):
    def setUp(self):
        super().setUp()
        self.log = self.cwd / "calls"
        thread_state.stub(self.cwd)
        self.enterContext(patch.dict(
            os.environ, TEST_CALLS=str(self.log), TEST_MODE="settled",
            PATH=str(self.cwd) + os.pathsep + os.environ["PATH"], T3CODE_THREAD_ID="sender"))
        self.db.execute("UPDATE maintenance SET swept=?,backed=?", (time.time(), time.time()))
        self.run_as("a", "seat", "start", "director")
        self.jobs = []
        self.enterContext(patch.object(duties.Duties, "wake", lambda _, ids: self.jobs.append(ids) or True))

    def crew(self, count, *, threads=False):
        for i in range(count):
            self.people[f"p{i}"] = Instance(self.layers["machine_id"], claims.identity(), f"p{i}", **(
                dict(thread=f"t{i}", thread_provider="t3") if threads else {}))
            self.run_as(f"p{i}", "seat", "start", "owner")
        if threads:
            self.db.execute("UPDATE seats SET last_seen=1 WHERE id IN (SELECT seat FROM threads)")
            self.db.execute("UPDATE threads SET availability='dormant',status='completed',settled=1,archived=0,"
                            "project='other',refreshed_at=?", (time.time(),))
        return [self.alias(f"p{i}") for i in range(count)]

    def retire(self, p):
        self.db.execute("UPDATE seats SET retired=1 WHERE id=?", (self.token(p).seat,))

    def mail(self, title=TEXT):
        """The recipients of each message with this title."""
        return [r[0] for r in self.db.execute(
            """SELECT s.alias FROM mail m JOIN obligations o ON o.subject=m.subject JOIN seats s ON s.id=o.seat
               WHERE m.title=? ORDER BY s.number""", (title,))]

    def refuse(self, *words, code="USAGE"):
        with self.assertRaises(Failure) as caught:
            self.run_as("a", "inbox", *words)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def test_each_seat_gets_its_own_message(self):
        crew = self.crew(3)
        receipt = self.run_as("a", "inbox", "send", crew[0], crew[1], "--local", crew[0], self.alias("a"), crew[2], TEXT)
        self.assertRegex(receipt, r"^3 saved · local DM · m\d+-m\d+")
        self.assertEqual(self.mail(), crew)
        topics = {r[0] for r in self.db.execute("SELECT topic FROM messages m JOIN mail p ON p.subject=m.id WHERE title=?", (TEXT,))}
        self.assertEqual(len(topics), 3)

    def test_each_question_needs_its_own_answer(self):
        crew = self.crew(2)
        self.run_as("a", "inbox", "ask", *crew, "When?")
        first = self.row("""SELECT 'm'||m.number FROM messages m JOIN mail p ON p.subject=m.id JOIN obligations o ON o.subject=m.id
                            WHERE p.title='When?' AND o.seat=?""", self.token("p0").seat)[0]
        self.run_as("p0", "inbox", "reply", first, "Soon")
        self.assertEqual(self.mail("Soon"), [self.alias("a")])
        opened = self.db.execute("""SELECT o.seat FROM obligations o JOIN mail p ON p.subject=o.subject
                                    WHERE p.title='When?' AND o.needs_response AND o.closed IS NULL""").fetchall()
        self.assertEqual([r[0] for r in opened], [self.token("p1").seat])

    def test_wrong_lists_save_nothing(self):
        crew = self.crew(2)
        for words, text in (
            ((*crew, "pr:1", TEXT), "seats only, not pr:1"),
            ((crew[0], "board:main", TEXT), "board:main"),
            ((*crew, crew[0]), "No subject"),
            ((crew[0], "@owner-98", "@owner-99", TEXT), "Unknown @owner-98, @owner-99"),
            ((*crew, TEXT, "--public"), "--public"),
            ((*crew, TEXT, "--lane", "api"), "--lane"),
            ((self.alias("a"), self.alias("a"), TEXT), "you are the only recipient"),
        ):
            with self.subTest(text):
                self.assertIn(text, str(self.refuse("send", *words).details["message"]))
        self.assertEqual(self.mail(), [])

    def test_one_address_keeps_its_rules(self):
        crew = self.crew(2)
        one = self.run_as("a", "inbox", "send", crew[0], "--local", crew[1])
        self.assertRegex(one, r"^m\d+ · saved · local DM")
        self.assertEqual(self.mail(crew[1]), [crew[0]])
        self.retire("p0")
        self.assertRegex(self.run_as("a", "inbox", "send", crew[0], TEXT), r"^m\d+ · saved")
        self.assertEqual(self.jobs, [])

    def test_retired_seats_are_skipped_and_named(self):
        crew = self.crew(4)
        self.retire("p1")
        receipt = self.run_as("a", "inbox", "send", *crew, TEXT)
        self.assertIn(f"skipped {crew[1]} · retired", receipt)
        self.assertEqual(self.mail(), [crew[0], *crew[2:]])
        self.retire("p0")
        self.assertIn("all 2 seats are retired", self.refuse("send", *crew[:2], TEXT).details["message"])

    def test_a_seat_can_retire_during_the_command(self):
        crew = self.crew(3)
        original = many.save

        def late(*args):
            self.retire("p2")
            return original(*args)
        with patch.object(many, "save", late):
            receipt = self.run_as("a", "inbox", "send", *crew, TEXT)
        self.assertIn(f"skipped {crew[2]} · retired", receipt)
        self.assertEqual(self.mail(), crew[:2])
        known = {r[0] for r in self.db.execute("SELECT name FROM files")}
        bodies = self.host.store.root / "messages/bodies"
        self.assertEqual([x.name for x in bodies.iterdir() if "messages/bodies/" + x.name not in known], [])

    def test_a_failed_cleanup_does_not_change_what_was_saved(self):
        crew = self.crew(9)
        original, unlink, refused = many.save, Path.unlink, []

        def late(*args):
            self.retire("p2")
            return original(*args)

        def refuse(path, **options):
            if path.suffix == ".stage" or path.parent.name != "bodies":
                return unlink(path, **options)
            refused.append(path)
            raise PermissionError
        with patch.object(many, "save", late), patch.object(Path, "unlink", refuse):
            receipt = self.run_as("a", "inbox", "send", *crew, TEXT)
        self.assertEqual(len(refused), 1)
        self.assertTrue(receipt.startswith("8 saved"), receipt)
        self.assertEqual(self.mail(), [x for x in crew if x != crew[2]])

    def test_mentions_add_no_copies(self):
        crew = self.crew(3)
        self.run_as("a", "inbox", "send", *crew[:2], f"Ask {crew[2]} now")
        self.assertEqual(self.mail(f"Ask {crew[2]} now"), crew[:2])

    def test_stdin_is_read_once_and_verbose_names_each_seat(self):
        crew = self.crew(3)
        with patch.object(coordination.sys, "stdin", io.TextIOWrapper(io.BytesIO(b"long text"))):
            receipt = self.run_as("a", "inbox", "send", *crew, TEXT, "--body-file", "-", "--verbose")
        for alias in crew:
            self.assertRegex(receipt, rf"{alias} · m\d+ · ")
        self.assertEqual(self.row("SELECT count(*) FROM files f JOIN mail m ON m.subject=f.subject WHERE title=? AND size=9",
                                  TEXT)[0], 3)
        data = self.run_as("a", "inbox", "send", *crew, TEXT, structured=True)
        self.assertEqual([row["seat"] for row in data["saved"]], crew)

    def test_fifty_seats_with_a_busy_database(self):
        crew = self.crew(50)
        stop = threading.Event()

        def load():
            with sqlite3.connect(self.host.store.path, timeout=10, isolation_level=None) as db:
                while not stop.is_set():
                    db.execute("BEGIN IMMEDIATE")
                    time.sleep(0.02)
                    db.execute("COMMIT")
                    time.sleep(0.005)
        thread = threading.Thread(target=load)
        thread.start()
        try:
            receipt = self.run_as("a", "inbox", "send", *crew, TEXT)
        finally:
            stop.set()
            thread.join()
        self.assertTrue(receipt.startswith("50 saved"), receipt)
        self.assertEqual(self.mail(), crew)

    def test_failure_part_way_names_the_rest_and_the_command_reaches_only_them(self):
        crew = self.crew(11, threads=True)
        title = "It's $HOME \"now\" `x`"
        original, count = many.save, []

        def fail(*args):
            count.append(1)
            if len(count) == 2:
                raise Failure("STATE_BUSY")
            return original(*args)
        with patch.object(many, "save", fail):
            error = self.refuse("send", *crew, title, code="STATE_BUSY")
        self.assertEqual(error.exit_code, 75)
        self.assertIn("8 of 11 saved", error.details["message"])
        self.assertIn("not sent " + ", ".join(crew[8:]), error.details["message"])
        # The saved seats are still woken, here or in the job.
        sent = [json.loads(x)[1] for x in self.log.read_text().splitlines() if json.loads(x)[0] == "send"]
        self.assertEqual(len(sent) + len(self.jobs[0] if self.jobs else []), 8)
        words = subprocess.run(["sh", "-c", "printf '%s\\0' " + error.details["next"].removeprefix("aos ")],
                               capture_output=True, text=True, check=True).stdout.split("\0")[:-1]
        self.assertEqual(words, ["inbox", "send", *crew[8:], title])
        self.run_as("a", *words)
        self.assertEqual(self.mail(title), crew)

    def test_sender_can_find_what_was_saved(self):
        crew = self.crew(10)
        original, count = many.save, []

        def fail(*args):
            count.append(1)
            if len(count) == 2:
                raise Failure("STATE_BUSY")
            return original(*args)
        with patch.object(many, "save", fail):
            self.refuse("send", *crew, TEXT, code="STATE_BUSY")
        self.run_as("p0", "ack", "m" + str(self.row("""SELECT m.number FROM messages m JOIN obligations o ON o.subject=m.id
            JOIN mail p ON p.subject=m.id WHERE p.title=? AND o.seat=?""", TEXT, self.token("p0").seat)[0]))
        self.run_as("p9", "inbox", "send", self.alias("a"), "From the seat")
        self.run_as("a", "inbox", "send", crew[9], "Other news")
        self.assertNotIn(TEXT, str(self.run_as("a", "inbox", "list", "--seat", crew[0])))
        self.assertIn(TEXT, str(self.run_as("a", "inbox", "read", crew[0])))
        self.assertIn(TEXT, str(self.run_as("a", "inbox", "list", "--seat", crew[1])))
        unsent = str(self.run_as("a", "inbox", "read", crew[9]))
        self.assertIn("Other news", unsent)
        self.assertNotIn(TEXT, unsent)

    def test_history_accepts_a_seat_name(self):
        from aos.host.services import Services
        services = Services(self.layers, self.host.store)
        with patch("aos.host.services.reader.page", lambda root, **args: args):
            self.assertEqual(services.events((("seat", self.alias("a")),)), dict(seat=self.token("a").seat))
            self.assertEqual(services.events((("seat", "raw"),)), dict(seat="raw"))
            with self.assertRaises(Failure):
                services.events((("seat", "@owner-99"),))

    def test_repeat_command_keeps_the_options(self):
        batch = many.Many((), (), "ask", "-x y", ("--body-file=-a b.md", "--local"))
        words = shlex.split(batch.again(["@o-1", "@o-2"]))
        self.assertEqual(words[:3], ["aos", "inbox", "ask"])
        opts = coordination.parse("inbox ask", words[3:]).prepare.args[1]
        self.assertEqual((opts.addresses, opts.title, opts.body_file, opts.local),
                         (("@o-1", "@o-2"), "-x y", "-a b.md", True))

    def test_repeat_command_for_stdin_is_valid(self):
        crew = self.crew(10)
        original, count = many.save, []

        def fail(*args):
            count.append(1)
            if len(count) == 2:
                raise Failure("STATE_BUSY")
            return original(*args)
        text = lambda: patch.object(coordination.sys, "stdin", io.TextIOWrapper(io.BytesIO(b"long text")))
        with text(), patch.object(many, "save", fail):
            error = self.refuse("send", *crew, TEXT, "--body-file", "-", code="STATE_BUSY")
        self.assertIn("Give the same text again", error.details["message"])
        with text():
            self.run_as("a", *shlex.split(error.details["next"])[1:])
        self.assertEqual(self.mail(), crew)

    def test_commit_without_an_answer_still_wakes(self):
        crew = self.crew(3, threads=True)
        store = self.host.store
        write = store.write
        lost = []

        def unknown(handler, **options):
            result = write(handler, **options)
            if self.mail() and not lost:
                lost.append(1)
                store.wake_targets.clear()
                store.told.clear()
                raise Failure("STORAGE", unknown=True)
            return result
        with patch.object(store, "write", unknown):
            receipt = self.run_as("a", "inbox", "send", *crew, TEXT)
        self.assertTrue(lost)
        self.assertTrue(receipt.startswith("3 saved"), receipt)
        sent = [json.loads(x)[1] for x in self.log.read_text().splitlines() if json.loads(x)[0] == "send"]
        self.assertEqual(len(sent) + sum(map(len, self.jobs)), 3)

    def test_slow_reservation_sends_nothing_and_marks_no_attempt(self):
        crew = self.crew(1, threads=True)
        clock, late = time.monotonic, [0]
        self.enterContext(patch("aos.host.reach.time.monotonic", lambda: clock() + late[0]))
        original = reach.before_send

        def slow(*args, **options):
            late[0] = 6  # The write had to wait for the database.
            return original(*args, **options)
        with patch.object(reach, "before_send", slow):
            receipt = self.run_as("a", "inbox", "send", crew[0], TEXT)
        self.assertIn("not woken · wake budget", receipt)
        self.assertFalse(any('"send"' in x for x in self.log.read_text().splitlines()))
        self.assertIsNone(self.row("SELECT wake_error FROM threads")[0])
        self.assertIsNone(self.row("SELECT 1 FROM leases WHERE kind IN ('wake-through','wake-run')"))

    def test_seats_without_time_go_to_one_job(self):
        crew = self.crew(4, threads=True)
        with patch.dict(self.layers["runtime"], wake_verify_seconds=5), patch.object(
                reach, "attempt", lambda store, adapter, row, *_: (
                    setattr(store, "wake_deadline", 0), f"woke {row['alias']} (T3 thread x)")[1]):
            receipt = self.run_as("a", "inbox", "send", *crew, TEXT)
        job, = self.jobs
        self.assertEqual(len(job), 3)
        self.assertIn("woke 1", receipt)
        self.assertRegex(receipt, r"wake later @.*, @.*, @.* · AOS continues in the background")
        with patch.object(duties.Duties, "wake", lambda *_: False), patch.object(reach, "deliver", lambda *a, **k: (
                [f"{x} · not woken · wake budget · hint" for x in crew], {})):
            self.assertIn(", ".join(crew) + " · not woken · wake budget", self.run_as("a", "inbox", "send", *crew, TEXT))

    def test_job_wakes_twenty_seats_one_after_another(self):
        crew = self.crew(20, threads=True)
        with patch.object(reach, "deliver", lambda store, *a, **k: (store.wake_targets.clear(), (
                [f"{x} · not woken · wake budget" for x in crew], {}))[1]):
            self.run_as("a", "inbox", "send", *crew, TEXT)
        job, = self.jobs
        self.assertEqual(len(job), 20)
        duties.wake_seats(self.host.store, self.layers, job)
        sent = [json.loads(x)[1] for x in self.log.read_text().splitlines() if json.loads(x)[0] == "send"]
        self.assertEqual(sorted(sent), sorted(f"t{i}" for i in range(20)))

    def test_slow_read_sends_nothing_and_leaves_no_hold(self):
        crew = self.crew(2, threads=True)
        clock = time.monotonic
        late = [0]

        def read(threads, thread, timeout=4):
            late[0] += 100
            return dict(availability="dormant", latest_run="old", status="completed")
        threads = self.layers.providers["fake"].for_provider("t3").threads
        self.enterContext(patch("aos.adapters.harness.time.monotonic", lambda: clock() + late[0] * 0.06))
        with patch.object(type(threads), "observe", read):
            receipt = self.run_as("a", "inbox", "send", *crew, TEXT)
        self.assertIn("wake later", receipt)
        self.assertEqual([r[0] for r in self.db.execute("SELECT wake_error FROM threads")], [None, None])
        self.assertIsNone(self.row("SELECT 1 FROM leases WHERE kind='wake-through'"))
        self.assertNotIn("STRANDED", self.run_as("a", "inbox"))
        duties.wake_seats(self.host.store, self.layers, self.jobs[0])
        self.assertEqual(sum('"send"' in x for x in self.log.read_text().splitlines()), 2)

    def test_old_notice_text_survives_the_upgrade(self):
        crew = self.crew(1, threads=True)
        seat = self.token("p0").seat
        boss = self.token("a").seat
        for text in (seats.OLD_UNCERTAIN, seats.UNCERTAIN):
            self.db.execute("UPDATE threads SET wake_error='uncertain'")
            self.db.execute("UPDATE seats SET deaf_since=1,parent=? WHERE id=?", (boss, seat))
            self.host.store.write(lambda tx: seats.alert(tx, seat, f"STRANDED {crew[0]} · {text}", urgent=True))
            still = lambda: self.row("""SELECT count(*) FROM obligations o JOIN mail m ON m.subject=o.subject
                                        WHERE m.title LIKE 'STRANDED%' AND o.closed IS NULL""")[0]
            self.host.store.write(lambda tx: seats.clear_alerts(tx, seat))
            self.assertEqual(still(), 1)
            self.db.execute("UPDATE threads SET wake_error=NULL")
            self.host.store.write(lambda tx: seats.clear_alerts(tx, seat))
            self.assertEqual(still(), 0)
