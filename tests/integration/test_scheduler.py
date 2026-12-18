"""Exercise scope, deadlines and recovery through the same SDK as a consumer."""

import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from aos.core.api import Caller
from aos.plugins.scheduler.github import synchronize
from aos.sdk import connect

HEAD = "a" * 40


class Forge:
    repo = "example/project"
    terminal = "MERGED"
    first = True
    ci = "PENDING"
    review = None
    mergeable = "MERGEABLE"
    threads = 0
    pr_comments = ()

    def api(self, path, query):
        fields = query["variables"]
        pr = 7 if self.first and not fields.get("cursor") else 8
        more = self.first and pr == 7
        row = {
            "state": "OPEN",
            "number": pr,
            "headRefName": "feature",
            "headRefOid": HEAD,
            "body": "Closes #42 and #43",
            "commits": {
                "nodes": [
                    {"commit": {"oid": HEAD, "statusCheckRollup": {"state": self.ci}}}
                ]
            },
            "reviewDecision": self.review,
            "mergeable": self.mergeable,
            "comments": {
                "totalCount": len(self.pr_comments),
                "nodes": list(self.pr_comments),
            },
            "reviews": {"totalCount": 0, "nodes": []},
            "labels": {"totalCount": 0, "nodes": []},
            "reviewThreads": {
                "totalCount": self.threads,
                "nodes": [],
                "pageInfo": {"hasNextPage": False, "endCursor": None},
            },
            "closingIssuesReferences": {
                "totalCount": 1,
                "nodes": [{"number": 44, "repository": {"nameWithOwner": self.repo}}],
            },
        }
        if "number" in fields:
            result = {
                "pullRequest": {
                    **row,
                    "number": fields["number"],
                    "state": self.terminal,
                }
            }
        else:
            result = {
                "pullRequests": {
                    "nodes": [row],
                    "totalCount": 2 if self.first else 1,
                    "pageInfo": {
                        "hasNextPage": more,
                        "endCursor": "next" if more else None,
                    },
                }
            }
        return {"data": {"repository": {"nameWithOwner": self.repo, **result}}}


