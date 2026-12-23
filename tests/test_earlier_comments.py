"""Comments that existed before AOS watched a topic are history, not questions."""

import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from aos.adapters.github import iso, normalize
from aos.core import claims, imports, topics, waits
from aos.host import poll, projects
from aos.host.cli import Host
from aos.sdk import Instance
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
        for table in ("obligations", "news", "pending_mail"):
            self.assertEqual(self.one(f"SELECT count(*) FROM {table}"), 0)
        inbox = self.call("inbox")
        self.assertEqual(inbox.count("earlier comment"), 1)
        self.assertIn("STATE issue:sample/project#13 · claimed · 5 earlier comments · "
                      "gh issue view 13 --repo sample/project --comments", inbox)
        self.assertNotIn("aos ack", inbox)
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
        self.call("seat", "start", "owner", "--assignment", key)
        self.assertEqual(self.questions(), ["Which API?"])
        self.assertIn("1 earlier comment ·", self.call("inbox"))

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

    def test_clock_differences(self):
        for skew in (-3600, 3600):
            with self.subTest(skew):
                self.client.skew = skew
                watched = time.time()
                page = self.host.providers["github"].pull(topics.source(self.host.layers, "pr:sample/project#12"))
                source = topics.source(self.host.layers, "issue:sample/project#13")
                for created, expected in ((-60, True), (0, False)):
                    item = normalize(source, "r", "comments", self.row(1, created=created))
                    self.assertIs(imports.earlier(item, watched, page.offset), expected)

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
        self.assertIn("1 earlier comment ·", self.call("inbox"))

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
            self.row(3, created=0, body=f"Why do I see `{tag}`?")])
        self.scan()
        self.assertEqual(len(self.questions()), 1)
        self.assertIn("Why do I see", self.questions()[0])
        self.assertEqual(self.one("SELECT summary FROM news"), "sample · New status")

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
