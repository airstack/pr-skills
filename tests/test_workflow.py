"""Board and foreground workflow contract with disposable local ledgers."""

from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from aos.core import claims
from aos.core.store import Failure
from aos.host import projects, sync
from aos.host.cli import Host
from aos.sdk import Instance
from tests.base import retry_fixture_writes
from tests.test_host import fake_layers, repo, LAUNCHER


class Workflow(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, AIRSTACK_AOS_HOME=str(root / "home")))
        self.repo = root / "checkout"
        repo(self.repo)
        projects.register(self.repo, "dev", "test")
        layers = fake_layers(self.repo)
        layers["machine"].update(request=3, lease=10)
        self.host = Host(layers)
        self.addCleanup(self.close)
        retry_fixture_writes(self.host.store)
        self.db = self.host.store.db
        self.fake = self.host.providers["fake-github"]
        self.people = [Instance("dev", claims.identity(), str(i)) for i in range(6)]

    def close(self):
        self.host.close()
        if hasattr(self.host.writer, "worker"):
            self.host.writer.worker.wait(timeout=5)

    def call(self, *args, actor=0, **flags):
        return self.host.dispatch(args, instance=self.people[actor], **flags)[0]

    def one(self, sql):
        return self.db.execute(sql).fetchone()[0]

    def failure(self, *args, **kwargs):
        with self.assertRaises(Failure) as cm:
            self.call(*args, **kwargs)
        return cm.exception

    def start(self):
        self.call("board", "init")
        self.call("seat", "start", "director")
        self.call("seat", "start", "owner", actor=1)
        self.call("seat", "start", "owner", "--board", "second", actor=2)

    def test_pause_override_scope_and_preview(self):
        self.start()
        self.call("issue", "claim", "7", actor=1)
        ref = self.call("board", "pause", "FREEZE").split()[0]
        self.assertIn(ref, self.call("inbox", actor=1))
        self.assertNotIn(ref, self.call("inbox", actor=2))
        self.call("ack", ref, actor=1)
        self.assertIn("@owner", self.call("seat", "start", "owner", actor=1))
        for args in [
            ("pr", "ready", "12"),
            ("issue", "claim", "2"),
            ("pr", "merge", "12"),
            ("pr", "tests", "publish", "12", "--state", "success"),
        ]:
            err = self.failure(*args, actor=1, operator=True)
            self.assertEqual((err.code, err.exit_code), ("PAUSED", 6))
            self.assertIn("--override", err.details["message"])
            self.assertEqual(err.details["subject"], ref)
            self.assertEqual(err.details["holder"], "@director-1")
            self.assertIsNone(err.details["attempt"])
        self.call("pr", "ready", "12", actor=2)
        self.call("pr", "ready", "12", "--board", "second", actor=1)
        self.call("pr", "ready", "12", actor=3)
        before = self.db.total_changes
        preview, advice = self.host.dispatch(
            ["pr", "merge", "12"], instance=self.people[1], override=True, dry_run=True
        )
        self.assertTrue(preview["preview"])
        self.assertIn("Would override", str(advice))
        self.assertEqual(before, self.db.total_changes)
        self.call("pr", "ready", "12", actor=1, override=True, operator=True)
        self.assertEqual(
            self.one(
                "SELECT count(*) FROM overrides WHERE operator=1 AND command='pr ready'"
            ),
            1,
        )
        self.assertNotIn(
            "reason", [r[1] for r in self.db.execute("PRAGMA table_info(overrides)")]
        )
        self.call("board", "resume", ref)
        self.call("pr", "ready", "12", actor=1)

    def test_directive_revision_late_ack_hold_drain_and_follow(self):
        self.start()
        self.call("pr", "claim", "12", actor=1)
        ref = self.call("board", "hold", "pr:12", "RISK").split()[0]
        current = self.call(
            "board", "hold", "pr:12", "RISK2", "--revise", ref, "--due", "0"
        ).split()[0]
        self.assertTrue(current.endswith("@2"))
        self.assertEqual(self.failure("ack", ref, actor=1).code, "SUPERSEDED")
        for _ in range(2):
            self.call("ack", current, actor=1)
        self.assertEqual(
            self.one("SELECT count(*) FROM mail WHERE title LIKE 'Late ack%'"), 1
        )
        self.assertIn("RISK2", self.call("report", "pr:12"))
        _, warnings = self.host.dispatch(["pr", "ready", "12"], instance=self.people[1])
        self.assertIn("hold", str(warnings))
        self.call("board", "drain", "FINISH")
        _, warnings = self.host.dispatch(
            ["board", "assign", "pr:13", "--role", "owner"], instance=self.people[0]
        )
        self.assertIn("drain", str(warnings))
        self.call("board", "defer", "pr:12", "WAIT", "--until", "merged")
        self.assertEqual(self.one("SELECT condition FROM subscriptions"), "merged")
        self.call("board", "priority", "pr:12", "P1")
        self.call("board", "plan", "BUILD")
        self.call("board", "resume", current)
        self.assertNotIn("RISK2", self.call("report", "pr:12"))

    def test_control_obligations_follow_current_work_and_supervisor_scope(self):
        self.start()
        coordinator = self.call("seat", "start", "coordinator", "--lane", "x", actor=3).split()[0]
        follower = self.call("seat", "start", "owner", "--lane", "x", actor=4).split()[0]
        mentioned = self.call("seat", "start", "owner", "--lane", "x", actor=5).split()[0]
        self.call("inbox", "follow", "pr:12", "--until", "merged", actor=4)
        key = self.call("board", "assign", "pr:12", "--lane", "x", "--role", "owner").split()[2]
        owner = self.call("seat", "start", "owner", "--assignment", key, actor=1).split()[0]
        self.call("issue", "claim", "7", "--board", "second", actor=2)
        msg = self.call("inbox", "send", "pr:12", mentioned, "--local").split()[0]

        def urgent(*args, actor=0):
            ref = self.call("board", *args, actor=actor).split()[0]
            recipients = {r[0] for r in self.db.execute(
                """SELECT s.alias FROM current_obligations o JOIN seats s ON s.id=o.seat
                   JOIN messages m ON m.id=o.subject WHERE 'd'||m.number||'@'||m.rev=?
                   AND o.closed IS NULL AND o.urgent""", (ref,)
            )}
            return ref, recipients

        expected = {owner, coordinator, follower, mentioned}
        pause, recipients = urgent("pause", "lane:x")
        self.assertEqual(recipients, expected)
        self.assertEqual(urgent("resume", pause)[1], expected)
        self.call("ack", msg, actor=5)
        self.assertEqual(urgent("priority", "pr:12")[1], expected - {mentioned})
        hold, recipients = urgent("hold", "issue:7", actor=4)
        self.assertEqual(recipients, {"@director-1", coordinator})
        self.assertIn("CONTROL " + hold, self.call("inbox", actor=5))
        self.assertEqual(urgent("plan", "BUILD")[1], expected)

    def test_hold_and_defer_wake_topic_followers_without_widening_directives(self):
        from aos.core import waits

        self.start()
        for actor in (1, 2):
            self.call("inbox", "follow", "pr:12", "--until", "merged", actor=actor)
        member, outside = [r[0] for r in self.db.execute(
            "SELECT id FROM seats WHERE role='owner' ORDER BY number"
        )]
        for kind in ("hold", "defer"):
            self.call("board", kind, "pr:12", "WAIT", "--private", "secret")
            self.assertEqual(waits.pending(self.db, member), 2)
            self.assertEqual(waits.pending(self.db, outside), 1)
            self.assertIn("secret", self.call("inbox", actor=1))
            page = self.call("inbox", actor=2)
            self.assertIn(f"NEWS pr:12 · {kind} WAIT", page)
            self.assertNotIn("secret", page)
            self.assertFalse(waits.pending(self.db, outside))

    def test_resume_pinned_defer_and_priority_preserves_independent_follows(self):
        self.start()
        self.call("inbox", "follow", "issue:80", "--until", "closed")
        deferred = self.call("board", "defer", "issue:80", "after-79", "--until", "merged").split()[0]
        priority = self.call("board", "priority", "issue:80", "second-greet-after-79").split()[0]
        self.assertEqual(self.failure("board", "resume", deferred.split("@")[0]).code, "USAGE")
        self.assertEqual(self.one("SELECT count(*) FROM subscriptions"), 2)
        self.call("board", "resume", priority)
        self.assertEqual(self.one("SELECT count(*) FROM subscriptions"), 2)
        self.call("board", "resume", deferred)
        self.assertEqual(self.one("SELECT count(*) FROM active_directives"), 0)
        self.assertEqual(self.one("SELECT count(*) FROM subscriptions"), 1)
        self.assertEqual(self.one("SELECT condition FROM subscriptions"), "closed")
        self.assertEqual(self.failure("board", "resume", deferred).code, "SUPERSEDED")
        self.call("board", "priority", "issue:80", "ready")

    def test_green_lifts_deferral_after_owner_republishes(self):
        self.start()
        self.call("pr", "claim", "12", actor=1)
        self.call("pr", "ready", "12", actor=1)
        self.call("pr", "approve", "12")
        publish = ("pr", "tests", "publish", "12", "--head", "a" * 40, "--state")
        self.call(*publish, "failure")
        ref = self.call("board", "defer", "pr:12", "CHECK_FAILED", "--until", "green").split()[0]
        self.call("inbox", "unfollow", "pr:12")
        self.call(*publish, "success", "--context", "other", actor=1)
        report = self.call("report", "pr:12")
        self.assertIn("deferred until green", report)
        self.assertIn("aos pr tests publish", report)
        self.assertIn("Failed check aos/manual", report)
        self.assertIn(ref, self.call("inbox", actor=1))
        self.call(*publish, "success", actor=1)
        self.assertNotIn("CHECK_FAILED", self.call("report", "pr:12"))
        self.assertNotIn(ref, self.call("inbox", actor=1))
        self.assertEqual(self.one("SELECT count(*) FROM active_directives"), 0)
        result, warnings = self.host.dispatch(["pr", "merge", "12"], instance=self.people[1])
        self.assertEqual(result["status"], "confirmed")
        self.assertNotIn("Failed check", str(warnings))
        self.host.writer.close()
        self.host.writer.worker.wait(timeout=5)
        event, = self.call("events", "read", "--type", "board.resumed")["events"]
        self.assertEqual(event["data"]["condition"], "green")
        self.assertEqual(event["data"]["head"], "a" * 40)
        self.assertEqual(event["cause"], self.one("SELECT event FROM directives WHERE rev=1"))

    def test_revised_defer_ends_its_old_follow_and_deduplicates_news(self):
        from aos.core import mail

        self.start()
        ref = self.call("board", "defer", "pr:12", "WAIT").split()[0]
        updated = self.call("board", "defer", "pr:12", "LATER", "--revise", ref, actor=1).split()[0]
        self.assertEqual(self.one("SELECT count(*) FROM subscriptions"), 1)
        self.call("inbox", "follow", "pr:12", "--until", "merged", actor=1)
        self.host.store.write(lambda tx: mail.observe(tx, "pr:12", "head", "open"))
        before = self.one("SELECT counter FROM seats WHERE number=2")
        self.host.store.write(lambda tx: mail.observe(tx, "pr:12", "head", "green"))
        self.assertEqual(self.one("SELECT counter FROM seats WHERE number=2"), before + 1)
        self.assertEqual(self.one("SELECT count(*) FROM subscriptions"), 1)
        self.assertEqual(self.failure("board", "resume", updated, actor=1).code, "SUPERSEDED")
        self.assertEqual(self.one("SELECT condition FROM subscriptions"), "merged")

    def test_binding_decision_and_public_context(self):
        self.start()
        self.host.layers["project"]["boards"]["main"]["public"] = "pr:9"
        for index in range(2):
            question = self.call(
                "inbox", "ask", "board:main", "Question", actor=1
            ).split()[0]
            if not index:
                self.call("inbox", "reply", question, "Advice")
                self.assertEqual(self.one("SELECT count(*) FROM directives"), 0)
        self.call(
            "board", "decide", "GO", "--private", "confidential", "--answers", question
        )
        self.assertEqual(
            self.one("SELECT count(*) FROM obligations WHERE closed='decided'"), 1
        )
        self.assertIn("confidential", self.call("report", "board:main"))
        with closing(sqlite3.connect(self.fake.path)) as ledger:
            intent, payload = ledger.execute(
                "SELECT intent,payload FROM posts"
            ).fetchone()
            self.assertEqual(
                payload.decode(), "DECIDE board:main GO · `@director-1@dev`"
            )
            self.call("board", "hold", "pr:12", "WAIT", "--private", "confidential")
            hold = ledger.execute(
                "SELECT payload FROM posts ORDER BY rowid DESC"
            ).fetchone()[0]
            self.assertEqual(hold.decode(), "HOLD pr:12 WAIT · `@director-1@dev`")
            self.assertNotIn("confidential", intent)

    def test_foreground_outage_cannot_turn_into_backlog(self):
        self.fake.control.write_text("down")
        for args in [
            ("pr", "merge", "12"),
            ("pr", "create", "--branch", "dev", "--title", "work"),
            ("issue", "triage", "12", "--label", "task"),
            ("pr", "approve", "12"),
            ("pr", "tests", "publish", "12", "--state", "success"),
        ]:
            self.assertEqual(self.failure(*args).code, "UNAVAILABLE")
        self.assertFalse(self.one("SELECT count(*) FROM outbox"))
        self.assertFalse(self.one("SELECT count(*) FROM merge_locks"))
        self.fake.control.unlink()
        sync.drain(self.host.store, self.host.providers, self.host.policy)
        self.assertFalse(self.fake.path.exists())

    def test_handoff(self):
        self.assertEqual(self.failure("report", "pr:1", "--handoff").code, "USAGE")
        self.start()
        self.call("pr", "claim", "1", actor=1)
        self.call("board", "pause", "lane:main/x", "LANE", "--private", "private-note")
        self.call("board", "pause", "FREEZE")
        self.db.execute("UPDATE seats SET last_seen=1")
        self.db.execute("""INSERT INTO threads(seat,provider,thread,hint,wake_error)
                        SELECT id,'t3','hidden-thread-'||number,'hidden-hint','hidden-wake' FROM seats""")
        self.db.execute("INSERT INTO sources(id,complete,due) VALUES('fixture',1,1)")
        self.db.execute("""INSERT INTO feeds(id,spec,topic,observed,coverage)
                        VALUES('fixture','{}','board:main',1,'partial')""")
        self.host.layers["project"]["account"] = "hidden-account"
        database = Path(self.one("SELECT file FROM pragma_database_list WHERE name='main'"))
        def state():
            return (self.db.total_changes, self.one("SELECT seq FROM project"),
                    self.one("SELECT count(*) FROM seats"), database.read_bytes())
        before = state()
        args = ("report", "board:main", "--handoff")
        text = self.call(*args)
        data = self.call(*args, structured=True, actor=5)
        self.assertEqual(before, state())
        for output in (text, str(data)):
            for (instance,) in self.db.execute("SELECT instance FROM executions"):
                self.assertNotIn(instance, output)
            for hidden in ("hidden-account", "hidden-thread", "hidden-hint", "hidden-wake", "private-note", "@owner-3"):
                self.assertNotIn(hidden, output)
            for visible in ("FREEZE", "LANE", "coverage partial", "STALE", "inspect: aos report board:main"):
                self.assertIn(visible, output)
        self.assertIn("@owner-2", data["stale"])
        self.assertIn("board:main", data["stale"])
        self.assertEqual(len(data["notes"]), 6)
        self.host.layers["project"]["read_budget"] = 2048
        self.db.executemany("INSERT INTO sources(id,due) VALUES(?,1)", [(str(i),) for i in range(100)])
        self.db.execute("""INSERT INTO feeds(id,spec,topic) SELECT id,'{}','board:main'
                           FROM sources WHERE id GLOB '[0-9]*' AND id NOT IN (SELECT id FROM feeds)""")
        small = self.call(*args)
        self.assertEqual(self.call(*args, structured=True)["stale"].count("board:main"), 1)
        self.assertLessEqual(len(small.encode()), 2048)
        self.assertIn("more · inspect:", small)
        for heading in data["notes"]:
            self.assertIn("### " + heading, small)

    def test_handoff_command_for_a_remote_seat(self):
        import shlex
        from aos.host.cli import installed_commands, parse
        from aos.memory.files import SLUG
        from aos.plugins.handoff import render_draft

        for board in ("main", "Release_1.x", "A" * 64):
            draft = dict(board=board, now=0, facts={"Source health": []})
            services = Mock(structured=True, layers=dict(directory="/hub"))
            with patch("aos.remote", object()):
                command = render_draft(services, draft, 1, 4096, [])["save_to"]
            words = shlex.split(command)
            path, args = parse(installed_commands(), words[1:])
            self.assertEqual(path, "memory write")
            self.assertTrue(SLUG.fullmatch(args.name), args.name)
            self.assertIn(board, args.description)

    def test_board_report_scope(self):
        self.start()
        self.call("seat", "start", "coordinator", "--lane", "x", actor=3)
        self.call("seat", "start", "reviewer", actor=4)
        self.call("seat", "start", "owner", actor=5)
        self.call("inbox", "follow", "pr:33", "--until", "merged", actor=4)
        self.db.execute("UPDATE seats SET parent=(SELECT id FROM seats WHERE number=6) WHERE number=5")
        self.fake.control.write_text("lost")
        operations = {}
        for actor, board in [(1, "main"), (2, "second")]:
            number = str(actor)
            self.call("pr", "claim", number, "--board", board, actor=actor)
            self.call("board", "hold", "pr:" + number, "HOLD" + number, "--board", board)
            error = self.failure("pr", "merge", number, "--board", board, actor=actor)
            self.assertEqual(error.code, "UNCERTAIN")
            operations[board] = error.details["attempt"]
        draft = self.call("report", "board:main", "--handoff")
        self.assertNotIn("@owner-3", draft)
        self.assertIn(operations["main"], draft)
        self.assertNotIn(operations["second"], draft)
        self.assertNotIn("HOLD2", draft)
        main = self.call("report", "board:main")
        second = self.call("report", "board:second")
        for alias in ("@director-1", "@owner-2", "@coordinator-4", "@reviewer-5", "@owner-6"):
            self.assertIn(alias + " · ", main)
        self.assertNotIn("@owner-3", main)
        self.assertIn("@owner-3", second)
        for alias in ("@owner-2", "@coordinator-4", "@reviewer-5", "@owner-6"):
            self.assertNotIn(alias, second)
        for board, own, other, code in (("main", main, second, "HOLD1"),
                                         ("second", second, main, "HOLD2")):
            for value in (operations[board], code):
                self.assertIn(value, own)
                self.assertNotIn(value, other)
            self.assertIn(operations[board], self.call("report", "@owner-2"))
        self.assertIn("@owner-3", self.call("seat", "list"))

    def test_merge_lock_distinct_override_other_board_and_inspect(self):
        self.fake.control.write_text("lost")
        err = self.failure("pr", "merge", "12")
        self.assertEqual(err.code, "UNCERTAIN")
        op = err.details["attempt"]
        blocked = self.failure("pr", "merge", "13", actor=3)
        self.assertEqual((blocked.exit_code, blocked.details["attempt"]), (5, op))
        self.assertFalse(
            self.failure("pr", "merge", "12", actor=2, override=True).details[
                "override_allowed"
            ]
        )
        self.fake.control.unlink()
        self.call("pr", "merge", "13", actor=1, override=True)
        self.assertEqual(self.one("SELECT operation FROM merge_locks"), op)
        self.call("pr", "merge", "14", "--board", "second", actor=2)
        self.assertNotIn(op, self.call("report", "board:second"))
        self.assertIn(op, self.call("report", "board:main"))
        self.assertIn(op, self.call("report", "pr:12"))
        self.assertEqual(
            self.call("pr", "merge", "--inspect", op)["status"], "confirmed"
        )
        self.assertFalse(self.one("SELECT count(*) FROM merge_locks"))
        self.assertFalse(self.one("SELECT count(*) FROM outbox"))
        with closing(sqlite3.connect(self.fake.path)) as ledger:
            self.assertEqual(
                ledger.execute("SELECT count(*) FROM posts").fetchone()[0], 3
            )

    def test_merge_settles_only_acting_seats_pr_notices(self):
        self.call("pr", "claim", "12")
        owner = self.one("SELECT claimant FROM assignments")
        self.call("inbox", "follow", "pr:12", "--until", "merged", actor=2)
        self.call(
            "pr", "review", "12", "--approve-comment", "--body", "Approved", actor=1
        )
        self.call("inbox", "ask", "pr:12", "pr:12 · Deploy?", "--local", actor=1)
        self.call("pr", "claim", "123")
        self.call("pr", "approve", "123", actor=1)
        notice = self.db.execute(
            """SELECT o.* FROM obligations o JOIN mail USING(subject,rev)
            WHERE seat=? AND title=?""",
            (owner, "pr:12 · approved-comment · " + "a" * 40 + " · by "
             + self.one("SELECT s.alias FROM workflow w JOIN seats s ON s.id=w.actor WHERE w.category='review' AND w.topic='pr:12'")),
        ).fetchone()
        self.assertIsNone(notice["closed"])
        self.assertIsNone(notice["shown_at"])
        merge = self.call("pr", "merge", "12", "--head", "a" * 40)
        closed = self.db.execute(
            "SELECT event,closed,acknowledged FROM obligations WHERE closed IS NOT NULL"
        ).fetchall()
        self.assertEqual([tuple(r) for r in closed], [(notice["event"], "acted", None)])
        inbox = self.call("inbox")
        self.assertIn("Deploy?", inbox)
        self.assertIn("reply required", inbox)
        self.assertIn("pr:123 · approved", inbox)
        self.assertIn("pr:12 · approved-comment", self.call("inbox", actor=2))
        self.host.writer.close()
        self.host.writer.worker.wait(timeout=5)
        (event,) = self.call("events", "read", "--type", "inbox.closed")["events"]
        self.assertEqual(event["data"]["reason"], "acted")
        self.assertEqual(event["data"]["operation"], merge["attempt"])
        self.assertEqual(event["cause"], notice["event"])
        self.assertEqual(event["seat_id"], owner)
        self.assertEqual(event["topic"], "pr:12")

    def test_merge_waits_for_confirmation_and_uses_original_actor(self):
        self.call("pr", "claim", "12")
        self.call("inbox", "follow", "pr:12", "--until", "approved", actor=2)
        self.call("pr", "approve", "12", actor=1)
        for mode, code in (("sha-refused", "REJECTED"), ("lost", "UNCERTAIN")):
            self.fake.control.write_text(mode)
            error = self.failure("pr", "merge", "12")
            self.assertEqual(error.code, code)
            self.assertEqual(self.one("SELECT status FROM assignments"), "claimed")
            self.assertIn("pr:12 · approved", self.call("inbox"))
            self.assertIn("pr:12 · approved", self.call("inbox", actor=2))
        self.fake.control.unlink()
        self.db.execute("UPDATE topics SET head=? WHERE id='pr:12'", ("b" * 40,))
        self.call("pr", "merge", "--inspect", error.details["attempt"], actor=2)
        self.assertEqual(self.one("SELECT status FROM assignments"), "done")
        self.assertNotIn("pr:12 · approved", self.call("inbox"))
        self.assertIn("pr:12 · approved", self.call("inbox", actor=2))

    def test_candidate_movement_expiry_rejection_and_target_risk(self):
        original = dict(resource="pr:12", head="a" * 40, target="main")
        for field in ("resource", "head", "target"):
            with patch.object(
                type(self.fake),
                "candidate",
                side_effect=[original, dict(original, **{field: "changed"})],
            ):
                self.assertEqual(self.failure("pr", "merge", "12").code, "CONFLICT")
            self.assertFalse(self.one("SELECT count(*) FROM merge_locks"))
        with patch.object(self.fake, "actions", ()):
            self.assertEqual(self.failure("pr", "merge", "12").code, "UNSUPPORTED")
        with patch.object(
            type(self.fake), "candidate", side_effect=[original, Failure("UNAVAILABLE")]
        ):
            self.assertEqual(self.failure("pr", "merge", "12").code, "UNAVAILABLE")
        self.assertFalse(self.one("SELECT count(*) FROM merge_locks"))
        self.fake.control.write_text("sha-refused")
        self.assertEqual(self.failure("pr", "merge", "12").code, "REJECTED")
        self.assertFalse(self.one("SELECT count(*) FROM merge_locks"))
        self.fake.control.write_text("retarget")
        self.call("pr", "merge", "12", "--head", "a" * 40)
        text = self.call("report", "pr:12")
        for term in (
            "expected target main",
            "observed target other",
            "retargeting",
            "b" * 40,
        ):
            self.assertIn(term, text)

    def test_absence_requires_new_request(self):
        self.fake.control.write_text("absent")
        op = self.failure("pr", "merge", "12").details["attempt"]
        self.assertEqual(
            self.failure("pr", "merge", "--inspect", op).code, "UNAVAILABLE"
        )
        self.assertFalse(self.one("SELECT count(*) FROM merge_locks"))
        self.fake.control.unlink()
        self.assertFalse(self.fake.path.exists())
        self.assertNotEqual(self.call("pr", "merge", "12")["attempt"], op)

    def test_issue_list_board(self):
        boards = self.host.layers["project"]["boards"]
        boards["main"].update(repo="acme/app", repo_id=1)
        boards["api"] = dict(repo="acme/api", repo_id=7)
        text = self.call("issue", "list", "--board", "api")
        self.assertIn("acme/api · board:api", text)
        self.assertNotIn("acme/app", text)

    def poll_draft(self, observed=1, version="draft"):
        from aos.core import imports
        from aos.sdk import Observation, Source

        source = Source(self.fake.id, "acme/app", 1, "pr:12", "owner")
        state = dict(head="a" * 40, draft=True, state="open", merged=False, title="Work")
        item = Observation(source.topic, "state", version, "2026-12-21T20:44:34Z", "state", state)
        self.host.store.write(lambda tx: imports.accept(tx, source, item, None, observed))

    def test_confirmed_pr_facts_before_next_poll(self):
        self.call("pr", "create", "--branch", "b", "--title", "work", "--draft")
        self.poll_draft()
        self.assertIn("draft=True", self.call("report", "pr:12"))
        self.call("pr", "ready", "12")
        self.assertIn("draft=False", self.call("report", "pr:12"))
        self.assertEqual(self.one("SELECT seen FROM facts WHERE kind='state'"), 1)
        self.poll_draft(version="in-flight")
        self.assertIn("draft=False", self.call("report", "pr:12"))
        self.call("pr", "merge", "12")
        self.poll_draft(version="late")
        report = self.call("report", "pr:12")
        for field in ("title=Work", "draft=False", "state=closed", "merged=True"):
            self.assertIn(field, report)

    def test_first_draft_poll_finishes_after_ready(self):
        self.call("pr", "ready", "12")
        self.poll_draft()
        report = self.call("report", "pr:12")
        self.assertIn("draft=False", report)
        self.assertIn("title=Work", report)

    def test_inspected_pr_facts_and_redraft(self):
        import time

        self.poll_draft()
        self.fake.control.write_text("lost")
        op = self.failure("pr", "ready", "12").details["attempt"]
        self.assertIn("draft=True", self.call("report", "pr:12"))
        self.call("pr", "ready", "--inspect", op)
        self.assertIn("draft=False", self.call("report", "pr:12"))
        self.poll_draft(time.time())
        self.assertIn("draft=True", self.call("report", "pr:12"))
        self.call("pr", "ready", "12")
        op = self.failure("pr", "merge", "12").details["attempt"]
        self.assertIn("merged=False", self.call("report", "pr:12"))
        self.call("pr", "merge", "--inspect", op)
        self.assertIn("merged=True", self.call("report", "pr:12"))

    def test_fake_ready(self):
        def counts():
            with closing(sqlite3.connect(self.fake.path)) as db:
                sends = db.execute("SELECT count(*) FROM posts WHERE json_extract(intent,'$.kind')='pr ready'").fetchone()[0]
            return sends, self.one("SELECT count(*) FROM workflow WHERE category='ready'")

        self.call("pr", "create", "--branch", "b", "--title", "work", "--draft")
        self.fake.control.write_text("lost")
        op = self.failure("pr", "ready", "12").details["attempt"]
        self.assertEqual(self.call("pr", "ready", "--inspect", op)["status"], "confirmed")
        self.assertEqual(counts(), (1, 1))
        self.assertIn("already ready", self.call("pr", "ready", "12")["proof"])
        self.assertEqual(counts(), (1, 2))
        self.fake.control.write_text("absent")
        op = self.failure("pr", "ready", "13").details["attempt"]
        self.assertEqual(self.failure("pr", "ready", "--inspect", op).details["status"], "absent")
        self.fake.control.unlink()
        self.assertEqual(counts(), (1, 2))
        self.assertEqual(self.call("pr", "ready", "13")["status"], "confirmed")
        self.assertEqual(counts(), (2, 3))

    def test_end_to_end(self):
        self.call("issue", "list")
        self.call("issue", "view", "1")
        self.call("issue", "triage", "1", "--label", "work")
        self.call("issue", "claim", "1")
        self.call("pr", "create", "--title", "work", "--branch", "work")
        self.call("pr", "claim", "12")
        self.call("pr", "link-issues", "12", "1")
        self.assertIn("pr:12", self.call("report", "issue:1"))
        self.call("pr", "ready", "12")
        diff = self.call("pr", "diff", "12")
        self.assertIn("@@ fake diff", diff)
        self.assertIn("Coverage · files 1 of 1 · 0 patches omitted", diff)
        self.assertIn("git fetch origin refs/pull/12/head main", diff)
        self.assertTrue(diff.endswith("git diff " + "b" * 40 + "..." + "a" * 40))
        self.assertIn("Missing review", self.call("pr", "tests", "12"))
        for verb in ("review", "request-changes", "approve"):
            self.call("pr", verb, "12", "--body", "verdict", actor=1)
        self.assertIn("approved", self.call("inbox"))
        self.call("pr", "tests", "publish", "12", "--state", "success")
        text = self.call("pr", "export", "12")
        self.assertIn("# Private PR report", text)
        self.assertIn("success", text)
        self.call("pr", "merge", "12")
        self.assertEqual(self.one("SELECT count(*) FROM outbox"), 0)
        self.assertEqual(self.one("SELECT count(*) FROM merge_locks"), 0)

    def test_cli_json_help_and_no_aliases(self):
        def run(*args):
            return subprocess.run(
                [LAUNCHER, *args], cwd=self.repo, text=True, capture_output=True
            )

        self.assertIn("Report: aos report pr:<N>", run("pr", "--help").stdout)
        self.assertEqual(
            json.loads(
                run(
                    "--json",
                    "--dry-run",
                    "pr",
                    "tests",
                    "publish",
                    "12",
                    "--state",
                    "success",
                ).stdout
            )["command"],
            "pr tests publish",
        )
        for noun in ("wait", "watch", "message", "read", "sync"):
            result = run(noun)
            self.assertEqual(result.returncode, 2)
            self.assertIn("error:", result.stderr)
            self.assertIn("--help", result.stderr)
        self.assertEqual(
            json.loads(run("--json", "report", "board:main").stdout)["code"], "OK"
        )
        self.assertEqual(
            json.loads(run("--json", "pr", "unknown").stderr)["code"], "USAGE"
        )

    def test_pre_start_fence_and_expiry_release_only_the_reservation(self):
        self.call("seat", "start", "owner")
        expected = dict(resource="pr:12", head="a" * 40, target="main")
        for cause in ("expiry", "fence"):

            def refresh(action, *, deadline=None):
                if self.one("SELECT count(*) FROM merge_locks"):
                    if cause == "expiry":
                        self.db.execute("UPDATE merge_locks SET deadline=0")
                    else:
                        self.call("seat", "takeover", "@owner-1", actor=1)
                return expected

            with patch.object(type(self.fake), "candidate", side_effect=refresh):
                self.assertEqual(self.failure("pr", "merge", "12").code, "FENCED")
            self.assertFalse(self.one("SELECT count(*) FROM merge_locks"))
            self.assertFalse(self.one("SELECT count(*) FROM attempts"))

    def test_post_start_fence_never_releases_before_inspection(self):
        self.call("seat", "start", "owner")
        original = sync.Sender.push

        def takeover(sender, attempt, payload):
            outcome = original(sender, attempt, payload)
            self.call("seat", "takeover", "@owner-1", actor=1)
            return outcome

        with patch.object(sync.Sender, "push", takeover):
            err = self.failure("pr", "merge", "12")
        self.assertEqual(err.code, "UNCERTAIN")
        op = err.details["attempt"]
        self.assertTrue(self.one("SELECT dispatched FROM merge_locks"))
        self.assertEqual(
            self.failure("pr", "merge", "12", actor=1, override=True).code,
            "MERGE_LOCKED",
        )
        self.assertEqual(
            self.call("pr", "merge", "--inspect", op, actor=1)["status"], "confirmed"
        )
        self.assertFalse(self.one("SELECT count(*) FROM merge_locks"))
        self.assertEqual(self.one("SELECT count(*) FROM attempts"), 1)

    def test_github_uses_atomic_sha_and_reports_retarget(self):
        from aos.adapters.github import Github, Rejected
        from aos.sdk import Attempt
        from unittest.mock import Mock

        payload = dict(
            repo="sample/project",
            topic="pr:sample/project#12",
            kind="pr merge",
            head="a" * 40,
            params=dict(method="merge"),
        )
        attempt = Attempt(
            "op", 1, 1, "started", "sender", json.dumps(payload), 123, "boot"
        )
        client = Mock(
            side_effect=[dict(merged=True, sha="b" * 40), dict(base=dict(ref="other"))]
        )
        adapter = Github(None, client=client)
        outcome = adapter.execute(attempt, 3)
        self.assertEqual(outcome.status, "confirmed")
        self.assertIn("other", outcome.proof)
        self.assertEqual(client.call_args_list[0].args[2]["sha"], payload["head"])
        client.side_effect = Rejected("SHA mismatch")
        self.assertEqual(adapter.execute(attempt, 3).status, "rejected")

    def test_lost_write_inspect_and_resolve(self):
        from aos.sdk import Outcome

        for kind, args, target in (
            ("pr create", ["--branch", "dev", "--title", "Work"], "PR"),
            ("pr tests publish", ["12", "--state", "success"], "commit"),
            ("issue triage", ["12", "--label", "task"], "issue"),
        ):
            with self.subTest(kind=kind):
                lost = Outcome("uncertain", "GitHub response lost")
                with patch.object(sync.Sender, "push", return_value=lost):
                    error = self.failure(*kind.split(), *args)
                self.assertEqual(error.code, "UNCERTAIN")
                op = error.details["attempt"]
                self.assertEqual(error.details["next"], f"aos {kind} --inspect {op}")
                unknown = Outcome("uncertain", "No matching GitHub evidence")
                with patch.object(self.fake, "inspect_action", return_value=unknown):
                    checked = self.failure(*error.details["next"].split()[1:])
                self.assertEqual(checked.code, "UNCERTAIN")
                self.assertIn(f"Check the {target} on GitHub", checked.details["message"])
                self.assertIn(f"aos inbox resolve {op}", checked.details["message"])
                self.assertEqual(self.call("inbox", "resolve", op, actor=1),
                                 f"{op} · resolved locally · no resend")
                self.assertEqual(self.call(*kind.split(), "--inspect", op)["status"], "resolved")

    def test_lost_post_inspection_duty_and_pending_conflicts(self):
        from aos.host import actions

        self.fake.control.write_text("lost")
        op = self.failure("pr", "approve", "12").details["attempt"]
        self.assertEqual(
            self.failure("pr", "approve", "12", override=True).code, "UNCERTAIN"
        )
        self.fake.control.unlink()
        actions.recover(self.host.store, self.fake, op, self.host.policy)
        self.assertEqual(self.one("SELECT status FROM attempts"), "confirmed")
        self.assertFalse(self.one("SELECT count(*) FROM outbox"))

    def test_an_open_review_attempt_blocks_only_its_own_seat(self):
        self.fake.control.write_text("lost")
        op = self.failure("pr", "review", "12", "--approve-comment", "--body", "One", actor=1).details["attempt"]
        ready = self.failure("pr", "ready", "13", actor=1).details["attempt"]
        self.fake.control.unlink()
        again = self.failure("pr", "review", "12", "--approve-comment", "--body", "One", actor=1)
        self.assertEqual((again.code, again.details["attempt"]), ("UNCERTAIN", op))
        other = self.call("pr", "review", "12", "--approve-comment", "--body", "Two", actor=2)
        self.assertEqual(other["status"], "confirmed")
        # Two seats must not repeat any other action.
        error = self.failure("pr", "ready", "13", actor=2)
        self.assertEqual((error.code, error.details["attempt"]), ("UNCERTAIN", ready))

    def test_multiple_controls_and_atomic_override(self):
        self.start()
        self.fake.control.write_text("lost")
        op = self.failure("pr", "merge", "21", actor=4).details["attempt"]
        self.call("board", "pause", "WAIT")
        err = self.failure("pr", "merge", "22", actor=1)
        self.assertEqual(
            {b["kind"] for b in err.details["blockers"]}, {"pause", "merge"}
        )
        self.fake.control.unlink()
        self.call("pr", "merge", "22", actor=1, override=True)
        self.assertEqual(self.one("SELECT count(*) FROM overrides"), 2)
        self.assertEqual(self.one("SELECT operation FROM merge_locks"), op)
        self.call("pr", "merge", "--inspect", op)

    def test_prior_head_evidence_is_historical(self):
        self.call("pr", "claim", "12")
        self.call("pr", "claim", "12")
        self.assertEqual(self.one("SELECT count(*) FROM assignments"), 1)
        self.call("pr", "approve", "12", actor=1)
        self.call("pr", "tests", "publish", "12", "--state", "success")
        self.db.execute("UPDATE topics SET head=? WHERE id='pr:12'", ("b" * 40,))
        text = self.call("report", "pr:12")
        for label in ("historical", "Missing review", "Missing test"):
            self.assertIn(label, text)

    def test_preflight_rechecks_head_and_uses_plugin_evidence(self):
        self.call("pr", "claim", "12")
        self.call("pr", "approve", "12", actor=1)
        self.call("pr", "tests", "publish", "12", "--state", "success")
        intent = json.loads(self.one("SELECT intent FROM attempts LIMIT 1"))
        self.assertEqual((intent["type"], intent["evidence"]), ("action", "review"))
        current = dict(resource="pr:12", head="c" * 40, target="main")
        with patch.object(type(self.fake), "candidate", return_value=current):
            result, warnings = self.host.dispatch(
                ["pr", "merge", "12"], instance=self.people[0]
            )
        self.assertEqual(result["status"], "confirmed")
        self.assertIn(
            "head changed since evidence (approval/tests are for " + "a" * 40 + ")",
            warnings,
        )
        self.assertIn("Missing review evidence", warnings)
        self.assertIn("Missing test evidence", warnings)

    def test_new_head_is_not_blocked_by_old_review_or_status(self):
        for verb in (
            ["approve", "12"],
            ["tests", "publish", "12", "--state", "success"],
        ):
            self.fake.control.write_text("lost")
            self.assertEqual(self.failure("pr", *verb).code, "UNCERTAIN")
            self.fake.control.unlink()
            current = dict(resource="pr:12", head="c" * 40, target="main")
            with patch.object(type(self.fake), "candidate", return_value=current):
                self.assertEqual(self.call("pr", *verb)["status"], "confirmed")

    def test_pause_precedes_network_and_preview_lists_controls(self):
        self.start()
        self.fake.control.write_text("lost")
        op = self.failure("pr", "merge", "21", actor=4).details["attempt"]
        self.assertIn(
            "--inspect " + op,
            self.failure("pr", "merge", "21", actor=4).details["next"],
        )
        self.call("board", "pause", "WAIT")
        with patch.object(
            type(self.fake), "candidate", side_effect=AssertionError("network")
        ):
            self.assertEqual(self.failure("pr", "ready", "21", actor=1).code, "PAUSED")
            preview = self.call("pr", "merge", "21", actor=1, dry_run=True)
            self.assertEqual(
                {b["kind"] for b in preview["blockers"]}, {"pause", "merge"}
            )
        self.assertEqual(self.one("SELECT count(*) FROM overrides"), 0)

    def test_override_acquires_lock_if_incumbent_finishes(self):
        self.fake.control.write_text("lost")
        incumbent = self.failure("pr", "merge", "11").details["attempt"]
        original = self.fake.candidate
        calls = []

        def candidate(action, *, deadline=None):
            calls.append(action)
            if len(calls) == 2:
                self.call("pr", "merge", "--inspect", incumbent)
            return original(action)

        with patch.object(type(self.fake), "candidate", side_effect=candidate):
            op = self.failure("pr", "merge", "12", override=True).details["attempt"]
        self.assertEqual(self.one("SELECT operation FROM merge_locks"), op)
        self.assertFalse(self.one("SELECT bypass FROM actions WHERE subject='pr:12'"))

    def test_per_command_usage_and_null_directive_deadline(self):
        for path, flag in [
            (("pr", "merge"), "--head"),
            (("board", "decide"), "--answers"),
            (("board", "defer"), "--until"),
        ]:
            self.assertIn(flag, self.call(*path, "--help"))
        self.assertIn("pr merge", self.failure("pr", "missing").details["message"])
        self.start()
        ref = self.call("board", "plan", "NOTE").split()[0]
        self.db.execute("UPDATE obligations SET due=NULL")
        self.assertIn("acknowledged", self.call("ack", ref, actor=1))

    def test_due_inspections_rotate_and_back_off(self):
        from aos.host.duties import Duties

        self.fake.control.write_text("lost")
        op = self.failure("pr", "approve", "12").details["attempt"]
        self.fake.control.write_text("partial")
        with patch("time.time", return_value=1000):
            for delay in (60, 120, 240, 480, 960, 1920, 3600, 3600):
                self.failure("pr", "approve", "--inspect", op)
                self.assertEqual(
                    self.one("SELECT inspect_due FROM actions"), 1000 + delay
                )
        self.db.execute("INSERT INTO sources VALUES('hot',0,0,0)")
        duties = Duties(self.host, {"hot": "fake-github"})
        with patch("aos.host.duties.subprocess.Popen") as launch:
            launch.return_value.poll.return_value = 0
            duties.turn()
            duties.turn()
            self.assertEqual(
                [json.loads(c.args[0][-1])["key"] for c in launch.call_args_list],
                [op, "hot"],
            )

    def test_bounded_report_with_target_mismatch(self):
        self.fake.control.write_text("retarget")
        self.call("pr", "merge", "12")
        self.assertIn("Target mismatch", self.call("report", "pr:12"))
        self.assertEqual(self.one("SELECT mismatched_target FROM actions"), "other")
        self.assertNotIn("Target mismatch", self.call("report", "pr:13"))
        self.db.executemany(
            "INSERT INTO workflow(event,topic,kind,at) VALUES(?,'pr:12','fixture',?)",
            [(str(i), i) for i in range(120)],
        )
        self.assertLessEqual(self.call("report", "pr:12").count("fixture"), 100)

    def test_lane_control_membership_resume_and_override(self):
        self.start()
        self.call("seat", "start", "review", "--lane", "x", actor=3)
        pause = self.call("board", "pause", "lane:x", "FREEZE").split()[0]
        self.assertIn(pause, self.call("inbox", actor=3))
        self.assertNotIn(pause, self.call("inbox", actor=1))
        error = self.failure("pr", "ready", "1", actor=3)
        self.assertEqual(
            (error.code, error.details["scope"]), ("PAUSED", "lane:main/x")
        )
        self.call("pr", "ready", "1", actor=1)
        self.call("pr", "ready", "1", actor=3, override=True)
        self.assertEqual(
            self.failure("board", "resume", "board:main", pause).code, "CONFLICT"
        )
        drain = self.call("board", "drain", "lane:x").split()[0]
        self.assertEqual(self.failure("board", "resume", "lane:x").code, "USAGE")
        self.call("board", "resume", "lane:x", pause)
        for i in (1, 3):
            _, warnings = self.host.dispatch(
                ["issue", "claim", str(i)], instance=self.people[i]
            )
            self.assertEqual(drain in str(warnings), i == 3)
        self.call("board", "resume", "lane:x")
        self.call("pr", "ready", "1", actor=3)
        self.call("board", "pause", "board:main")
        self.assertEqual(self.failure("pr", "ready", "1", actor=1).code, "PAUSED")
        self.call("board", "resume", "board:main")

    def test_role_identity_pinned_on_action_and_project_fallback(self):
        from aos.host import config

        for value in ("", 1, "a b", "--flag"):
            with self.assertRaises(ValueError):
                config.validate("runtime", {"roles": {"review": {"account": value}}})
        self.host.layers["project"]["account"] = "author"
        self.host.layers["runtime"]["roles"]["review"]["account"] = "reviewer"
        self.call("seat", "start", "review")
        self.call("seat", "start", "owner", actor=1)
        for actor, account in enumerate(("reviewer", "author")):
            result = self.call("pr", "approve", str(actor + 1), actor=actor)
            row = self.db.execute(
                "SELECT intent FROM attempts WHERE operation=?", (result["attempt"],)
            ).fetchone()
            intent = json.loads(row[0])
            self.assertEqual(intent["account"], account)
            self.assertEqual(intent["role_account"], actor == 0)

    def test_github_uses_named_role_login_only_in_child(self):
        from aos.adapters.github import Github
        from aos.sdk import Attempt

        payload = dict(
            repo="sample/project",
            topic="pr:sample/project#12",
            kind="pr approve",
            head="a" * 40,
            params=dict(body="ok"),
            account="reviewer",
            role_account=True,
        )
        attempt = Attempt(
            "op", 1, 1, "started", "sender", json.dumps(payload), 123, "boot"
        )
        calls = []

        def run(args, **kwargs):
            calls.append(args)
            if args[1] == "auth":
                self.assertEqual(args[args.index("--user") + 1], "reviewer")
                self.assertNotIn("GH_TOKEN", kwargs["env"])
                return subprocess.CompletedProcess(args, 0, b"fixture\n")
            self.assertEqual(kwargs["env"]["GH_TOKEN"], "fixture")
            self.assertNotIn("fixture", args)
            self.assertEqual(json.loads(kwargs["input"])["event"], "APPROVE")
            return subprocess.CompletedProcess(args, 0, b'{"id":1}')

        with (
            patch.dict(os.environ, GH_TOKEN="default"),
            patch("subprocess.run", side_effect=run),
        ):
            self.assertEqual(Github(None).execute(attempt, 3).status, "confirmed")
            self.assertEqual(os.environ["GH_TOKEN"], "default")
        self.assertEqual(len(calls), 2)
        with patch(
            "subprocess.run",
            side_effect=[
                subprocess.CompletedProcess([], 0, b"fixture"),
                subprocess.TimeoutExpired("gh api", 3),
            ],
        ):
            self.assertEqual(Github(None).execute(attempt, 3).status, "uncertain")

    def test_role_lookup_fails_before_dispatch_and_releases_merge_lock(self):
        from aos.adapters.github import Github

        self.host.layers["runtime"]["roles"]["review"]["account"] = "reviewer"
        self.call("seat", "start", "review")

        def dispatch(attempt, payload):
            with patch("subprocess.run", side_effect=[failure]) as run:
                result = Github(None).execute(attempt, 3)
                self.assertEqual(run.call_count, 1)
                self.assertEqual(run.call_args.args[0][:3], ["gh", "auth", "token"])
                return result

        for failure in (
            subprocess.CompletedProcess([], 1, b""),
            subprocess.TimeoutExpired("gh", 3),
            OSError("missing gh"),
        ):
            with (
                self.subTest(failure=failure),
                patch.object(sync.Sender, "push", side_effect=dispatch),
            ):
                error = self.failure("pr", "merge", "12")
                self.assertEqual(error.code, "REJECTED")
                self.assertEqual(error.details["proof"], "GitHub account unavailable")
                self.assertFalse(self.one("SELECT count(*) FROM merge_locks"))

    def test_missing_role_login_is_named_in_preflight_and_reads(self):
        from aos.adapters.github import Github
        from aos.core.actions import Action

        adapter = Github(None)
        action = Action(
            "pr diff",
            "github",
            "main",
            "pr:org/project#12",
            "org/project",
            1,
            "reviewer",
            {},
            role_account=True,
            echo="none",
        )
        for call in (adapter.candidate, adapter.read):
            with (
                self.subTest(call=call.__name__),
                patch(
                    "subprocess.run",
                    return_value=subprocess.CompletedProcess([], 1, b""),
                ) as run,
                self.assertRaises(Failure) as error,
            ):
                call(action)
            self.assertEqual(run.call_count, 1)
            self.assertEqual(error.exception.code, "UNAVAILABLE")
            self.assertEqual(
                error.exception.details["message"],
                "GitHub login reviewer unavailable for this role. Nothing queued.",
            )

    def test_unique_local_head_prefix_is_still_pinned(self):
        from contextlib import chdir
        from aos.plugins.workflow import resolve_head

        with chdir(self.repo):
            tree = subprocess.check_output(["git", "write-tree"], text=True).strip()
            sha = subprocess.check_output(
                [
                    "git",
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=t@example.org",
                    "commit-tree",
                    tree,
                    "-m",
                    "base",
                ],
                text=True,
            ).strip()
            self.assertEqual(resolve_head(sha[:8]), sha)
            self.assertEqual(
                self.failure("pr", "ready", "12", "--head", sha[:8]).code, "CONFLICT"
            )
            with patch.object(
                type(self.fake), "candidate", return_value=dict(head=sha)
            ):
                self.assertEqual(sha, self.call("pr", "ready", "12", "--head", sha[:8])["head"])
            self.assertEqual(
                self.failure("pr", "ready", "12", "--head", "00000000").code, "USAGE"
            )
            with patch(
                "subprocess.check_output", return_value=sha + "\n" + sha[:8] + "b" * 32
            ):
                with self.assertRaises(Failure):
                    resolve_head(sha[:8])

    def test_issue_owner_lane_creator_follower_and_parent_receive_one_verdict(self):
        self.call("seat", "start", "owner")
        self.call("issue", "claim", "13", "--lane", "x")
        self.call("issue", "claim", "13")
        self.assertEqual(self.one("SELECT count(*) FROM assignments"), 1)
        self.call("pr", "create", "--branch", "work", "--title", "Work", actor=1)
        self.call("pr", "link-issues", "12", "13")
        self.call("inbox", "follow", "pr:12", "--until", "approved", actor=2)
        self.call("seat", "start", "reviewer", "--return-to", "@owner-1", actor=3)
        self.call("pr", "ready", "12")
        self.assertTrue(
            self.one(
                "SELECT count(*) FROM linked_topics WHERE topic='pr:12' AND lane='x'"
            )
        )
        receipt = self.call("pr", "approve", "12", actor=3)
        self.assertEqual(receipt["head"], "a" * 40)
        self.assertEqual(receipt["verdict"], "approved")
        self.assertIn("https://", receipt["url"])
        self.assertEqual(self.call("pr", "approve", "12", actor=3), receipt)
        self.assertEqual(
            self.call("pr", "approve", "--inspect", receipt["attempt"], actor=3),
            receipt,
        )
        self.assertEqual(
            self.one("SELECT count(*) FROM actions WHERE action='pr approve'"), 1
        )
        for i in range(3):
            self.assertEqual(self.call("inbox", actor=i).count("· approved ·"), 1)
        self.assertFalse(self.one("SELECT count(*) FROM subscriptions"))
        self.call("inbox", "follow", "pr:12", "--until", "green")
        self.call("pr", "tests", "publish", "12", "--state", "success", actor=1)
        self.assertFalse(self.one("SELECT count(*) FROM subscriptions"))
        self.assertIn("green", self.call("inbox"))

    def test_child_check_results_do_not_reach_its_supervisor(self):
        self.call("seat", "start", "director")
        self.call("seat", "start", "owner", "--return-to", "@director-1", actor=1)
        self.call("pr", "claim", "12", actor=1)
        self.call("pr", "ready", "12", actor=1)
        self.call("pr", "tests", "publish", "12", "--state", "success", actor=1)
        self.assertNotIn("green", self.call("inbox"))
        # A reader's verdict still reaches the seat it returns to, even one
        # with no claim or follow on the PR.
        self.call("seat", "start", "reviewer", "--return-to", "@director-1", actor=2)
        self.call("pr", "approve", "12", actor=2)
        self.assertEqual(self.call("inbox").count("· approved ·"), 1)

    def test_review_by_a_coordinator_does_not_reach_the_seat_that_started_it(self):
        self.call("seat", "start", "director")
        self.call("seat", "start", "coordinator", "--return-to", "@director-1", actor=1)
        self.call("seat", "start", "owner", "--return-to", "@coordinator-2", actor=2)
        self.call("pr", "claim", "12", actor=2)
        for command in (("review", "12", "--approve-comment"), ("request-changes", "12")):
            with self.subTest(command):
                self.call("pr", *command, "--body", "Reviewed", actor=1)
                self.assertNotIn("pr:12", self.call("inbox"))
        self.assertEqual(self.call("inbox", actor=2).count("· by @coordinator-2"), 2)
        # A follow still tells the parent.
        self.call("inbox", "follow", "pr:12", "--until", "approved")
        self.call("pr", "approve", "12", actor=1)
        self.assertIn("approved", self.call("inbox"))

    def test_reviewer_without_a_role_still_reports_to_the_seat_that_started_it(self):
        self.call("seat", "start", "director")
        self.call("seat", "start", "reviewer", "--return-to", "@director-1", actor=1)
        self.host.store.write(lambda tx: tx.db.execute("UPDATE seats SET role=NULL WHERE parent IS NOT NULL"))
        self.assertEqual(self.one("SELECT count(*) FROM seats WHERE role IS NULL"), 1)
        self.call("pr", "approve", "12", actor=1)
        self.assertIn("· approved ·", self.call("inbox"))

    def test_notices_name_the_reviewer(self):
        self.call("pr", "claim", "12")
        for i in (1, 2):
            self.call("seat", "start", "reviewer", actor=i)
            self.call("pr", "approve", "12", actor=i)
        names = [r[0] for r in self.db.execute("SELECT alias FROM seats WHERE role='reviewer'")]
        self.assertEqual(len(names), 2)
        inbox = self.call("inbox")
        for name in names:
            self.assertEqual(inbox.count(f"· by {name} "), 1, inbox)

    def late_review(self, finish):
        """Return a function that counts a seat's open notices, after a review of a finished PR."""
        self.call("seat", "start", "director")
        self.call("seat", "start", "owner", actor=1)
        self.call("pr", "create", "--branch", "work", "--title", "Work", actor=1)
        self.call("seat", "start", "reviewer", "--return-to", "@director-1", actor=2)
        finish()
        self.call("inbox", actor=1)

        def notices(role):
            return self.one(f"""SELECT COUNT(*) FROM obligations o JOIN mail m ON m.subject=o.subject
                                JOIN seats s ON s.id=o.seat
                                WHERE s.role='{role}' AND o.closed IS NULL AND m.title LIKE 'pr:%12 · %'""")

        self.assertEqual((notices("owner"), notices("director")), (0, 0))
        self.call("pr", "review", "12", "--body", "Read late", "--approve-comment", actor=2)
        return notices

    def test_late_review_of_a_merged_pr_leaves_the_owner_no_work(self):
        notices = self.late_review(lambda: self.call("pr", "merge", "12", actor=1))
        self.call("pr", "review", "12", "--body", "Read late", actor=2)
        self.assertEqual((notices("owner"), notices("director")), (0, 2))
        news = self.db.execute("""SELECT n.kind,n.wake FROM news n JOIN seats s ON s.id=n.seat
                                  WHERE s.role='owner' AND n.kind IN ('approved-comment','commented')""").fetchall()
        self.assertEqual(sorted(map(tuple, news)), [("approved-comment", 0), ("commented", 0)])
        self.assertIn("approved-comment", self.call("inbox", actor=1))
        self.call("pr", "request-changes", "12", "--body", "This is wrong", actor=2)
        self.assertEqual(notices("owner"), 1)

    def test_review_of_a_closed_pr_still_reaches_the_owner(self):
        # GitHub can reopen the PR before the next poll sees it.
        def close():
            with self.db:
                self.db.execute("UPDATE topics SET verdict='closed' WHERE id LIKE 'pr:%12'")

        self.assertEqual(self.late_review(close)("owner"), 1)

    def test_publish_flags(self):
        from aos.plugins.test_broker import parse
        import argparse
        for args in ("", "--state success --verified", "--state success --suite x",
                     "--state success --days 1", "--verified --context x",
                     "--verified --description x", "--verified --days 0", "--verified --days 367",
                     "--state success --context test-broker/unit"):
            with self.assertRaises((argparse.ArgumentError, Failure)):
                parse(["12", *args.split()])
        parse("12 --verified --days 366 --suite x --suite y".split())

    @patch("aos.plugins.test_broker.head_tree", return_value="b"*40)
    @patch("aos.plugins.test_broker.history")
    def test_publish_verified(self, history, tree):
        from tests.test_broker import RUN
        self.call("pr", "claim", "12")
        cmd = ("pr", "tests", "publish", "12", "--verified")
        history.return_value = []
        self.assertEqual(self.failure(*cmd).code, "UNAVAILABLE")
        self.assertEqual(self.one("SELECT COUNT(*) FROM actions"), 0)
        repo = history.call_args.args[0]
        history.return_value = [RUN | dict(repo=repo), RUN | dict(repo=repo, suite="lint", exitCode=1)]
        row = self.call(*cmd, "--suite", "unit", "--suite", "lint", "--suite", "other", structured=True)
        self.assertEqual(row["missing"], ["other"])
        self.assertEqual(row["status"], "confirmed")
        details = [json.loads(r[0]) for r in self.db.execute("SELECT detail FROM workflow WHERE category='check'")]
        self.assertEqual(sorted(r["state"] for r in details), ["failure", "success"])
        self.assertTrue(all(r["verified"] and r["url"] == row["evidence_url"] for r in details))
        report = self.call("report", "pr:12")
        for check in details:
            self.assertIn(f"status · {check['context']} · {check['state']} · verified · run {check['run']}", report)
        self.assertIn("unchanged", self.call(*cmd))
        with closing(sqlite3.connect(self.fake.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM publications").fetchone()[0], 3)

    @patch("aos.plugins.test_broker.head_tree", return_value="b"*40)
    @patch("aos.plugins.test_broker.history")
    def test_automatic_publication_names_the_follow_it_ended(self, history, tree):
        from tests.test_broker import RUN

        history.side_effect = lambda repo, days, **_: [RUN | dict(repo=repo)]
        self.host.layers["runtime"]["test_broker"]["backfill"] = True
        for words in (("pr", "ready", "12"),
                      ("pr", "create", "--branch", "work", "--title", "Work")):
            with self.subTest(command=words[1]):
                self.call("inbox", "follow", "pr:12", "--until", "green")
                _, warnings = self.host.dispatch(list(words), instance=self.people[0])
                self.assertIn("\nfollow ended: green", "".join(warnings))
                self.assertNotIn("Next: aos pr tests publish", "".join(warnings))
                # Publish the same records again for the next command.
                self.fake.path.unlink()

    @patch("aos.plugins.test_broker.head_tree", return_value="b"*40)
    @patch("aos.plugins.test_broker.history")
    def test_verified_inspection(self, history, tree):
        from tests.test_broker import RUN, HEAD
        history.side_effect = lambda repo, days: [RUN | dict(repo=repo)]
        cmd = ("pr", "tests", "publish")
        self.fake.control.write_text("lost")
        lost = self.failure(*cmd, "12", "--verified")
        self.assertEqual(lost.code, "UNCERTAIN")
        op = lost.details["attempt"]
        self.assertEqual(lost.details["next"], "aos pr tests publish --inspect " + op)
        self.fake.control.unlink()
        partial = self.failure(*cmd, "--inspect", op)
        self.assertIn("partial", partial.details["proof"])
        self.assertEqual(partial.details["next"], "aos pr tests publish 12 --verified --head " + HEAD)
        history.assert_called_once()
        self.assertIn("confirmed", self.call(*cmd, "12", "--verified"))

    def test_ready_hint_names_the_non_default_board(self):
        boards = self.host.layers["project"]["boards"]
        boards["second"]["repo"] = "acme/app"
        boards["third"] = dict(boards["second"])
        _, warnings = self.host.dispatch(
            ["pr", "ready", "12", "--board", "second"], instance=self.people[0]
        )
        self.assertIn("Next: aos pr tests publish pr:acme/app#12 --board second --head ", "".join(warnings))

    def test_ready_suggests_publication_only_until_evidence_exists(self):
        self.call("pr", "claim", "12")

        def advice(verb, **flags):
            return self.host.dispatch(["pr", verb, "12"], instance=self.people[0], **flags)[1]

        warnings = advice("ready")
        self.assertIn("Next: aos pr tests publish 12 --head " + "a" * 40 + " (add --verified or --state STATE)", warnings)
        self.assertNotIn("Missing test evidence", warnings)
        self.assertIn("Missing review evidence", warnings)
        for output in (self.call("report", "pr:12"), advice("merge", dry_run=True)):
            self.assertIn("Missing test evidence", output)
        self.call("pr", "tests", "publish", "12", "--state", "success")
        self.assertNotIn("test", str(advice("ready")))

    def test_verdict_evidence_and_merge_warnings(self):
        self.call("pr", "claim", "12")
        self.call("seat", "start", "reviewer", actor=1)

        def advice(**flags):
            return str(
                self.host.dispatch(
                    ["pr", "merge", "12"], instance=self.people[0], **flags
                )[1]
            )

        self.assertIn("Head unknown", advice(dry_run=True))
        self.call("pr", "ready", "12")
        self.call("pr", "review", "12", "--body", "Question?", actor=1)
        self.assertIn("Missing review evidence", self.call("report", "pr:12"))
        self.call(
            "pr", "review", "12", "--approve-comment", "--body", "Approved", actor=1
        )
        report = self.call("report", "pr:12")
        self.assertIn("approved-comment", report)
        self.assertIn("Comment sign-off by @reviewer-", report)
        self.assertIn("no native approval", report)
        self.call("pr", "request-changes", "12", "--body", "broken", actor=1)
        self.call("pr", "tests", "publish", "12", "--state", "failure")
        for text in [self.call("report", "pr:12"), advice(dry_run=True), advice()]:
            for label in (
                "Changes requested by @reviewer-",
                "Missing review evidence",
                "Failed check aos/manual",
            ):
                self.assertIn(label, text)
            self.assertNotIn("Readiness not recorded", text)
            self.assertNotIn("Missing test evidence", text)
        self.assertIn("Using observed head " + "a" * 40, advice(dry_run=True))
        self.call("pr", "approve", "12", actor=1)
        self.call("pr", "tests", "publish", "12", "--state", "success")
        text = advice(dry_run=True)
        for label in (
            "Missing review",
            "Changes requested",
            "Failed check",
            "Missing independent",
        ):
            self.assertNotIn(label, text)

    def test_linked_issue_hold_in_report_preview_and_merge(self):
        self.start()
        self.call("pr", "link-issues", "12", "77", actor=1)
        self.call("board", "hold", "issue:77", "WAIT")

        def advice(number, preview):
            return str(
                self.host.dispatch(
                    ["pr", "merge", number], instance=self.people[1], dry_run=preview
                )[1]
            )

        for text in (
            self.call("report", "pr:12"),
            advice("12", True),
            advice("12", False),
        ):
            self.assertIn("issue:77 (linked)", text)
            self.assertIn("WAIT", text)
        self.assertNotIn("WAIT", advice("13", True))
        self.assertNotIn("WAIT", self.call("report", "pr:13"))

    def test_workflow_event_outcomes_and_signoff_marker(self):
        expected = []
        head = "a" * 40
        for verb, flags, verdict in (
            ("review", [], "commented"),
            ("review", ["--approve-comment"], "approved-comment"),
            ("request-changes", [], "changes_requested"),
            ("approve", [], "approved"),
        ):
            self.call("pr", verb, "12", "--body", "Approved?", *flags)
            expected.append(dict(kind_name="pr " + verb, head=head, verdict=verdict))
        for state in ("pending", "failure", "error", "success"):
            self.call(
                "pr", "tests", "publish", "12", "--state", state, "--context", "ci/unit"
            )
            expected.append(
                dict(
                    kind_name="pr tests publish",
                    head=head,
                    state="failure" if state == "error" else state,
                    context="ci/unit",
                )
            )
        self.host.writer.close()
        self.host.writer.worker.wait(timeout=5)
        events = self.call("events", "read", "--type", "workflow.recorded")["events"]
        self.assertEqual([e["data"] for e in events], expected)
        self.assertTrue(
            all(e["recorded_at"] > 0 and e["topic"] == "pr:12" for e in events)
        )
        bodies = [
            json.loads(row[0])["params"]["body"]
            for row in self.db.execute(
                """SELECT intent FROM attempts WHERE json_extract(intent,'$.kind')='pr review' ORDER BY rowid"""
            )
        ]
        operation = self.one("SELECT id FROM actions WHERE action='pr review' ORDER BY rowid DESC LIMIT 1")
        marker = f"<!-- aos:review verdict=approved-comment operation={operation} -->"
        first = self.one("SELECT id FROM actions WHERE action='pr review' ORDER BY rowid LIMIT 1")
        self.assertEqual(bodies[0], f"<!-- aos:review-id {first} -->\n\nApproved?")
        self.assertEqual(bodies[1].splitlines()[1], marker)

    def test_signoff_replaces_only_own_request_and_pending_is_quiet(self):
        self.call("pr", "claim", "12")
        self.call("inbox", "follow", "pr:12", "--until", "changed")
        self.call("pr", "tests", "publish", "12", "--state", "pending", actor=1)
        self.assertEqual(self.one("SELECT condition FROM subscriptions"), "changed")
        self.assertNotIn("pending", self.call("inbox"))
        for i in (1, 2):
            self.call("seat", "start", "reviewer", actor=i)
            self.call("pr", "request-changes", "12", "--body", "Change", actor=i)
        self.call("pr", "review", "12", "--approve-comment", "--body", "Fixed", actor=1)
        _, warnings = self.host.dispatch(
            ["pr", "merge", "12"], instance=self.people[0], dry_run=True
        )
        first, second = [
            r[0]
            for r in self.db.execute(
                "SELECT alias FROM seats WHERE role='reviewer' ORDER BY number"
            )
        ]
        self.assertIn(f"Comment sign-off by {first} · no native approval", warnings)
        self.assertNotIn(f"Changes requested by {first} at head", warnings)
        self.assertIn(f"Changes requested by {second} at head", warnings)
        self.assertNotIn("Missing independent review evidence", warnings)

    def test_plain_comment_voids_own_signoff(self):
        self.call("pr", "claim", "12")
        self.call("seat", "start", "reviewer", actor=1)
        self.call("pr", "review", "12", "--approve-comment", "--body", "Fine", actor=1)

        def warnings():
            return self.host.dispatch(
                ["pr", "merge", "12"], instance=self.people[0], dry_run=True
            )[1]

        self.assertNotIn("Missing independent review evidence", warnings())
        self.call("pr", "review", "12", "--body", "Please add a test", actor=1)
        self.assertIn("Missing independent review evidence", warnings())

    def test_retired_creator_and_follower_get_no_verdict(self):
        self.call("pr", "create", "--branch", "work", "--title", "Work")
        self.call("inbox", "follow", "pr:12", "--until", "merged")
        self.call("seat", "retire")
        self.call("pr", "approve", "12", actor=1)
        self.assertFalse(
            self.one("SELECT count(*) FROM mail WHERE title LIKE '%approved%'")
        )

    def test_completed_creator_gets_no_implicit_verdict(self):
        self.call("pr", "create", "--branch", "work", "--title", "Work")
        self.call("pr", "claim", "12")
        self.call("board", "complete", self.one("SELECT id FROM assignments"))
        self.call("pr", "approve", "12", actor=1)
        self.assertNotIn("approved", self.call("inbox"))
        self.assertNotIn("Missing independent", self.call("report", "pr:12"))