class Scheduler(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.path = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.operator = self.stack.enter_context(connect(self.path))
        self.director = self.bind(self.operator, "director", "d")
        self.lane = self.bind(self.director, "coordinator", "c", lane="deploy")
        self.owner = self.bind(self.lane, "owner", "o")
        self.intent = {"owner": "o", "request": "work"}
        self.reserve = {**self.intent, "terminal": "land", "prs": [7]}

    def ok(self, actor, operation, **payload):
        result = actor.call(operation, payload)
        self.assertEqual(result.exit_code, 0, result)
        return result.data

    def bind(self, parent, role, seat, **params):
        execution = "exec-" + seat
        self.ok(
            parent,
            "seat.bind",
            role=role,
            seat=seat,
            execution=execution,
            identity=seat,
            parent=None if parent is self.operator else parent.caller.seat,
            **params,
        )
        return self.stack.enter_context(connect(self.path, Caller(seat, execution)))

    def observe(self, pr=7, generation=1, state="open", head=HEAD):
        self.ok(
            self.operator,
            "scheduler.observe",
            pr=pr,
            generation=generation,
            state=state,
            issues=[42],
            branch="feature",
            head=head,
        )

    def assign(self):
        self.observe()
        self.ok(self.lane, "scheduler.reserve", **self.reserve)
        self.ok(self.lane, "scheduler.dispatch", **self.intent)

    def test_promotion_requires_build_scope_and_supervisor(self):
        self.reserve["terminal"] = "build"
        self.assign()
        promote = {**self.intent, "prs": [7]}
        self.assertEqual(
            self.director.call("scheduler.promote", promote).code,
            "scheduler.wrong_actor",
        )
        self.assertEqual(
            self.lane.call("scheduler.promote", {**promote, "prs": [8]}).code,
            "scheduler.scope_changed",
        )
        self.ok(self.director, "control.hold", issue=42, token="test")
        self.assertEqual(
            self.lane.call("scheduler.promote", promote).code, "issue_held"
        )

    def test_review_only_does_not_promote(self):
        self.reserve["terminal"] = "review"
        self.assign()
        self.assertEqual(
            self.lane.call("scheduler.promote", {**self.intent, "prs": [7]}).code,
            "scheduler.build_assignment_required",
        )

    def test_scope_and_retry_guards(self):
        self.assign()
        self.bind(self.lane, "owner", "other")
        rival = {**self.reserve, "request": "other", "owner": "other"}
        self.assertEqual(
            self.lane.call("scheduler.reserve", rival).code, "scheduler.overlap"
        )
        self.assertEqual(
            self.lane.call(
                "scheduler.reserve", {**self.reserve, "terminal": "build"}
            ).code,
            "scheduler.request_conflict",
        )
        self.assertEqual(
            self.lane.call("scheduler.dispatch", self.intent).code, "unchanged"
        )
        self.ok(self.director, "control.hold", issue=42, token="test")
        for op, request in (("reserve", self.reserve), ("dispatch", self.intent)):
            self.assertEqual(
                self.lane.call("scheduler." + op, request).code, "issue_held"
            )
        self.ok(self.director, "control.release", issue=42, token="test")
        self.ok(self.lane, "scheduler.expand", **self.intent, issues=[50])
        self.assertEqual(
            self.ok(self.owner, "scheduler.status", owner="o")["issues"], [42, 50]
        )
        self.ok(self.lane, "scheduler.release", **self.intent)
        self.assertEqual(
            self.lane.call("scheduler.dispatch", self.intent).code, "scheduler.released"
        )
        self.ok(self.lane, "scheduler.reserve", **rival)

    def test_follow_up_requires_confirmed_closure(self):
        self.assign()
        self.observe(8)
        request = {**self.intent, "pr": 8, "branch": "feature", "issues": [42]}
        self.assertEqual(
            self.owner.call("scheduler.bind", {**request, "branch": "other"}).code,
            "scheduler.branch_or_links_changed",
        )
        self.observe(7, 2, "merged")
        effect = self.ok(
            self.director,
            "effect.prepare",
            kind="post",
            target="issue",
            revision="one",
            fingerprint="x",
            pr=7,
        )
        self.assertEqual(
            self.owner.call("scheduler.bind", request).code,
            "scheduler.work_outstanding",
        )
        self.ok(
            self.director,
            "effect.reconcile",
            key=effect["key"],
            attempt=1,
            outcome="done",
            evidence="id",
        )
        result = self.ok(self.owner, "scheduler.bind", **request)
        self.assertEqual((result["prs"], result["issues"]), ([8], [42]))
        self.assertIsNone(self.owner.store.wait("seat/o"))
        self.assertEqual(self.owner.call("scheduler.bind", request).code, "unchanged")

    def test_supervisor_folds_issue_then_owner_links_it(self):
        self.assign()
        self.ok(self.lane, "scheduler.expand", **self.intent, issues=[43])
        self.ok(
            self.operator,
            "scheduler.observe",
            pr=7,
            generation=2,
            state="open",
            issues=[42, 43],
            branch="feature",
            head=HEAD,
        )
        outcome = self.owner.provider_call(
            "issue.link",
            {
                "request": "work",
                "issue": 43,
                "pr": 7,
                "branch": "feature",
                "head": HEAD,
            },
        )
        self.assertEqual(outcome.exit_code, 0, outcome)
        self.assertEqual(outcome.data["issues"], [42, 43])
        self.assertEqual(self.ok(self.owner, "issue.inspect", issue=43)["owner"], "o")

    def test_supervisor_assigns_an_already_open_followup_without_an_overlap_window(
        self,
    ):
        self.assign()
        self.observe(7, 2, "closed")
        self.ok(
            self.operator,
            "scheduler.observe",
            pr=8,
            generation=1,
            state="open",
            issues=[43],
            branch="next",
            head=HEAD,
        )
        request = {**self.intent, "issues": [43]}
        self.assertEqual(
            self.lane.call("scheduler.expand", request).code,
            "scheduler.reconcile_linked_prs",
        )
        self.assertEqual(
            self.lane.call(
                "scheduler.expand", {**self.intent, "issues": [45], "prs": [8]}
            ).code,
            "scheduler.branch_or_links_changed",
        )
        self.assertEqual(self.ok(self.owner, "scheduler.status", owner="o")["prs"], [7])
        self.ok(self.lane, "scheduler.expand", **request, prs=[8])
        result = self.ok(
            self.owner,
            "scheduler.bind",
            **self.intent,
            pr=8,
            branch="next",
            issues=[43],
        )
        self.assertEqual((result["prs"], result["issues"]), ([8], [42, 43]))
        self.assertIsNone(self.owner.state.read("reservation/pr/7")[1])
        self.assertEqual(self.ok(self.owner, "issue.inspect", issue=43)["owner"], "o")

    def test_coordinator_can_ask_directors_scoped_ruler_without_granting_more_work(
        self,
    ):
        self.assign()
        ruler = self.bind(self.director, "ruler", "r", pr=7)
        question = {
            "owner": "o",
            "ruler": "r",
            "kind": "advice",
            "question": "grant-fit",
            "revision": 1,
            "ref": "board/123",
            "pr": 7,
            "head": HEAD,
        }
        decision = self.ok(self.lane, "decision.ask", **question)
        self.assertEqual(decision["execution"], "exec-r")
        self.ok(
            ruler,
            "decision.answer",
            id=decision["id"],
            kind="advice",
            revision=1,
            ref="inside-grant",
        )
        self.assertEqual(
            self.ok(self.lane, "decision.status", id=decision["id"])["response"],
            "inside-grant",
        )
        self.ok(self.lane, "decision.close", id=decision["id"], ref="verified")
        self.assertEqual(
            self.ok(self.owner, "scheduler.status", owner="o")["issues"], [42]
        )
        self.assertEqual(
            ruler.call("scheduler.expand", {**self.intent, "issues": [99]}).code,
            "role_denied",
        )
        self.assertEqual(
            self.lane.call("decision.ask", {**question, "pr": 8}).code,
            "scheduler.outside_scope",
        )

    def test_standalone_root_overlap_and_referral(self):
        decision = self.ok(self.operator, "scheduler.admit", kind="item", issues=[42])
        self.assertEqual(decision, {"action": "refer", "root": "d"})
        self.ok(
            self.operator,
            "scheduler.refer",
            request="one",
            reference="brief",
            issues=[42],
        )
        self.assertTrue(
            self.ok(self.director, "scheduler.receive", request="one")["received"]
        )
        with tempfile.TemporaryDirectory() as root, connect(Path(root)) as op:
            request = {
                "role": "work-on-issue",
                "seat": "a",
                "identity": "x",
                "execution": "e",
                "issue": 42,
            }
            self.ok(op, "seat.bind", **request)
            with connect(Path(root), Caller("a", "e")) as single:
                bound = single.call(
                    "seat.bind",
                    {
                        "role": "owner",
                        "seat": "item",
                        "identity": "y",
                        "execution": "e-item",
                        "parent": "a",
                    },
                )
                self.assertEqual(bound.exit_code, 0)
                intent = {"owner": "item", "request": "one"}
                self.ok(
                    single, "scheduler.reserve", **intent, issues=[42], terminal="build"
                )
                self.assertEqual(
                    single.call("scheduler.expand", {**intent, "issues": [99]}).code,
                    "scheduler.outside_root",
                )
            self.assertEqual(
                op.call("seat.bind", {**request, "seat": "b", "execution": "f"}).code,
                "scheduler.root_overlap",
            )
            self.ok(
                op,
                "seat.bind",
                **{**request, "seat": "b", "execution": "f", "issue": 43},
            )

    def ask(self):
        self.assign()
        ruler = self.bind(self.director, "ruler", "r", pr=7)
        question = {
            "owner": "o",
            "ruler": "r",
            "pr": 7,
            "head": HEAD,
            "revision": 1,
            "kind": "ruling",
            "question": "q",
            "ref": "PR#7",
            "seconds": 10,
        }
        row = self.ok(self.owner, "decision.ask", **question)
        return ruler, question, row

    def test_ruling_requires_explicit_reconciliation(self):
        ruler, _, row = self.ask()
        reply = {"id": row["id"], "kind": "ruling", "revision": 1, "ref": "proof"}
        self.assertEqual(
            ruler.call("decision.answer", {**reply, "kind": "advice"}).code,
            "decision.wrong_authority",
        )
        self.ok(ruler, "decision.answer", **reply)
        self.assertEqual(
            self.lane.call("scheduler.release", self.intent).code,
            "scheduler.decisions_open",
        )
        self.ok(self.owner, "decision.close", id=row["id"], ref="applied")
        self.ok(self.lane, "scheduler.release", **self.intent)

    def test_freeze_stops_supersession_and_reply(self):
        ruler, question, row = self.ask()
        # Move to the follow-up before freezing the previous reader so the
        # new question cannot trip the original PR's reservation check.
        self.observe(7, 2, "merged")
        self.observe(8)
        self.ok(self.owner, "scheduler.bind", **self.intent, pr=8, branch="feature")
        self.bind(self.director, "ruler", "r2", issue=42)
        self.ok(
            self.director,
            "handoff.begin",
            seat="r",
            execution="exec-r",
            transfer="move",
            reason="test",
        )
        change = {
            **question,
            "ruler": "r2",
            "revision": 2,
            "issue": 42,
            "pr": None,
            "head": None,
        }
        before = self.operator.state.describe()
        self.assertEqual(self.owner.call("decision.ask", change).code, "handoff.frozen")
        self.assertEqual(
            ruler.call(
                "decision.answer",
                {"id": row["id"], "kind": "ruling", "revision": 1, "ref": "proof"},
            ).code,
            "handoff.frozen",
        )
        self.assertEqual(
            self.owner.call("decision.close", {"id": row["id"], "ref": "test"}).code,
            "handoff.frozen",
        )
        self.assertEqual(self.operator.state.describe(), before)
        self.ok(self.director, "handoff.abort", seat="r", transfer="move")
        self.ok(self.owner, "decision.ask", **change)
        self.assertEqual(
            self.ok(self.owner, "decision.status", id=row["id"])["status"], "superseded"
        )

    def test_expiry_wakes_once_and_cannot_clear_ruling(self):
        ruler, _, row = self.ask()
        with patch(
            "aos.core.engine.time_ns", return_value=row["deadline_ms"] * 1000000
        ):
            self.assertEqual(
                self.operator.call("decision.expire", {}).code, "provider_required"
            )
            self.assertEqual(
                self.operator.provider_call("decision.expire", {}).data, {"expired": 1}
            )
            self.assertEqual(
                self.operator.provider_call("decision.expire", {}).code, "unchanged"
            )
            self.assertIsNone(self.operator.store.wait("seat/r"))
            wake = self.owner.store.wait("seat/o")
            self.owner.store.ack("seat/o", wake.id, self.owner.caller)
            self.assertEqual(
                self.owner.store.wait("seat/o").signal.reason, "decision.expired"
            )
            self.assertEqual(
                ruler.call(
                    "decision.answer",
                    {"id": row["id"], "kind": "ruling", "revision": 1, "ref": "proof"},
                ).code,
                "decision.obsolete_or_expired",
            )
            self.assertEqual(
                self.lane.call("scheduler.release", self.intent).code,
                "scheduler.decisions_open",
            )
            self.ok(self.owner, "decision.escalate", id=row["id"], ref="escalated")

    def test_github_pagination_and_missing_pr_proof(self):
        forge = Forge()
        self.assertEqual(synchronize(self.operator, forge).data["open"], 2)
        self.assertEqual(
            self.lane.call("scheduler.reserve", self.reserve).code,
            "scheduler.reconcile_linked_prs",
        )
        forge.first = False
        forge.terminal = "OPEN"
        before = self.operator.state.describe()
        with self.assertRaises(OSError):
            synchronize(self.operator, forge)
        self.assertEqual(self.operator.state.describe(), before)
        forge.terminal = "MERGED"
        self.assertEqual(synchronize(self.operator, forge).data["open"], 1)
        result = self.ok(self.lane, "scheduler.reserve", **{**self.reserve, "prs": [8]})
        self.assertEqual(result["issues"], [42, 43, 44])

    def test_forge_changes_at_fixed_head_and_no_partial_publish(self):
        forge = Forge()
        forge.first = False
        synchronize(self.operator, forge)
        self.ok(self.lane, "scheduler.reserve", **{**self.reserve, "prs": [8]})
        self.ok(self.lane, "scheduler.dispatch", **self.intent)
        wake = self.owner.store.wait("seat/o")
        self.owner.store.ack("seat/o", wake.id, self.owner.caller)
        initial = self.operator.state.describe()
        forge.mergeable = "UNKNOWN"
        self.assertEqual(synchronize(self.operator, forge).code, "unchanged")
        forge.ci = "SUCCESS"
        forge.threads = 1
        with self.assertRaises(OSError):
            synchronize(self.operator, forge)
        self.assertEqual(self.operator.state.describe(), initial)
        forge.threads = 0
        for field, value, code in (
            ("ci", "SUCCESS", "pr.ci"),
            ("mergeable", "CONFLICTING", "pr.mergeability"),
            ("review", "APPROVED", "pr.review"),
            (
                "pr_comments",
                [{"id": "review-release", "updatedAt": "2026-12-17T00:00:00Z"}],
                "pr.review",
            ),
        ):
            setattr(forge, field, value)
            self.assertEqual(synchronize(self.operator, forge).outcome, "pending")
            for actor in (self.owner, self.lane):
                scope = "seat/" + actor.caller.seat
                delivery = actor.store.wait(scope, actor.caller)
                self.assertEqual(delivery.signal.reason, code)
                self.assertEqual(
                    actor.store.ack(scope, delivery.id, actor.caller), "acked"
                )
                self.assertIsNone(actor.store.wait(scope))
            self.assertEqual(synchronize(self.operator, forge).code, "unchanged")

    def test_managed_observations_expire_and_cannot_be_forged(self):
        forge = Forge()
        forge.first = False
        self.owner.store.production = self.operator.store.production = (
            self.lane.store.production
        ) = True
        reserve = {**self.reserve, "prs": [8]}
        self.assertEqual(
            self.lane.call("scheduler.reserve", reserve).code,
            "scheduler.refresh_required",
        )
        self.assertEqual(
            self.operator.call(
                "scheduler.observe",
                {
                    "pr": 8,
                    "head": HEAD,
                    "branch": "test",
                    "state": "open",
                    "generation": 1,
                    "issues": [42],
                },
            ).code,
            "provider_required",
        )
        self.assertEqual(synchronize(self.operator, forge).data["open"], 1)
        self.ok(self.lane, "scheduler.reserve", **reserve)
        with patch("aos.core.engine.time_ns", return_value=2**62):
            self.assertEqual(
                self.lane.call("scheduler.dispatch", self.intent).code,
                "scheduler.refresh_required",
            )

    def managed(self):
        self.ok_start("watch-a")
        forge = Pages()
        self.assertEqual(synchronize(self.operator, forge).exit_code, 0)
        self.ok(self.lane, "scheduler.reserve", **self.reserve)
        self.ok(self.lane, "scheduler.dispatch", **self.intent)
        wake = self.owner.store.wait("seat/o")
        self.owner.store.ack("seat/o", wake.id, self.owner.caller)
        return forge

    def ok_start(self, generation):
        self.operator.service_generation = None
        result = self.operator.provider_call("watch.start", {"generation": generation})
        self.assertEqual(result.exit_code, 0, result)
        self.operator.service_generation = generation

    def test_missing_terminal_evidence_cannot_block_healthy_pr_or_close_the_gap(self):
        forge = self.managed()
        forge.pages = [[7]]
        forge.missing = {8}
        forge.review = "APPROVED"
        self.operator.store.production = True
        result = synchronize(self.operator, forge)
        self.assertEqual(result.data["gaps"], [8])
        self.assertTrue(result.data["incomplete"])
        self.assertFalse(self.ok(self.operator, "project.pr", pr=8)["fresh"])
        self.assertTrue(self.ok(self.operator, "project.pr", pr=7)["fresh"])
        summary = self.ok(self.operator, "project.status")
        self.assertFalse(summary["fresh"])
        self.assertEqual(summary["gap_count"], 1)
        self.assertEqual(self.owner.store.wait("seat/o").signal.reason, "pr.review")
        self.assertEqual(
            self.ok(self.operator, "scheduler.inspect", pr=7)["signals"]["decision"],
            "APPROVED",
        )
        self.assertEqual(
            self.operator.call("scheduler.inspect", {"pr": 8}).code,
            "scheduler.refresh_required",
        )
        self.assertEqual(self.ok(self.operator, "scheduler.snapshot")["prs"], [7, 8])
        forge.missing.clear()
        self.assertFalse(synchronize(self.operator, forge).data["incomplete"])
        self.assertEqual(
            self.ok(self.operator, "scheduler.inspect", pr=8)["state"], "merged"
        )

    def test_targeted_sync_can_refresh_healthy_landing_but_not_a_gap(self):
        from time import time_ns

        from aos.core.api import Actor, Context
        from aos.plugins.scheduler import guard

        forge = self.managed()
        self.operator.service_generation = None
        forge.pages = [[7]]
        forge.missing = {8}
        forge.ci = "SUCCESS"
        with self.assertRaises(OSError):
            synchronize(self.operator, forge)
        result = synchronize(self.operator, forge, [7], targeted=True)
        self.assertEqual(result.data["gaps"], [8])
        state = self.operator.state
        before = state.describe()
        with self.assertRaises(OSError):
            synchronize(self.operator, forge, [8], targeted=True)
        self.assertEqual(before, state.describe())
        ctx = Context(
            Actor("c", "exec-c", "coordinator"),
            time_ns() // 1000000,
            state.read,
            production=True,
        )
        self.assertEqual(guard(ctx, "o", pr=7, land=True)["prs"], [7])

    def test_healthy_ci_wait_survives_an_unrelated_gap_but_ends_on_its_own_gap(self):
        forge = self.managed()
        self.bind(self.owner, "implementer", "i")
        reader = self.bind(self.owner, "reviewer", "r")
        self.ok(
            self.owner, "review.plan", pr=7, head=HEAD, implementer="i", reviewer="r"
        )
        self.ok(reader, "review.attest", pr=7, head=HEAD, verdict="approved")
        forge.pages = [[7]]
        forge.missing = {8}
        forge.ci = "EXPECTED"
        self.assertEqual(synchronize(self.operator, forge).data["gaps"], [8])
        self.assertEqual(self.ok(self.operator, "supervision.health")["runnable"], 0)
        forge.pages = [[8]]
        forge.missing = {7}
        self.assertEqual(synchronize(self.operator, forge).data["gaps"], [7])
        self.assertEqual(self.ok(self.operator, "supervision.health")["runnable"], 1)

    def test_partial_graphql_exit_keeps_good_siblings_and_isolates_unknown_links(self):
        forge = self.managed()
        forge.error = "reviews"
        forge.ci = "SUCCESS"
        self.operator.store.production = True
        old = self.operator.state.read("scheduler/pr/8")
        self.assertEqual(synchronize(self.operator, forge).data["gaps"], [8])
        self.assertEqual(self.owner.store.wait("seat/o").signal.reason, "pr.ci")
        self.assertEqual(old, self.operator.state.read("scheduler/pr/8"))
        self.assertEqual(
            self.ok(self.operator, "scheduler.inspect", pr=7)["signals"]["ci"],
            "SUCCESS",
        )
        forge.error = "closingIssuesReferences"
        self.assertTrue(synchronize(self.operator, forge).data["incomplete"])
        self.assertEqual(
            self.operator.call("scheduler.inspect", {"pr": 7}).code,
            "scheduler.refresh_required",
        )
        forge.error = "none"
        with self.assertRaises(OSError):
            synchronize(self.operator, forge)
        forge.error = None
        self.assertFalse(synchronize(self.operator, forge).data["incomplete"])

    def test_missing_pr_rotation_survives_watcher_change_and_bounds_reads(self):
        forge = self.managed()
        forge.pages = [list(range(7, 15))]
        self.assertEqual(synchronize(self.operator, forge).data["open"], 8)
        forge.pages = [[7]]
        forge.missing = set(range(8, 15))
        attempts = set()
        for n in range(6):
            self.ok_start("next-" + str(n))
            forge.calls.clear()
            result = synchronize(self.operator, forge)
            self.assertEqual(result.data["gaps"], sorted(forge.missing))
            self.assertLessEqual(len(forge.calls), 4)
            attempts.update(forge.calls[1:])
        self.assertEqual(attempts, forge.missing)

    def test_cursor_restart_and_thread_checkpoint(self):
        forge = self.managed()
        forge.pages = [[7], [8], [9], [10]]
        self.assertTrue(synchronize(self.operator, forge).data["incomplete"])
        self.ok_start("new")
        forge.calls.clear()
        self.assertEqual(synchronize(self.operator, forge).data["open"], 4)
        self.assertEqual(forge.calls[0], "page-3")
        forge.pages = [[7, 8, 9, 10]]
        forge.deep = 7
        before = self.operator.state.read("scheduler/pr/7")
        forge.calls.clear()
        self.assertEqual(synchronize(self.operator, forge).data["gaps"], [7])
        self.assertEqual(len(forge.calls), 4)
        self.assertEqual(before, self.operator.state.read("scheduler/pr/7"))
        self.ok_start("third")
        forge.calls.clear()
        self.assertFalse(synchronize(self.operator, forge).data["incomplete"])
        self.assertEqual(forge.calls, ["page-0", "thread-4", "thread-5"])
        self.assertEqual(self.owner.store.wait("seat/o").signal.reason, "pr.review")

    def test_slow_followup_does_not_hold_state_or_keep_an_old_watcher_alive(self):
        forge = self.managed()
        forge.pages = [[7]]
        forge.missing = {8}
        forge.ci = "SUCCESS"
        with connect(self.path) as new:

            def replace():
                self.ok(new, "scheduler.snapshot")
                self.assertEqual(
                    new.provider_call(
                        "watch.start", {"generation": "replacement"}
                    ).exit_code,
                    0,
                )

            forge.slow = replace
            self.assertEqual(synchronize(self.operator, forge).code, "stale_watcher")
        self.assertIsNone(self.owner.store.wait("seat/o"))


class Pages(Forge):
    """Small pages let tests exercise real cursor and timeout paths in memory."""

    error = deep = slow = None

    def __init__(self):
        self.pages = [[7, 8]]
        self.missing = set()
        self.calls = []

    def api(self, path, query):
        import json
        import subprocess

        fields = query["variables"]
        response = super().api(path, query)
        repo = response["data"]["repository"]
        if "number" in fields:
            number = fields["number"]
            if "cursor" in fields:
                index = int(fields["cursor"].split("-")[1])
                self.calls.append(fields["cursor"])
                repo["pullRequest"]["reviewThreads"] = self.threads_at(index)
            else:
                self.calls.append(number)
                if number in self.missing:
                    if self.slow:
                        self.slow()
                    raise TimeoutError
            return response
        i = int((fields.get("cursor") or "page-0").split("-")[1])
        self.calls.append(f"page-{i}")
        page = repo["pullRequests"]
        row = page["nodes"][0]
        page.update(
            totalCount=sum(map(len, self.pages)),
            nodes=[],
            pageInfo={
                "hasNextPage": i + 1 < len(self.pages),
                "endCursor": f"page-{i + 1}",
            },
        )
        for number in self.pages[i]:
            current = {
                **row,
                "number": number,
                "body": "Closes #" + str(number + 100),
                "closingIssuesReferences": {"totalCount": 0, "nodes": []},
            }
            if number == self.deep:
                current["reviewThreads"] = self.threads_at(0)
            page["nodes"].append(current)
        if self.error:
            path = ["repository", "pullRequests", "nodes", 1, self.error]
            response["errors"] = [
                {"path": path if self.error != "none" else ["repository"]}
            ]
            raise OSError(
                "CLI reported partial data"
            ) from subprocess.CalledProcessError(
                1, "gh", output=json.dumps(response).encode()
            )
        return response

    @staticmethod
    def threads_at(i):
        return {
            "totalCount": 6,
            "nodes": [{"id": "id" + str(i), "isResolved": i < 5}],
            "pageInfo": {"hasNextPage": i < 5, "endCursor": f"thread-{i + 1}"},
        }
