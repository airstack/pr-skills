"""Comments that existed before AOS watched a topic are history, not questions."""

from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from aos.adapters.github import iso
from aos.core import Failure, claims, earlier, mail, retention, topics, waits
from aos.host import poll, projects
from aos.host.cli import Host
from aos.sdk import Instance, Outcome
from tests.base import retry_fixture_writes
from tests.test_host import repo
from tests.test_providers import Replay

DAY = 86400


class EarlierComments(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, AIRSTACK_AOS_HOME=str(self.tmp / "home")))
        root = self.tmp / "repo"
        path = repo(root)
        (path / "project.jsonc").write_text(json.dumps(dict(
            id="p7", account="sample", bots=["service"],
            boards={"main": dict(repo="sample/project", repo_id=101, lanes=["x"])},
            adapters={"forge": "github"},
        )))
        projects.register(root, "dev", "test")
        self.host = Host(projects.resolve(root))
        self.addCleanup(self.close)
        self.client = Replay(self.tmp / "remote")
        self.client.skew = 0
        self.template = self.client.rows()[0]
        for provider in ("github", "github-issues"):
            self.host.providers[provider].client = self.client
        retry_fixture_writes(self.host.store)
        self.db = self.host.store.db
        self.enterContext(patch("aos.host.sync.ensure"))
        self.people = [Instance("dev", claims.identity(), str(i)) for i in range(3)]

    def close(self):
        self.host.close()
        if hasattr(self.host.writer, "worker"):
            self.host.writer.worker.wait(timeout=5)

    def call(self, *words, actor=1, **flags):
        return self.host.dispatch(words, instance=self.people[actor], **flags)[0]

    def one(self, sql):
        return self.db.execute(sql).fetchone()[0]

    def row(self, key, created=-DAY, updated=None, **fields):
        now = time.time() + self.client.skew
        return dict(self.template, id=key, body=f"Note {key}", created_at=iso(now + created),
                    updated_at=iso(now + (created if updated is None else updated))) | fields

    def own(self, address="issue:13"):
        key = self.call("board", "assign", address, "--role", "owner", "--lane", "x", actor=0).split()[2]
        self.call("seat", "start", "owner", "--assignment", key)
        self.seat = self.one(f"SELECT claimant FROM assignments WHERE id='{key}'")

    def poll(self, address="issue:13"):
        source = topics.source(self.host.layers, address.replace(":", ":sample/project#"))
        return poll.refresh(self.host.store, source.key, self.host.providers[source.provider], interval=0)

    def scan(self, address="issue:13"):
        for _ in range(10):
            page = self.poll(address)
            if page.coverage == "complete":
                return page
        self.fail("unbounded scan")

    def questions(self):
        return [r[0] for r in self.db.execute(
            """SELECT p.title FROM obligations o JOIN mail p ON p.subject=o.subject AND p.rev=o.rev
               WHERE o.needs_response AND o.closed IS NULL ORDER BY p.title""")]

    def test_old_comments_are_one_line_without_work(self):
        self.client.save([self.row(i) for i in range(4)] + [self.row(4, author_association="NONE")])
        self.own()
        counter = self.one("SELECT max(counter) FROM seats")
        self.scan()
        self.assertEqual(self.questions(), [])
        self.assertFalse(waits.pending(self.db, self.seat))
        self.assertEqual(self.one("SELECT max(counter) FROM seats"), counter)
        for table in ("obligations", "pending_mail", "news WHERE wake"):
            self.assertEqual(self.one(f"SELECT count(*) FROM {table}"), 0)
        inbox = self.call("inbox")
        self.assertEqual(inbox.count("earlier comment"), 1)
        self.assertIn("NEWS issue:sample/project#13 · 5 earlier comments · "
                      "gh issue view 13 --repo sample/project --comments", inbox)
        self.assertNotIn("aos ack", inbox)
        # It is shown once. Later polls do not repeat it.
        self.scan()
        self.assertNotIn("earlier comment", self.call("inbox"))
        # The assignment is the only work.
        self.call("board", "complete", self.one("SELECT id FROM assignments"), actor=0)
        self.assertFalse(waits.has_work(self.db, self.seat))

    def test_question_between_the_claim_and_the_first_read(self):
        self.client.save([self.row(i) for i in range(5)])
        self.own()
        self.client.save(self.client.rows() + [self.row(9, created=0, body="Which API?")])
        self.scan()
        self.assertEqual(self.questions(), ["Which API?"])
        self.assertIn("5 earlier comments", self.call("inbox"))

    def test_question_before_a_late_claim_reaches_the_claimant(self):
        self.client.save([self.row(1)])
        key = self.call("board", "assign", "issue:13", "--role", "owner", "--lane", "x", actor=0).split()[2]
        self.client.save(self.client.rows() + [self.row(9, created=0, body="Which API?")])
        self.scan()
        self.assertIn("1 earlier comment ·", str(self.call("seat", "start", "owner", "--assignment", key)))
        self.assertEqual(self.questions(), ["Which API?"])
        self.assertNotIn("earlier comment", self.call("inbox"))

    def comment_for_owner(self, *, read=True):
        self.people[1] = replace(self.people[1], thread="one", thread_provider="t3")
        self.call("seat", "start", "director", actor=0)
        self.client.save([])
        self.own()
        self.scan()
        self.client.save([self.row(9, created=0, body="State of each item")])
        self.scan()
        self.assertEqual(self.questions(), ["State of each item"])
        if read:
            self.call("inbox")

    def finish(self):
        self.call("board", "complete", self.one("SELECT id FROM assignments"), actor=0)

    def end_thread(self):
        now = time.time()
        self.db.execute("UPDATE seats SET last_seen=? WHERE id=?", (now - 5, self.seat))
        self.db.execute("UPDATE obligations SET shown_at=? WHERE seat=? AND shown_at IS NOT NULL", (now - 5, self.seat))
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=? WHERE seat=?", (now, self.seat))
        self.host.store.write(lambda tx: waits.supervise(tx, self.seat, 0))

    def test_read_comment_does_not_strand_a_finished_owner(self):
        self.comment_for_owner()
        self.finish()
        self.assertEqual(self.questions(), ["State of each item"])  # The owner can still reply.
        self.end_thread()
        self.assertEqual(self.questions(), [])
        inbox = self.call("inbox", actor=0)
        self.assertNotIn("STRANDED", inbox)
        number = self.one("SELECT m.number FROM messages m JOIN mail p ON p.subject=m.id WHERE p.title='State of each item'")
        alias = self.one(f"SELECT alias FROM seats WHERE id='{self.seat}'")
        self.assertIn(f"NEWS issue:sample/project#13 · {alias} · seen, no reply · m{number} · State of each item", inbox)
        self.assertNotIn("ALERT", inbox)
        self.assertNotIn("seen, no reply", self.call("inbox", actor=0))
        self.assertIn("State of each item", self.call("inbox", "read", f"m{number}", actor=0))
        self.assertTrue(self.host.store.write(lambda tx: waits.retire_idle(tx, self.seat, time.time())))

    def test_seen_comments_use_indexes(self):
        self.comment_for_owner()
        queries = []
        self.db.set_trace_callback(queries.append)
        self.addCleanup(self.db.set_trace_callback, None)
        self.finish()
        self.end_thread()
        self.db.set_trace_callback(None)
        query = next(q for q in queries if "AS shown_comment" in q)
        plan = [row["detail"] for row in self.db.execute("EXPLAIN QUERY PLAN " + query)]
        self.assertFalse([line for line in plan if line.startswith("SCAN")], plan)

    def test_stranded_owner_recovers_after_it_read_the_comment(self):
        self.comment_for_owner()
        self.finish()
        self.db.execute("UPDATE seats SET deaf_since=1 WHERE id=?", (self.seat,))
        now = time.time()
        self.db.execute("UPDATE seats SET last_seen=? WHERE id=?", (now, self.seat))
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=? WHERE seat=?", (now + 1, self.seat))
        self.assertTrue(self.host.store.write(lambda tx: waits.retire_idle(tx, self.seat, time.time())))
        self.assertEqual(self.questions(), [])

    def test_unread_comment_stays_open_for_a_wake(self):
        self.comment_for_owner(read=False)
        self.finish()
        self.end_thread()
        self.assertEqual(self.questions(), ["State of each item"])
        self.assertTrue(waits.pending(self.db, self.seat))

    def test_acknowledged_comment_counts_as_seen(self):
        self.comment_for_owner(read=False)
        number = self.one("SELECT m.number FROM messages m JOIN mail p ON p.subject=m.id WHERE p.title='State of each item'")
        self.call("inbox", "read")
        self.call("ack", f"m{number}")
        self.assertFalse(waits.unread(self.db, self.seat))
        self.finish()
        self.assertEqual(self.questions(), ["State of each item"])
        self.end_thread()
        self.assertEqual(self.questions(), [])
        self.assertIn("seen, no reply", self.call("inbox", actor=0))

    def test_acknowledged_comment_closes_after_a_new_session(self):
        self.comment_for_owner()
        number = self.one("SELECT m.number FROM messages m JOIN mail p ON p.subject=m.id WHERE p.title='State of each item'")
        self.call("ack", f"m{number}")
        self.finish()
        now = time.time()
        self.db.execute("UPDATE obligations SET shown_at=NULL")
        self.db.execute("UPDATE seats SET deaf_since=1,last_seen=? WHERE id=?", (now, self.seat))
        self.db.execute("UPDATE threads SET availability='dormant',refreshed_at=? WHERE seat=?", (now + 1, self.seat))
        self.assertTrue(self.host.store.write(lambda tx: waits.retire_idle(tx, self.seat, time.time())))
        self.assertEqual(self.questions(), [])

    def reviewer_copy(self, *, read):
        self.people[1] = replace(self.people[1], thread="one", thread_provider="t3")
        self.call("seat", "start", "director", actor=0)
        self.client.save([])
        key = self.call("board", "assign", "issue:13", "--role", "reviewer", "--lane", "x", actor=0).split()[2]
        self.call("seat", "start", "reviewer", "--assignment", key)
        self.seat = self.one(f"SELECT claimant FROM assignments WHERE id='{key}'")
        self.scan()
        self.client.save([self.row(9, created=0, body="State of each item")])
        self.scan()
        if read:
            self.call("inbox")
        self.finish()
        self.end_thread()
        return self.one(f"SELECT count(*) FROM obligations WHERE seat='{self.seat}' AND closed IS NULL")

    def test_reviewer_that_saw_a_comment_owes_nothing(self):
        self.assertEqual(self.reviewer_copy(read=True), 0)
        self.assertNotIn("seen, no reply", self.call("inbox", actor=0))

    def test_unread_copy_of_a_reviewer_stays_open(self):
        self.assertEqual(self.reviewer_copy(read=False), 1)

    def test_resolve_of_a_message_names_the_command_that_closes_it(self):
        self.comment_for_owner()
        number = self.one("SELECT m.number FROM messages m JOIN mail p ON p.subject=m.id WHERE p.title='State of each item'")
        with self.assertRaises(Failure) as failed:
            self.call("inbox", "resolve", f"m{number}")
        self.assertIn(f"aos inbox reply m{number} ", failed.exception.details["next"])
        self.call("inbox", "reply", f"m{number}", "This is my own comment", "--local")
        self.assertEqual(self.questions(), [])
        alias = self.one(f"SELECT alias FROM seats WHERE id='{self.seat}'")
        self.call("inbox", "send", alias, "For your information", actor=0)
        number = self.one("SELECT m.number FROM messages m JOIN mail p ON p.subject=m.id WHERE p.title='For your information'")
        with self.assertRaises(Failure) as failed:
            self.call("inbox", "resolve", f"m{number}")
        self.assertEqual(failed.exception.details["next"], f"aos ack m{number}")
        self.call("ack", f"m{number}")
        self.assertFalse(self.one(f"SELECT count(*) FROM obligations WHERE seat='{self.seat}' AND closed IS NULL"))

    def test_read_comment_stays_open_while_the_owner_has_work(self):
        self.comment_for_owner()
        self.end_thread()
        self.assertEqual(self.questions(), ["State of each item"])

    def test_question_of_a_seat_stays_open_beside_a_read_comment(self):
        self.comment_for_owner()
        alias = self.one(f"SELECT alias FROM seats WHERE id='{self.seat}'")
        self.call("inbox", "ask", "board:main", "Which head? " + alias, actor=0)
        self.call("inbox")
        self.finish()
        self.end_thread()
        self.assertEqual(self.questions(), ["State of each item", "Which head? " + alias])
        self.assertIn("STRANDED", self.call("inbox", actor=0))

    def end_questions(self, at, limit=32):
        retention.batch(self.host.store, lambda: None, retention.Questions(at), at, limit)

    def end_topic(self, at):
        self.db.execute("UPDATE topics SET ended_at=? WHERE id LIKE 'issue:%#13'", (at,))

    def test_questions_end_with_their_topic(self):
        self.client.save([])
        self.own()
        self.scan()
        now = time.time()
        alias = self.one(f"SELECT alias FROM seats WHERE id='{self.seat}'")
        # The end comes before the poll that reads these comments.
        self.client.save([self.row(7, created=-9, body="Read"), self.row(8, created=-9, body="Unread"),
                          self.row(9, created=-9, body="Named " + alias), self.row(10, created=-2, body="Late"),
                          self.row(11, created=-9, updated=-2, body="Edited late")])
        self.scan()
        number = lambda title: "m%d" % self.one(
            f"SELECT number FROM messages m JOIN mail p ON p.subject=m.id WHERE p.title='{title}'")
        self.call("ack", number("Read"))
        self.call("inbox", "ask", "board:main", "Local? " + alias, actor=0)
        self.end_questions(now + 9000)
        self.assertEqual(len(self.questions()), 6)  # The issue is open.
        self.end_topic(now - 5)
        self.end_questions(now + 3500)
        self.assertEqual(len(self.questions()), 6)
        self.end_questions(now + 3700)
        self.assertEqual(self.questions(), ["Edited late", "Late", "Local? " + alias])
        text = self.call("inbox")
        self.assertNotIn(number("Read") + " ", text)
        for title in ("Unread", "Named " + alias):
            line = next(x for x in text.splitlines() if x.startswith("OPEN " + number(title)))
            self.assertNotIn("reply required", line)
        self.call("inbox", "reply", number("Unread"), "Still answered", "--local")
        self.call("ack", number("Named " + alias), number("Unread"))
        text = self.call("inbox")
        self.assertNotIn("Unread", text)
        self.assertNotIn("Named", text)

    def test_shown_comments_of_an_ended_topic_leave_the_inbox(self):
        self.client.save([])
        self.own()
        self.scan()
        now = time.time()
        self.client.save([self.row(7, created=-9, body="Before")])
        self.scan()
        self.call("inbox")
        self.client.save([self.row(7, created=-9, body="Before"), self.row(8, created=-8, body="Unseen"),
                          self.row(9, created=-2, body="Late")])
        self.scan()
        titles = lambda: [r[0] for r in self.db.execute(
            """SELECT p.title FROM obligations o JOIN mail p ON p.subject=o.subject AND p.rev=o.rev
               WHERE o.closed IS NULL ORDER BY p.title""")]
        self.end_questions(now + 9000)
        self.assertEqual(titles(), ["Before", "Late", "Unseen"])  # The issue is open.
        self.end_topic(now - 5)
        offer = self.enterContext(patch.object(self.host.store.history, "offer"))
        counter = lambda: self.db.execute("SELECT counter FROM seats WHERE id=?", (self.seat,)).fetchone()[0]
        before = counter()
        self.end_questions(now + 3700)
        self.assertEqual(titles(), ["Late", "Unseen"])
        self.assertEqual(self.questions(), ["Late"])
        self.assertEqual(counter(), before + 1)
        closed, = [e for call in offer.call_args_list for e in call.args[0] if e["type"] == "inbox.closed"]
        self.assertEqual((closed["seat_id"], closed["data"]["reason"]), (self.seat, "released"))
        # The first view gives the seat an hour. A view after its last activity does not count.
        self.call("inbox")
        shown = "(SELECT subject FROM mail WHERE title='Unseen')"
        self.db.execute(f"UPDATE obligations SET shown_at=? WHERE subject={shown}", (now + 3700,))
        self.db.execute("UPDATE seats SET last_seen=?", (now + 3800,))
        self.end_questions(now + 3900)
        self.assertEqual(titles(), ["Late", "Unseen"])
        self.db.execute("UPDATE seats SET last_seen=?", (now + 3600,))
        self.end_questions(now + 9000)
        self.assertEqual(titles(), ["Late", "Unseen"])
        self.db.execute("UPDATE seats SET last_seen=?", (now + 3800,))
        self.end_questions(now + 9000)
        self.assertEqual(titles(), ["Late"])

    def test_questions_are_found_outside_the_write_and_checked_again_inside(self):
        self.client.save([])
        self.own()
        self.scan()
        now = time.time()
        self.client.save([self.row(7, created=-9, body="One"), self.row(8, created=-9, body="Two")])
        self.scan()
        self.end_topic(now - 5)
        clock = retention.Questions(now + 3700)
        clock.find(self.db, 32)
        self.assertEqual(len(clock.found), 2)
        queries = []
        self.db.set_trace_callback(queries.append)
        self.addCleanup(self.db.set_trace_callback, None)
        self.host.store.write(lambda tx: clock(tx, now, 1))
        # Inside the write, each search names one event.
        self.assertTrue(all("o.event=" in q for q in queries if "visibility='import'" in q))
        self.assertEqual(len(self.questions()), 1)
        self.end_topic(None)  # Somebody reopened it before the next write.
        self.host.store.write(lambda tx: clock(tx, now, 32))
        self.assertEqual(len(self.questions()), 1)

    def test_released_assignment_passes_the_comment_on(self):
        # An earlier finished assignment on the issue must not close it.
        self.people[1] = replace(self.people[1], thread="one", thread_provider="t3")
        self.call("seat", "start", "director", actor=0)
        self.client.save([])
        self.own()
        self.finish()
        key = self.call("board", "assign", "issue:13", "--role", "owner", "--lane", "x", actor=0).split()[2]
        self.call("seat", "start", "owner", "--assignment", key)
        self.scan()
        self.client.save([self.row(9, created=0, body="Which API?")])
        self.scan()
        self.call("inbox")
        self.call("board", "release", key)
        self.end_thread()
        self.assertEqual(self.questions(), ["Which API?"])
        self.call("seat", "start", "owner", "--assignment", key, actor=2)
        holder = self.one("SELECT seat FROM obligations WHERE needs_response AND closed IS NULL")
        self.assertEqual(holder, self.one(f"SELECT claimant FROM assignments WHERE id='{key}'"))

    def test_comment_that_names_a_finished_reviewer_stays_open(self):
        self.people[1] = replace(self.people[1], thread="one", thread_provider="t3")
        self.call("seat", "start", "director", actor=0)
        self.client.save([])
        key = self.call("board", "assign", "issue:13", "--role", "reviewer", "--lane", "x", actor=0).split()[2]
        self.call("seat", "start", "reviewer", "--assignment", key)
        self.seat = self.one(f"SELECT claimant FROM assignments WHERE id='{key}'")
        alias = self.one(f"SELECT alias FROM seats WHERE id='{self.seat}'")
        self.scan()
        self.client.save([self.row(9, created=0, body="Which API? " + alias)])
        self.scan()
        self.call("inbox")
        self.finish()
        self.end_thread()
        self.assertEqual(self.questions(), ["Which API? " + alias])

    def test_comment_that_names_the_previous_reviewer_stays_open(self):
        self.people[1:] = [replace(p, thread=p.key, thread_provider="t3") for p in self.people[1:]]
        self.call("seat", "start", "director", actor=0)
        self.client.save([])
        key = self.call("board", "assign", "issue:13", "--role", "reviewer", "--lane", "x", actor=0).split()[2]
        self.call("seat", "start", "reviewer", "--assignment", key)
        alias = self.one("SELECT alias FROM seats WHERE role='reviewer'")
        self.scan()
        self.client.save([self.row(9, created=0, body="Which API? " + alias)])
        self.scan()
        self.call("inbox")
        self.call("board", "release", key)
        self.call("seat", "start", "reviewer", "--assignment", key, actor=2)
        self.seat = self.one(f"SELECT claimant FROM assignments WHERE id='{key}'")
        required = f"SELECT count(*) FROM obligations WHERE seat='{self.seat}' AND needs_response AND closed IS NULL"
        self.assertEqual(self.one(required), 1)
        self.call("inbox", actor=2)
        # The first reviewer's copy is closed. Cleanup must not forget that the comment named a seat.
        self.db.execute("UPDATE obligations SET closed='ack' WHERE seat!=?", (self.seat,))
        self.db.execute("UPDATE obligations SET closed_at=1 WHERE seat!=?", (self.seat,))
        self.host.store.write(lambda tx: tx.db.execute(
            retention.CLOCKS["closed"], dict(now=time.time(), cutoff=2, limit=100)))
        self.finish()
        self.end_thread()
        self.assertEqual(self.one(required), 1)

    def test_parent_on_the_lane_receives_the_line(self):
        self.comment_for_owner()
        self.call("seat", "start", "coordinator", "--lane", "x", actor=2)
        parent = self.one("SELECT id FROM seats WHERE role='coordinator'")
        self.db.execute("UPDATE seats SET parent=? WHERE id=?", (parent, self.seat))
        self.finish()
        self.end_thread()
        self.assertNotIn("seen, no reply", self.call("inbox", actor=0))
        self.assertIn("seen, no reply", self.call("inbox", actor=2))

    def test_read_comment_stays_open_without_a_supervisor(self):
        self.comment_for_owner()
        self.finish()
        self.db.execute("UPDATE seats SET retired=1 WHERE role='director'")
        self.end_thread()
        self.assertEqual(self.questions(), ["State of each item"])

    def test_uncertain_time_is_a_question(self):
        self.client.save([self.row(1, created=-5), self.row(2)])
        self.own()
        self.scan()
        self.assertEqual(self.questions(), ["Note 1"])

    def test_no_github_time_is_a_question(self):
        self.client.save([self.row(1)])
        self.own()
        self.client.skew = None
        self.scan()
        self.assertEqual(self.questions(), ["Note 1"])

    def test_wall_clocks_do_not_matter(self):
        # GitHub's clock is an hour off, and ours is corrected between the claim and the read.
        real = time.time
        for number, (skew, step) in enumerate(((-3600, 0), (3600, 0), (0, -120), (0, 120))):
            with self.subTest(skew=skew, step=step):
                self.client.skew = skew
                self.client.save([self.row(1, created=-60), self.row(2, created=0)])
                key = topics.source(self.host.layers, "issue:sample/project#13").key
                saved = dict(source=key, start=earlier.start(key))
                with patch("time.time", lambda: real() + step):
                    self.client.skew = skew - step
                    source = topics.source(self.host.layers, "issue:sample/project#13")
                    page = self.host.providers["github"].pull(source, saved | dict(page=1))
                before = earlier.limit(saved, key, page.clock)
                now = real() + skew
                self.assertTrue(now - 60 < before < now - 5)

    def test_question_after_a_clock_correction(self):
        real = time.time
        self.client.save([self.row(1)])
        with patch("time.time", lambda: real() + 120):
            self.own()
        self.client.save(self.client.rows() + [self.row(9, created=0, body="Which API?")])
        self.scan()
        self.assertEqual(self.questions(), ["Which API?"])

    def test_start_that_does_not_fit_is_dropped(self):
        key = "k"
        good = dict(source=key, start=earlier.start(key))
        clock = (time.time(), earlier.boot_clock())
        self.assertIsNotNone(earlier.limit(good, key, clock))
        for bad in (["x"], {}, dict(good, source="other"), dict(good, start=5),
                    *(dict(good, start=good["start"] | change) for change in (
                        dict(source="other"), dict(boot="earlier"), dict(at=None), dict(at=True), dict(at="1"),
                        dict(at=-1), dict(at=float("nan")), dict(at=clock[1] + 60)))):
            with self.subTest(bad):
                self.assertIsNone(earlier.limit(bad, key, clock))
        self.assertIsNone(earlier.limit(good, key, None))

    def test_rejected_cursor_and_reboot_leave_questions(self):
        for change in ("json_set(cursor,'$.page',0)", "json_set(cursor,'$.source','other')",
                       "json_set(cursor,'$.start.boot','earlier')"):
            with self.subTest(change):
                self.client.save([self.row(1)])
                if not self.one("SELECT count(*) FROM feeds"):
                    self.own()
                else:
                    self.db.executescript(
                        "DELETE FROM facts; DELETE FROM observations; UPDATE obligations SET closed='test';"
                        "UPDATE sources SET cursor=0,complete=0,due=0")
                    key = self.one("SELECT id FROM feeds")
                    self.db.execute("UPDATE feeds SET cursor=?", (json.dumps(
                        dict(source=key, page=1, start=earlier.start(key))),))
                self.db.execute(f"UPDATE feeds SET cursor={change}")
                self.scan()
                self.assertEqual(self.questions(), ["Note 1"])

    def create(self):
        """Run `pr create` and lose the response. Return the attempt."""
        adapter = self.host.providers["github"]
        proposed = dict(resource="101/create/b", head="a" * 40, target="main")
        with (
            patch.object(type(adapter), "candidate", return_value=proposed),
            patch("aos.host.sync.Sender.push", return_value=Outcome("uncertain", "GitHub response lost")),
            self.assertRaises(Failure) as error,
        ):
            self.call("pr", "create", "--branch", "b", "--title", "Work", "--draft")
        self.assertEqual(error.exception.code, "UNCERTAIN")
        return error.exception.details["attempt"]

    def test_created_pr_has_no_history(self):
        attempt = self.create()
        rows = [self.row(i, created=-600, body=f"Question {i:02}") for i in range(60)]
        self.client.save(rows)
        # The owner reads the whole PR before AOS confirms that it created it.
        self.own("pr:12")
        self.scan("pr:12")
        expected = [f"Question {i:02}" for i in range(60)]
        self.assertEqual(self.questions(), expected)
        found = Outcome("confirmed", "pr:sample/project#12")
        with patch.object(self.host.providers["github"], "inspect_action", lambda attempt: found):
            self.call("pr", "create", "--inspect", attempt)
        self.scan("pr:12")
        self.assertEqual(self.questions(), expected)

    def test_only_an_open_creation_in_the_same_repository_counts(self):
        self.create()
        store = self.host.store
        pr, issue = (topics.source(self.host.layers, f"{kind}:sample/project#12") for kind in ("pr", "issue"))
        self.assertTrue(earlier.creating(store, pr))
        self.assertFalse(earlier.creating(store, issue))
        self.assertFalse(earlier.creating(store, replace(pr, repo="other/project")))
        self.db.execute("UPDATE attempts SET status='resolved'")
        self.assertFalse(earlier.creating(store, pr))
        self.db.execute("UPDATE attempts SET status='uncertain',quarantine=1")
        self.assertTrue(earlier.creating(store, pr))

    def test_wait_that_times_out_leaves_the_line_for_the_next_view(self):
        self.client.save([self.row(1)])
        self.own()
        self.scan()
        with patch("aos.host.duties.Duties.launch"):
            for _ in range(2):
                self.assertNotIn("earlier comment", str(self.call("inbox", "--wait", "--timeout", "0.1s")))
        self.assertIn("1 earlier comment", self.call("inbox"))
        self.assertNotIn("earlier comment", self.call("inbox"))

    def test_damaged_cursor_never_stops_a_poll(self):
        self.client.save([self.row(1)])
        self.own()
        self.scan()
        key = self.one("SELECT id FROM feeds")
        good = json.loads(self.one("SELECT cursor FROM feeds"))
        self.assertEqual(good["earlier"], 1)
        damaged = ["{", "[1]", "5", "null", '"x"', "[" * 100000]
        for value in ("abc", -1, 1.5, True, None, [], {}, 10**400):
            damaged.append(json.dumps(good | dict(earlier=value)))
            damaged.append(json.dumps(good | dict(start=value)))
            damaged.append(json.dumps(good | dict(start=earlier.start(key) | dict(at=value))))
        scanning = good | dict(upper=time.time() - 5, head=None, full=True, collection="comments")
        for value in ("2026-99-99T00:00:00Z", "x", 5, None):
            damaged.append(json.dumps(scanning | dict(modified=value)))
        for text in damaged:
            with self.subTest(text[:300]):
                self.db.execute("UPDATE feeds SET cursor=?", (text,))
                self.scan()
                self.host.store.write(lambda tx: mail.tell_earlier(tx, "issue:sample/project#13", [self.seat]))
        self.assertEqual(self.questions(), [])

    def test_split_page_counts_each_comment_once(self):
        from aos.core import imports

        self.client.save([self.row(i) for i in range(8)])
        self.own()
        original = imports.accept
        seen = []

        def bounded(tx, source, item, *args):
            if seen and seen[-1][0] is tx and len(seen) % 3 == 0:
                seen.append((tx, 0))
                raise Failure("BUDGET")
            seen.append((tx, item.object))
            original(tx, source, item, *args)

        with patch.object(imports, "accept", bounded):
            self.scan()
        self.assertIn("· 8 earlier comments", self.call("inbox"))

    def test_view_cost_does_not_grow_with_the_comments(self):
        self.client.save([self.row(1)])
        self.own()
        self.scan()
        from aos.core import views

        statements = []
        self.db.set_trace_callback(statements.append)
        views.compact(self.db, self.seat)
        self.db.set_trace_callback(None)
        self.assertFalse([sql for sql in statements if "facts" in sql])

    def test_first_scan_over_several_polls(self):
        self.client.save([self.row(i, created=-DAY + i) for i in range(30)])
        self.own()
        self.assertEqual(self.poll().coverage, "scanning")
        self.client.save(self.client.rows() + [self.row(99, created=0, body="Which API?")])
        self.scan()
        self.scan()
        self.assertEqual(self.questions(), ["Which API?"])
        self.assertIn("30 earlier comments", self.call("inbox"))

    def test_moved_pages_keep_the_start(self):
        rows = [self.row(i) for i in range(30)]
        self.client.save(rows)
        self.own()
        self.poll()
        self.client.save(rows[1:])
        self.assertIn("moved", self.poll().error)
        self.scan()
        self.assertEqual(self.questions(), [])

    def test_edits(self):
        self.client.save([self.row(1, updated=0), self.row(2)])
        self.own()
        self.scan()
        self.assertEqual(self.questions(), [])
        self.client.save([self.row(1, updated=0), self.row(2, updated=0, body="Changed")])
        self.scan()
        self.assertEqual(self.questions(), ["Changed"])

    def test_comment_in_a_pause_is_new(self):
        self.client.save([self.row(1)])
        self.call("inbox", "follow", "issue:13", "--until", "closed")
        self.scan()
        self.call("inbox", "unfollow", "issue:13")
        self.db.execute("UPDATE feeds SET cursor=json_set(cursor,'$.through',?)", (time.time() - 600,))
        self.client.save(self.client.rows() + [self.row(2, created=-300)])
        self.own()
        self.scan()
        self.assertEqual(self.questions(), ["Note 2"])

    def test_mention_in_an_old_comment(self):
        self.call("seat", "start", "reviewer", actor=2)
        alias = self.one("SELECT alias FROM seats WHERE role='reviewer'")
        self.client.save([self.row(1, body=f"{alias} please look")])
        self.own()
        self.client.save(self.client.rows() + [self.row(2, created=0, body=f"{alias} now")])
        self.scan()
        self.assertEqual(
            [r[0] for r in self.db.execute(
                """SELECT p.title FROM obligations o JOIN mail p ON p.subject=o.subject
                   JOIN seats s ON s.id=o.seat WHERE s.role='reviewer'""")],
            [f"{alias} now"])

    def test_tag_of_the_old_tools_is_never_a_question(self):
        tag = "<!-- @aos action=status skill=pr-owner agent=a v=2 -->"
        self.client.save([self.row(1, body=tag + "\nOld status")])
        self.own()
        self.scan()
        self.client.save(self.client.rows() + [
            self.row(2, created=0, body=tag + "\nNew status"),
            self.row(3, created=0, body=f"Why do I see `{tag}`?"),
            self.row(4, created=0, body=f"    {tag}\n\nWhat is this?"),
            self.row(5, created=0, body="<!-- @aos action=status\nIs it broken? -->")])
        self.scan()
        self.assertEqual(self.questions(), [
            "<!-- @aos action=status", tag, f"Why do I see `{tag}`?"])
        self.assertEqual(self.one("SELECT summary FROM news WHERE kind='comment'"), "sample · New status")

    def test_reviews_keep_their_effect(self):
        self.client.save([self.row(1)])
        self.client.data["reviews"][0].update(state="CHANGES_REQUESTED", submitted_at=iso(time.time() - DAY))
        self.own("pr:12")
        self.scan("pr:12")
        self.assertEqual(self.questions(), [])
        inbox = self.call("inbox")
        self.assertIn("changes_requested", inbox)
        self.assertIn("1 earlier comment · gh pr view 12 --repo sample/project --comments", inbox)

    def test_stored_formats_of_earlier_versions(self):
        self.client.save([self.row(1)])
        self.own()
        source = topics.source(self.host.layers, "issue:sample/project#13")
        saved = json.loads(self.one("SELECT cursor FROM feeds"))
        # v0.10.7 gives the whole saved cursor to the adapter.
        self.assertFalse(self.host.providers["github"].pull(source, saved).error)
        # A feed of v0.10.7 has no start time. Its comments stay questions.
        self.db.execute("UPDATE feeds SET cursor=NULL")
        self.scan()
        self.assertEqual(self.questions(), ["Note 1"])
