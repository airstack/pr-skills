"""Exercise the entire classified review path through the bundled operation API."""

import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path

from aos.core.api import Caller
from aos.sdk import connect

HEAD = "a" * 40
BASE = "b" * 40
PACKAGE = "c" * 64
COLD = "d" * 64


class ReviewLanding(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.operator = stack.enter_context(connect(root))

        def bind(parent, name, role, identity=None):
            result = parent.call(
                "seat.bind",
                {
                    "seat": name,
                    "role": role,
                    "execution": "e-" + name,
                    "identity": identity or name,
                    "parent": None if parent is self.operator else parent.caller.seat,
                },
            )
            self.assertEqual(result.code, "committed", result)
            return stack.enter_context(connect(root, Caller(name, "e-" + name)))

        self.root = bind(self.operator, "d", "director")
        self.owner = bind(self.root, "o", "owner")
        self.merger = bind(self.root, "m", "merger")
        bind(self.owner, "author", "implementer")
        self.readers = {
            sid: bind(self.owner, sid, "reviewer")
            for sid in ("first", "second", "cold", "fresh")
        }
        bind(self.owner, "alias", "reviewer", "first")
        self.evidence = {
            "head": HEAD,
            "base": BASE,
            "policy": "e" * 64,
            "changed": 2,
            "files": [
                {"path": "notes.md", "changes": 3},
                {"path": "renamed.py", "changes": 2, "previous": "auth/access.py"},
            ],
            "issues": [42],
            "depth": ["STANDARD  2 reads"],
            "findings_only": ["security"],
        }
        self.ruling = {
            "pr": 7,
            "owner": "o",
            "evidence": self.evidence,
            "level": "docs",
            "reads": 0,
            "cold": 0,
        }
        approved = self.root.call("review.classify", self.ruling)
        self.assertEqual(approved.code, "committed", approved)
        self.assertEqual(
            [approved.data[k] for k in ("level", "reads", "cold", "restricted")],
            ["security", 2, 1, True],
        )
        self.plan = {
            "pr": 7,
            "head": HEAD,
            "implementer": "author",
            "classification": approved.data["classification"],
            "readers": ["first", "second"],
            "cold": ["cold"],
            "package": PACKAGE,
            "package_base": BASE,
            "cold_package": COLD,
            "cold_base": BASE,
        }

    def create(self):
        result = self.owner.call("review.plan", self.plan)
        self.assertEqual(result.code, "committed", result)
        self.scope = {"pr": 7, "head": HEAD, "plan": result.data["plan"]}
        self.check = {**self.scope, "evidence": self.evidence}

    def attest(self, sid, **changes):
        return self.readers[sid].call(
            "review.attest",
            {
                **self.scope,
                "verdict": "approved",
                "package": COLD if sid == "cold" else PACKAGE,
                **changes,
            },
        )

    def test_multi_reader_wakes_stable_then_grant_rechecks(self):
        self.create()
        wait = self.owner.store.wait
        second = wait("seat/second")
        self.assertIsNone(wait("seat/cold"))
        self.assertEqual(self.attest("cold").code, "review.out_of_turn")
        self.assertEqual(self.attest("first", edited=True).code, "review.findings_only")
        self.assertEqual(self.attest("first").code, "committed")
        self.assertEqual(self.attest("first").code, "unchanged")
        self.assertIsNone(wait("seat/first"))
        self.assertEqual(wait("seat/second"), second)
        self.assertEqual(self.attest("second", verdict="nonblocking").code, "committed")
        self.assertIsNotNone(wait("seat/cold"))
        self.assertIsNone(wait("seat/o"))
        self.assertEqual(
            self.attest("cold", package=PACKAGE).code, "review.wrong_package"
        )
        self.assertEqual(self.attest("cold").data["status"], "nonblocking")
        self.assertEqual(wait("seat/o").signal.reason, "review.attested")
        self.assertEqual(
            self.owner.call("review.verify", self.check).data["received"], 2
        )
        self.assertEqual(
            self.owner.call("landing.enqueue", {**self.check, "issue": 42}).code,
            "committed",
        )
        claim = {**self.check, "merger": "m", "execution": "e-m"}
        self.assertEqual(self.root.call("landing.claim", claim).code, "committed")
        attempt = {**self.check, "generation": 1}
        changed = {**attempt, "evidence": {**self.evidence, "policy": "f" * 64}}
        self.assertEqual(
            self.merger.call("landing.begin", changed).code, "review.stale_inputs"
        )
        hold = {"action": "merge", "issue": 42, "token": "incident"}
        self.operator.call("control.hold", hold)
        self.assertEqual(self.merger.call("landing.begin", attempt).code, "issue_held")
        self.operator.call("control.release", hold)
        self.assertEqual(self.merger.call("landing.begin", attempt).code, "committed")
        self.assertEqual(self.merger.call("landing.begin", attempt).outcome, "unknown")

    def test_retired_second_author_cannot_review_via_an_alias(self):
        extra = {
            "seat": "other",
            "role": "implementer",
            "execution": "e-other",
            "identity": "first",
            "parent": "o",
            "pr": 7,
        }
        self.assertEqual(self.owner.call("seat.bind", extra).code, "committed")
        self.assertEqual(
            self.owner.call(
                "seat.retire", {"seat": "other", "execution": "e-other"}
            ).code,
            "committed",
        )
        self.assertEqual(
            self.owner.call("review.plan", self.plan).code,
            "review.independent_reader_required",
        )

    def test_ruling_revision_and_fresh_cold_reader(self):
        invalid = {**self.plan, "readers": ["first", "alias"]}
        self.assertEqual(
            self.owner.call("review.plan", invalid).code,
            "review.independent_reader_required",
        )
        self.assertEqual(
            self.owner.call("review.plan", {**self.plan, "cold": []}).code,
            "review.insufficient_readers",
        )
        self.create()
        self.assertEqual(self.attest("first").code, "committed")
        cosmetic = {
            **self.evidence,
            "files": self.evidence["files"][::-1],
            "depth": ["standard 2 reads "],
        }
        self.assertEqual(
            self.root.call(
                "review.classify", {**self.ruling, "evidence": cosmetic}
            ).code,
            "unchanged",
        )
        update = {
            **self.ruling,
            "previous": self.plan["classification"],
            "evidence": {**self.evidence, "priority": "p1"},
        }
        changed = self.root.call("review.classify", update)
        self.assertEqual(changed.code, "committed")
        self.assertIsNone(self.owner.store.wait("seat/second"))
        self.assertEqual(self.attest("second").code, "review.stale_plan")
        self.plan.update(
            previous=self.scope["plan"], classification=changed.data["classification"]
        )
        invalid = {**self.plan, "readers": ["second", "fresh"], "cold": ["alias"]}
        self.assertEqual(
            self.owner.call("review.plan", invalid).code,
            "review.fresh_cold_reader_required",
        )
        old = self.scope["plan"]
        self.create()
        self.assertEqual(self.attest("first", plan=old).code, "review.stale_plan")
        self.assertEqual(
            self.attest("first", verdict="blocked").code, "review.finding_required"
        )
        self.attest("first", verdict="blocked", findings=["f1"])
        self.assertEqual(self.attest("second").data["status"], "blocked")
        self.assertIsNone(self.owner.store.wait("seat/cold"))
        self.assertEqual(
            self.owner.call(
                "review.plan",
                {
                    **self.plan,
                    "previous": self.scope["plan"],
                    "readers": ["second", "fresh"],
                },
            ).code,
            "review.unresolved_blocker",
        )


class FakeForge:
    repo = "example/project"
    target = "main"
    default = "main"
    repository_id = "node"

    def base(self):
        return {
            "ref": self.target,
            "sha": BASE,
            "repo": {
                "full_name": self.repo,
                "node_id": self.repository_id,
                "default_branch": self.default,
            },
        }

    def __init__(self):
        self.reads = 0
        self.move = False
        self.short = False

    def api(self, path):
        from base64 import b64encode

        if "/git/ref/heads/" in path:
            branch = path.split("/git/ref/heads/")[1]
            return {"ref": f"refs/heads/{branch}", "object": {"sha": BASE}}
        if "/contents/" in path:
            import json

            values = {"AOS_REVIEW_FINDINGS_ONLY": "security"}
            if getattr(self, "allowed", None):
                values["AOS_BASE_BRANCH"] = self.allowed
            raw = (
                json.dumps({"managed": {"environment": values}}).encode()
                if "config.jsonc" in path
                else b"compiled policy"
            )
            return {
                "type": "file",
                "encoding": "base64",
                "content": b64encode(raw).decode(),
                "size": len(raw),
            }
        if "/compare/" in path:
            return {"merge_base_commit": {"sha": BASE}}
        if "/files?" in path:
            start = 100 * (int(path.split("page=")[-1]) - 1)
            end = 100 if self.short else 101
            return [
                {"filename": f"file{n}.md", "changes": 1}
                for n in range(start, min(start + 100, end))
            ]
        if path.endswith("/issues/42"):
            return {"number": 42, "labels": [{"name": "P0"}]}
        if path.endswith("/pulls/7"):
            self.reads += 1
            head = "0" * 40 if self.move and self.reads > 1 else HEAD
            return {
                "number": 7,
                "state": "open",
                "labels": [],
                "changed_files": 101,
                "head": {"sha": head},
                "base": self.base(),
                "body": "Review depth: 2 reads\nOther detail",
            }
        raise AssertionError(path)


class GithubEvidence(unittest.TestCase):
    def test_changed_head_or_short_page_never_supplies_evidence(self):
        from aos.core.api import Refused, encode
        from aos.plugins.rounds.github import observe

        result = observe(FakeForge(), 7, [42], HEAD)
        self.assertTrue(result.urgent)
        self.assertEqual(result.depth, ("2 reads",))
        self.assertEqual(result.changed, 101)
        self.assertNotIn(b"file42", encode(result))
        for flag, reason in [
            ("move", "review.observation_changed"),
            ("short", "review.incomplete_files"),
        ]:
            forge = FakeForge()
            setattr(forge, flag, True)
            with self.assertRaisesRegex(Refused, reason):
                observe(forge, 7, [42], HEAD)


def connection(*nodes):
    return {"totalCount": len(nodes), "nodes": list(nodes)}


class MergeForge(FakeForge):
    failure = False
    closed = False
    put_count = 0
    graphql_reads = 0

    def page(self, payload):
        from copy import deepcopy

        self.graphql_reads += 1
        row = deepcopy(self.row)
        row.update(id="PR7", updatedAt="2026-12-12T12:00:00Z")
        fields = (
            "comments",
            "reviews",
            "reviewThreads",
            "commits",
            "closingIssuesReferences",
            "contexts",
        )
        variables = payload["variables"]
        for name in fields:
            parent = (
                row["last"]["nodes"][0]["commit"]["statusCheckRollup"]
                if name == "contexts"
                else row
            )
            if parent is None:
                continue
            if name not in variables:
                parent.pop(name)
                continue
            assert f"{name}(first:100,after:${name})" in payload["query"]
            page = parent[name]
            token = variables[name]
            start = int(token.removeprefix(name + "-")) if token else 0
            nodes = page["nodes"][start : start + 100]
            for i, node in enumerate(nodes, start):
                if name != "commits":
                    node.setdefault("id", f"{name}-{i}")
            end = start + len(nodes)
            page.update(
                nodes=nodes,
                pageInfo={
                    "hasNextPage": end < page["totalCount"],
                    "endCursor": f"{name}-{end}" if nodes else None,
                },
            )
        return row

    def api(self, path, body=None, *, method=None):
        if path == f"repos/{self.repo}/git/ref/heads/{self.target}":
            return {
                "ref": f"refs/heads/{self.target}",
                "object": {
                    "sha": getattr(
                        self,
                        "branch_tip",
                        getattr(self, "row", {}).get("baseRefOid", BASE),
                    )
                },
            }
        if method == "PUT":
            assert path == f"repos/{self.repo}/pulls/7/merge"
            assert body == {"sha": HEAD, "merge_method": "merge"}
            self.put_count += 1
            self.closed = True
            if self.failure:
                raise TimeoutError
            return {"merged": True, "sha": "9" * 40}
        if self.closed:
            if path.endswith("/issues/42"):
                return {"state": "closed", "number": 42}
            return {
                "number": 7,
                "head": {"sha": HEAD},
                "merged": True,
                "base": self.base(),
                "state": "closed",
                "merge_commit_sha": "9" * 40,
            }
        if path == "graphql":
            return {
                "data": {
                    "repository": {
                        "nameWithOwner": self.repo,
                        "id": self.repository_id,
                        "defaultBranchRef": {"name": self.default},
                        "pullRequest": self.page(body),
                    }
                }
            }
        return super().api(path)

    def signed(self, plan):
        body = f"<!-- @aos action=signoff skill=pr-owner agent=o head={HEAD} plan={plan} v=2 -->"
        stamp = "2026-12-12T12:00:00Z"
        self.row = {
            "number": 7,
            "state": "OPEN",
            "isDraft": False,
            "headRefOid": HEAD,
            "baseRefOid": BASE,
            "baseRefName": self.target,
            "mergeable": "MERGEABLE",
            "mergeStateStatus": "CLEAN",
            "reviewDecision": "APPROVED",
            "body": "Closes #42",
            "autoMergeRequest": None,
            "closingIssuesReferences": connection(
                {
                    "number": 42,
                    "state": "OPEN",
                    "repository": {"nameWithOwner": self.repo},
                }
            ),
            "comments": connection(
                {
                    "url": "https://github.com/example/project/pull/7#issuecomment-7759777123",
                    "body": body,
                    "createdAt": stamp,
                    "updatedAt": stamp,
                    "author": {"login": "person"},
                }
            ),
            "reviews": connection(),
            "reviewThreads": connection(),
            "commits": connection({"commit": {"oid": HEAD, "message": "Resolve #42"}}),
            "last": {
                "nodes": [
                    {
                        "commit": {
                            "oid": HEAD,
                            "statusCheckRollup": {
                                "state": "SUCCESS",
                                "contexts": connection(
                                    {
                                        "__typename": "CheckRun",
                                        "status": "COMPLETED",
                                        "conclusion": "SUCCESS",
                                    }
                                ),
                            },
                        }
                    }
                ]
            },
        }
        return body


class PublicationFixture(unittest.TestCase):
    prs = (7,)
    terminal = "land"
    forge_type = MergeForge
    lane = None

    def setUp(self):
        import os
        from time import time_ns
        from unittest.mock import patch

        from aos.bundle import registry
        from aos.core import enrollment
        from aos.plugins import decode
        from aos.plugins.rounds.github import observe

        stack = ExitStack()
        self.addCleanup(stack.close)
        base = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(patch.dict(os.environ, AOS_HOST_FILE=str(base / "machine")))
        enrollment.host(create=True)
        directory = base / "git" / "aos"
        directory.parent.mkdir()
        import subprocess

        subprocess.run(["git", "init", "-q", "--bare", directory.parent], check=True)
        self.forge = self.forge_type()
        enrollment.initialize(directory, self.forge.repo, "node", registry(), decode)
        self.operator = operator = stack.enter_context(connect(directory))

        def bind(parent, role, name, **options):
            self.ok(
                parent,
                "seat.bind",
                seat=name,
                identity=name,
                role=role,
                execution="e-" + name,
                parent=None if parent is operator else parent.caller.seat,
                route=name,
                routing_verified=True,
                **options,
            )
            return stack.enter_context(connect(directory, Caller(name, "e-" + name)))

        self.root = bind(operator, "director", "d")
        row = {
            "pr": 7,
            "branch": "feature",
            "head": HEAD,
            "issues": [42],
            "generation": 1,
            "state": "open",
            "signals": {
                "ci": "SUCCESS",
                "mergeable": "MERGEABLE",
                "decision": "APPROVED",
                "signoff": False,
                "discussion": "d",
            },
        }
        self.ok(
            operator,
            "scheduler.sync",
            started_ms=time_ns() // 1_000_000,
            generation=1,
            source="fixture",
            rows=[{**row, "pr": pr} for pr in self.prs],
        )
        supervisor = (
            bind(self.root, "coordinator", "c", lane=self.lane)
            if self.lane
            else self.root
        )
        owner = bind(supervisor, "owner", "o")
        self.ok(
            supervisor,
            "scheduler.reserve",
            owner="o",
            request="req",
            terminal=self.terminal,
            prs=list(self.prs),
        )
        self.ok(supervisor, "scheduler.dispatch", owner="o", request="req")
        bind(owner, "implementer", "i")
        readers = [bind(owner, "reviewer", n) for n in ("r1", "r2", "r3")]
        self.merger = bind(self.root, "merger", "m")
        self.evidence = observe(self.forge, 7, [42], HEAD)
        self.plans = {pr: self.queue(pr, owner, readers) for pr in self.prs}
        self.plan = self.plans[7]
        self.forge.signed(self.plan)

    def queue(self, pr, owner, readers):
        from aos.core.registry import digest

        ruling = self.ok(
            self.root,
            "review.classify",
            pr=pr,
            owner="o",
            evidence=self.evidence,
            level="standard",
            reads=1,
            cold=0,
        )
        plan = self.ok(
            owner,
            "review.plan",
            pr=pr,
            head=HEAD,
            implementer="i",
            readers=["r1", "r2"],
            cold=["r3"],
            classification=ruling["classification"],
            package=PACKAGE,
            cold_package=COLD,
            package_base=BASE,
            cold_base=BASE,
        )
        plan = plan["plan"]
        scope = {"pr": pr, "head": HEAD, "plan": plan}
        for index, reader in enumerate(readers):
            self.ok(
                reader,
                "review.attest",
                **scope,
                package=COLD if index == 2 else PACKAGE,
                verdict="approved",
            )
        self.before_signoff(pr, owner, scope)
        signoff = {
            **scope,
            "login": "person",
            "body": digest(MergeForge().signed(plan)),
            "evidence": self.evidence,
        }
        self.ok(owner, "tag.prepare", **signoff)
        self.ok(owner, "tag.confirm", **signoff, comment=7759777116 + pr)
        self.ok(owner, "landing.enqueue", **scope, evidence=self.evidence, issue=42)

        return plan

    def before_signoff(self, pr, owner, scope):
        pass

    def claim(self, **options):
        scope = {"pr": 7, "head": HEAD, "plan": self.plan}
        self.ok(
            self.root,
            "landing.claim",
            **scope,
            evidence=self.evidence,
            merger="m",
            execution="e-m",
            **options,
        )
        self.ok(
            self.root,
            "thread.clearance",
            pr=7,
            root="d",
            merger="m",
            root_execution="e-d",
            merger_execution="e-m",
            basis="pinned",
        )

    def ok(self, actor, op, **payload):
        result = actor.provider_call(op, payload)
        self.assertEqual(result.exit_code, 0, result)
        return result.data

    def run_merge(self, publish):
        from aos.plugins.landing.publication import merge

        return merge(self.merger, self.forge, 7, HEAD, [42], self.plan, 1, publish)


class BatchPublication(PublicationFixture):
    prs = (7, 8)

    def test_advance_checks_next_scope_and_reconciles_without_second_merger(self):
        offer = self.ok(self.root, "landing.select", limit=2)
        self.assertEqual([r["pr"] for r in offer["batch"]], [7, 8])
        self.claim(limit=2, ticket=offer["ticket"])
        self.assertEqual(self.run_merge(True).code, "merged_pending_reconciliation")
        args = {
            "pr": 7,
            "head": HEAD,
            "generation": 1,
            "merge_sha": "9" * 40,
            "next_pr": 8,
            "target": "main",
            "repository_id": "node",
            "next_head": HEAD,
            "next_plan": self.plans[8],
            "evidence": self.evidence,
        }
        for key, value, code in (
            ("target", "retargeted", "landing.destination_mismatch"),
            ("repository_id", "another", "landing.destination_mismatch"),
            ("merge_sha", "e" * 40, "landing.commit_mismatch"),
        ):
            self.assertEqual(
                self.root.provider_call("landing.advance", {**args, key: value}).code,
                code,
            )
        hold = {"action": "merge", "pr": 8, "token": "incident"}
        self.ok(self.operator, "control.hold", **hold)
        self.assertEqual(
            self.root.provider_call("landing.advance", args).code, "pr_held"
        )
        self.assertEqual(
            self.ok(self.root, "landing.status", pr=7)["phase"], "uncertain"
        )
        self.ok(self.operator, "control.release", **hold)
        self.assertEqual(self.ok(self.root, "landing.advance", **args)["generation"], 2)
        self.assertEqual(
            self.ok(self.merger, "landing.status", pr=8)["phase"], "claimed"
        )
        self.assertEqual(self.ok(self.root, "landing.status", pr=7)["phase"], "landed")
        self.assertEqual(
            self.root.provider_call("landing.advance", args).outcome, "unknown"
        )
        self.assertEqual(self.forge.put_count, 1)


class Publication(PublicationFixture):
    def refresh_queue(self, now):
        import json

        # Offer validity and freshness of underlying PR evidence are independent.
        row = json.loads(self.root.state.read("scheduler/pr/7")[1])
        self.ok(
            self.operator,
            "scheduler.sync",
            source="fixture",
            started_ms=now // 1_000_000,
            generation=2,
            rows=[{**row, "generation": 2}],
        )

    def test_relayed_offer_survives_four_minutes_without_extending_claim(self):
        from time import time_ns
        from unittest.mock import patch

        ticket = self.ok(self.root, "landing.select")["ticket"]
        now = time_ns() + 240_000_000_000
        with patch("aos.core.engine.time_ns", return_value=now):
            self.assertFalse(self.ok(self.operator, "landing.remind")["reminded"])
            self.assertEqual(
                self.root.provider_call("landing.ready", {}).code,
                "scheduler.refresh_required",
            )
            self.refresh_queue(now)
            self.assertEqual(self.ok(self.root, "landing.ready")["ticket"], ticket)
            self.claim(ticket=ticket)
            self.assertEqual(
                self.ok(self.root, "landing.ready")["remaining_ms"], 60_000
            )

    def test_worker_reminds_once_without_selecting_or_granting(self):
        from time import time_ns
        from unittest.mock import patch

        ticket = self.ok(self.root, "landing.select")["ticket"]
        self.assertEqual(
            self.operator.call("landing.remind", {}).code, "provider_required"
        )
        self.assertFalse(self.ok(self.operator, "landing.remind")["reminded"])
        now = time_ns() + 301_000_000_000
        with patch("aos.core.engine.time_ns", return_value=now):
            self.refresh_queue(now)
            self.assertTrue(self.ok(self.operator, "landing.remind")["reminded"])
            self.assertFalse(self.ok(self.operator, "landing.remind")["reminded"])
            self.assertTrue(self.operator.state.pending("landing/offer"))
            self.assertEqual(self.ok(self.root, "landing.ready")["phase"], "reselect")
            self.assertNotEqual(self.ok(self.root, "landing.select")["ticket"], ticket)
            self.assertEqual(
                self.ok(self.root, "landing.status", pr=7)["phase"], "queued"
            )

    def test_renewal_is_idempotent_and_never_reopens_a_merge(self):
        self.claim()
        request = {
            "pr": 7,
            "head": HEAD,
            "generation": 1,
            "plan": self.plan,
            "evidence": self.evidence,
            "after_renewal": 0,
        }
        self.assertEqual(
            self.merger.call("landing.renew", request).code, "provider_required"
        )
        self.assertEqual(
            self.ok(self.merger, "landing.renew", **request)["renewals"], 1
        )
        self.assertEqual(
            self.merger.provider_call("landing.renew", request).code, "unchanged"
        )
        self.assertEqual(self.ok(self.merger, "landing.status", pr=7)["renewals"], 1)
        hold = {"action": "merge", "issue": 42, "token": "later"}
        self.ok(self.operator, "control.hold", **hold)
        self.assertEqual(
            self.merger.provider_call("landing.renew", request).code, "issue_held"
        )
        self.ok(self.operator, "control.release", **hold)
        self.assertEqual(self.run_merge(True).code, "merged_pending_reconciliation")
        self.assertEqual(
            self.merger.provider_call("landing.renew", request).code,
            "landing.reconcile_required",
        )
        self.assertEqual(self.forge.put_count, 1)

    def test_only_pinned_commit_with_complete_clean_evidence(self):
        from aos.core.api import Refused

        self.claim()
        self.assertEqual(self.run_merge(False).code, "read")
        self.assertEqual(self.forge.put_count, 0)
        commit = self.forge.row["commits"]["nodes"][0]["commit"]
        commit["message"] = "fixes: #456"
        with self.assertRaisesRegex(Refused, "closing_intent_mismatch"):
            self.run_merge(True)
        commit["message"] = "Fixes #42"
        self.assertEqual(self.run_merge(True).code, "merged_pending_reconciliation")
        self.assertEqual(self.forge.put_count, 1)
        self.assertEqual(
            self.merger.call("landing.status", {"pr": 7}).data["phase"], "uncertain"
        )

    def test_partial_results_ci_and_modified_signoff_do_not_publish(self):
        from aos.core.api import Refused

        self.claim()
        row = self.forge.row
        row["comments"]["totalCount"] = 2
        with self.assertRaisesRegex(Refused, "incomplete_github_page"):
            self.run_merge(True)
        row["comments"]["totalCount"] = 1
        checks = row["last"]["nodes"][0]["commit"]["statusCheckRollup"]
        checks["state"] = "PENDING"
        with self.assertRaisesRegex(Refused, "ci_required"):
            self.run_merge(True)
        checks["state"] = "SUCCESS"
        row["comments"]["nodes"][0]["body"] += "Changed"
        self.assertEqual(self.run_merge(True).code, "landing.signoff_mismatch")
        self.assertEqual(self.forge.put_count, 0)

    def test_timeout_and_verified_shutdown_reconcile_without_repost(self):
        self.claim()
        self.forge.failure = True
        with self.assertRaisesRegex(OSError, "requires reconciliation"):
            self.run_merge(True)
        self.assertEqual(self.forge.put_count, 1)
        self.assertEqual(
            self.root.call("seat.retire", {"seat": "m", "execution": "e-m"}).code,
            "seat.shutdown_required",
        )
        self.ok(self.root, "seat.retire", seat="m", execution="e-m", evidence="stopped")
        self.assertEqual(
            self.root.provider_call(
                "landing.reconcile",
                {
                    "pr": 7,
                    "head": HEAD,
                    "generation": 1,
                    "outcome": "open",
                    "target": "main",
                    "repository_id": "node",
                },
            ).code,
            "landing.wait_for_expiry",
        )
        self.ok(
            self.root,
            "landing.reconcile",
            pr=7,
            head=HEAD,
            generation=1,
            outcome="merged",
            target="main",
            repository_id="node",
            merge_sha="9" * 40,
        )
        self.assertEqual(
            self.root.call("landing.status", {"pr": 7}).data["phase"], "landed"
        )
        self.assertEqual(self.forge.put_count, 1)

    def test_gate_requires_exact_approval_and_rechecks_on_merge(self):
        from unittest.mock import patch

        from aos.core.api import Refused
        from aos.plugins.landing import validation

        cfg = {"AOS_GATE_RUNNER": "scripts/run-tests"}
        manifest = '{"aos":1,"commands":{"unit":"just test"},"required":["unit"]}'
        args = (self.operator, self.forge, Path("."), 7, HEAD, [42], self.plan)
        with (
            patch("aos.plugins.landing.preflight.policy", return_value=cfg),
            patch("aos.plugins.landing.gates._file", return_value=manifest) as config,
            patch("aos.plugins.landing.gates.execute") as execute,
        ):
            preview = validation.validate(*args, None)
            self.assertEqual(
                preview.data["preview"]["steps"],
                [["scripts/run-tests", "7", HEAD, "just test"]],
            )
            with self.assertRaisesRegex(Refused, "gate_approval_changed"):
                validation.validate(*args, "invalid")
            execute.assert_not_called()
            self.assertEqual(
                validation.validate(*args, preview.data["gate_key"]).code, "committed"
            )
            execute.assert_called_once()
            self.claim()
            self.assertEqual(self.run_merge(False).code, "read")
            config.return_value = manifest.replace("just test", "just expensive")
            self.assertEqual(
                self.run_merge(True).code, "landing.local_gate_evidence_required"
            )
            self.assertEqual(self.forge.put_count, 0)

    def test_resolved_history_needs_proof_and_operator_approval(self):
        from aos.core.api import Refused
        from aos.plugins.landing import validation

        comments = self.forge.row["comments"]

        def add(user, action, extra=""):
            index = len(comments["nodes"])
            stamp = f"2026-12-12T11:00:0{index}Z"
            role = "pr-owner" if user == "o" else "pr-reviewer"
            comments["nodes"].append(
                {
                    "url": f"https://github.com/example/project/pull/7#issuecomment-{index}",
                    "createdAt": stamp,
                    "updatedAt": stamp,
                    "author": {"login": "person"},
                    "body": f"<!-- @aos action={action} skill={role} agent={user} v=2{extra} -->",
                }
            )
            comments["totalCount"] += 1

        add("r1", "hold")
        add("r1", "hold-clear")
        add("r2", "finding")
        args = (self.operator, self.forge, Path("."), 7, HEAD, [42], self.plan)
        with self.assertRaisesRegex(Refused, "verify_public_hold_or_finding"):
            validation.validate(*args, None)
        add("o", "finding-ack", " ids=3")
        preview = validation.validate(*args, None)
        self.assertEqual(len(preview.data["preview"]["resolutions"]), 4)
        self.assertEqual(
            validation.validate(*args, preview.data["gate_key"]).code, "committed"
        )
        self.claim()
        self.assertEqual(self.run_merge(False).code, "read")
        comments["nodes"][2]["author"]["login"] = "someone-else"
        with self.assertRaisesRegex(Refused, "unverified_release"):
            self.run_merge(True)
        self.assertEqual(self.forge.put_count, 0)


class LocalGate(unittest.TestCase):
    def test_base_owned_runner_requires_clean_bytes_and_green_trailer(self):
        from types import SimpleNamespace
        from unittest.mock import patch

        from aos.core.api import Refused
        from aos.plugins.landing.gates import execute

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / ".git").mkdir()
            file = root / "gates"
            file.write_bytes(b"script")
            job = {"base": BASE, "steps": [["gates", "7", HEAD, "just test"]]}

            def git(root, cmd, *args):
                return {
                    "rev-parse": BASE.encode(),
                    "status": b"",
                    "ls-tree": b"100755 blob sha",
                    "show": b"script",
                }[cmd]

            def completed(args, *, stdout, **kwargs):
                self.assertEqual(args, [str(file), "7", HEAD, "just test"])
                stdout.write(b"RESULT: FAILED\n")
                return SimpleNamespace(returncode=0)

            with (
                patch("aos.plugins.landing.gates._git", side_effect=git),
                patch(
                    "aos.plugins.landing.gates.subprocess.run", side_effect=completed
                ) as run,
            ):
                with self.assertRaisesRegex(Refused, "gate_not_green"):
                    execute(root, job)
                file.write_bytes(b"changed")
                with self.assertRaisesRegex(Refused, "gate_checkout_changed"):
                    execute(root, job)
                run.assert_called_once()
