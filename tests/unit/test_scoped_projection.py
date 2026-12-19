"""Grouped facts suffice even when no checkout objects are available."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from aos.plugins.scoped import policy, review_history
from aos.plugins.scoped.projection import project
from aos.plugins.scoped.scheduler import schedule

HEAD = "a" * 40
BASE = "b" * 40


def comment(number, body, **extra):
    return dict(
        id=number,
        author="shared",
        url=f"link/{number}",
        body=body,
        updated=f"1970-01-01T00:00:0{number}Z",
        **extra,
    )


def row(**fields):
    return {
        "pr": 8,
        "head": HEAD,
        "base": BASE,
        "target": "main",
        "author": "shared",
        "draft": False,
        "conflict": False,
        "updated": 90,
        "body": "",
        "paths": ["src/x"],
        "labels": [],
        "comments": [],
        "reviews": [],
        "tests": "passed",
        "complete": True,
    } | fields


def verdict(result):
    return (
        f"<!-- aos v2 action=verdict head={HEAD} base={BASE} agent=reader "
        f"skill=pr-reviewer kind=regular phase=peer scope=full result={result} -->"
    )


class Projection(unittest.TestCase):
    def setUp(self):
        self.api = SimpleNamespace(
            client=SimpleNamespace(root=None),
            repository=SimpleNamespace(name="org/app"),
            issue=lambda n: SimpleNamespace(labels=["security"] if n == 6 else []),
        )
        for module, name, result in (
            (review_history, "commits", None),
            (policy, "_have", False),
            (policy, "trusted", {}),
        ):
            self.enterContext(patch.object(module, name, return_value=result))

    def test_grouped_review_and_linked_policy(self):
        result = project(
            self.api,
            row(
                body="<!-- scoped-issues:v1 -->\nRefs #6\nCloses #4\n<!-- /scoped-issues -->",
                comments=[
                    comment(1, f"<!-- aos v2 action=ready head={BASE} -->"),
                    comment(
                        2,
                        f"<!-- scoped-claim:v1 {'a' * 32} -->\nClaiming implementation work as dev.\n\n– From dev.",
                    ),
                    comment(3, f"<!-- aos v2 action=ready head={HEAD} -->"),
                    comment(5, "unrelated"),
                ],
                reviews=[comment(4, verdict("approved"), head=HEAD, state="APPROVED")],
            ),
        )
        self.assertEqual(result, json.loads(json.dumps(result)))
        self.assertEqual(result["issues"], [4, 6])
        self.assertEqual(result["owner"], "dev")
        self.assertEqual(result["ready_at"], 1)
        self.assertEqual(result["progress_at"], 4)
        self.assertEqual(result["approved"]["regular"], ["reader"])
        self.assertEqual(result["openings"], {"security": 1})
        scheduled = schedule([result], [], now=10)[0]
        self.assertIn("--cold", scheduled["attention"][0]["next"])

    def test_partial_history_keeps_known_blockers(self):
        result = project(
            self.api,
            row(
                comments=[comment(2, verdict("blocked"))],
                complete=False,
                tests="failed",
            ),
        )
        self.assertFalse(result["signoff"])
        self.assertFalse(result["complete"])
        self.assertEqual(result["findings"], ["link/2"])
        self.assertEqual(result["tests"], "failed")
        self.assertIsNone(result["owner"])

    def test_current_provider_failure_survives_green_rollup(self):
        for head, expected in [(HEAD, "failed"), (BASE, "passed")]:
            report = (
                f"<!-- @aos action=test head={head} provider=runner repo=org/app pr=8 "
                "suite=unit run=1 attempt=1 result=failed started=1970-01-01T00:00:00Z v=2 -->"
            )
            result = project(self.api, row(comments=[comment(1, report)]))
            self.assertEqual(result["tests"], expected)

    def test_only_complete_approval_enters_landing_queue(self):
        for complete, position in [(False, None), (True, 1)]:
            with self.subTest(complete=complete):
                result = project(
                    self.api,
                    row(comments=[comment(1, verdict("approved"))], complete=complete),
                )
                self.assertEqual(result["signoff"], complete)
                self.assertEqual(
                    schedule([result], [], now=100)[0]["position"], position
                )
