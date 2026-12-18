"""Grouped open-PR observation: batching, pagination, fallbacks and disclosure."""

import unittest
from pathlib import Path

from aos.forge import monitor
from aos.forge.github import GitHub
from aos.forge.transport import Client

HEAD = "a" * 40
BASE = "b" * 40


def conn(nodes, more=False):
    return {"nodes": nodes, "pageInfo": {"hasNextPage": more}}


def comment(ident=1, body="hi"):
    return {
        "databaseId": ident,
        "author": {"login": "ann"},
        "url": f"https://h/c/{ident}",
        "body": body,
        "updatedAt": "2026-12-18T10:00:00Z",
    }


def review(ident=2):
    return {
        "databaseId": ident,
        "author": {"login": "bob"},
        "url": f"https://h/r/{ident}",
        "body": None,
        "submittedAt": "2026-12-18T11:00:00Z",
        "state": "APPROVED",
        "commit": {"oid": HEAD},
    }


def node(number=1, **over):
    row = {
        "number": number,
        "url": f"https://h/pull/{number}",
        "title": "T",
        "body": None,
        "isDraft": False,
        "updatedAt": "2026-12-18T12:00:00Z",
        "mergeable": "MERGEABLE",
        "headRefName": "topic",
        "headRefOid": HEAD,
        "baseRefName": "main",
        "baseRefOid": BASE,
        "changedFiles": 1,
        "author": {"login": "ann"},
        "labels": conn([{"name": "x"}]),
        "comments": conn([comment()]),
        "reviews": conn([review()]),
        "files": conn([{"path": "a.py", "changeType": "MODIFIED"}]),
        "commits": {
            "nodes": [
                {"commit": {"oid": HEAD, "statusCheckRollup": {"state": "SUCCESS"}}}
            ]
        },
    }
    row.update(over)
    return row


def page(nodes, more=False, cursor="c1"):
    return {
        "data": {
            "repository": {
                "pullRequests": {
                    "pageInfo": {"hasNextPage": more, "endCursor": cursor},
                    "nodes": nodes,
                }
            }
        }
    }


class Monitor(unittest.TestCase):
    def make(self, graphql, rest=None):
        """graphql: list of replies in order. rest: {endpoint prefix: reply}."""
        self.graphql = list(graphql)
        self.rest = rest or {}
        self.calls = []

        def send(method, endpoint, data, headers):
            self.calls.append((method, endpoint, data))
            if endpoint == "graphql":
                reply = self.graphql.pop(0)
            else:
                reply = next(v for k, v in self.rest.items() if endpoint.startswith(k))
            if isinstance(reply, Exception):
                raise reply
            return reply

        self.client = Client(
            Path("."), "github.com", "o/r", purpose="monitor", transport=send
        )
        return GitHub(self.client)

    def test_row_shape_and_one_request(self):
        rows = monitor.observe(self.make([page([node(7)], more=False)]))
        self.assertTrue(rows.complete)
        (row,) = rows.items
        self.assertEqual(
            list(row),
            [
                "pr", "head", "base", "target", "branch", "title", "draft", "body",
                "labels", "author", "url", "updated", "conflict", "paths",
                "comments", "reviews", "tests", "complete",
            ],
        )  # fmt: skip
        self.assertEqual(
            (row["pr"], row["head"], row["base"], row["target"], row["branch"]),
            (7, HEAD, BASE, "main", "topic"),
        )
        self.assertEqual(row["body"], "")
        self.assertEqual(row["updated"], 1797595200)
        self.assertEqual(row["labels"], ["x"])
        self.assertEqual(row["paths"], ["a.py"])
        self.assertEqual(
            row["comments"][0],
            {
                "id": 1,
                "author": "ann",
                "url": "https://h/c/1",
                "body": "hi",
                "updated": "2026-12-18T10:00:00Z",
                "created": None,
            },
        )
        self.assertEqual(row["reviews"][0]["head"], HEAD)
        self.assertEqual(row["reviews"][0]["state"], "APPROVED")
        self.assertEqual(row["reviews"][0]["body"], "")
        self.assertEqual(
            (row["tests"], row["conflict"], row["complete"]), ("passed", False, True)
        )
        self.assertEqual(self.client.counts, {("monitor", "monitor"): 1})
        variables = self.calls[0][2]["variables"]
        self.assertEqual(
            variables, {"owner": "o", "name": "r", "size": 10, "after": None}
        )
        self.assertTrue(self.calls[0][2]["query"].startswith("query PrBoard"))

    def test_row_matches_fact_fields(self):
        from dataclasses import fields

        from aos.forge.facts import Comment, Review

        (row,) = monitor.observe(self.make([page([node()])])).items
        self.assertEqual(set(row["comments"][0]), {f.name for f in fields(Comment)})
        self.assertEqual(set(row["reviews"][0]), {f.name for f in fields(Review)})

    def test_pagination_dedupes_and_uses_cursor(self):
        api = self.make(
            [
                page([node(1), node(2)], more=True, cursor="c1"),
                page([node(2), node(3)], more=False, cursor="c2"),
            ]
        )
        rows = monitor.observe(api)
        self.assertTrue(rows.complete)
        self.assertEqual([r["pr"] for r in rows.items], [1, 2, 3])
        self.assertEqual(self.calls[1][2]["variables"]["after"], "c1")

    def test_page_limit_and_stuck_cursor_are_incomplete(self):
        api = self.make([page([node(1)], more=True)] * 2)
        rows = monitor.observe(api, pages=1)
        self.assertFalse(rows.complete)
        self.assertEqual(len(rows.items), 1)
        api = self.make([page([node(1)], more=True), page([node(2)], more=True)])
        self.assertFalse(monitor.observe(api).complete)  # same cursor twice

    def test_failed_page_retries_single_then_stops(self):
        err = TimeoutError()
        api = self.make(
            [
                page([node(1)], more=True),
                err,
                page([node(2)], more=True, cursor="c2"),
                err,
                err,
            ]
        )
        rows = monitor.observe(api)
        self.assertFalse(rows.complete)
        self.assertEqual([r["pr"] for r in rows.items], [1, 2])
        sizes = [c[2]["variables"]["size"] for c in self.calls]
        self.assertEqual(sizes, [10, 10, 1, 10, 1])

    def test_malformed_row_is_dropped_and_disclosed(self):
        bad = node(2)
        del bad["headRefOid"]
        rows = monitor.observe(self.make([page([node(1), bad, None])]))
        self.assertFalse(rows.complete)
        self.assertEqual([r["pr"] for r in rows.items], [1])

    def test_graphql_errors_are_an_incomplete_empty_result(self):
        rows = monitor.observe(self.make([{"errors": [{"message": "x"}]}] * 2))
        self.assertEqual((rows.items, rows.complete), ((), False))

    def test_tests_states(self):
        def tests(commits):
            api = self.make([page([node(commits=commits)])])
            return monitor.observe(api).items[0]["tests"]

        def one(oid, rollup):
            return {"nodes": [{"commit": {"oid": oid, "statusCheckRollup": rollup}}]}

        self.assertEqual(tests(one(HEAD, {"state": "FAILURE"})), "failed")
        self.assertEqual(tests(one(HEAD, {"state": "ERROR"})), "failed")
        self.assertEqual(tests(one(HEAD, {"state": "PENDING"})), "pending")
        self.assertEqual(tests(one(HEAD, {"state": "EXPECTED"})), "pending")
        self.assertEqual(tests(one(HEAD, None)), "missing")
        self.assertEqual(tests(one(HEAD, {"state": "NEW"})), "unknown")
        self.assertEqual(tests(one("c" * 40, {"state": "SUCCESS"})), "unknown")
        self.assertEqual(tests({"nodes": []}), "unknown")

    def test_conflict_and_unknown_mergeability(self):
        api = self.make(
            [page([node(1, mergeable="CONFLICTING"), node(2, mergeable="UNKNOWN")])]
        )
        one, two = monitor.observe(api).items
        self.assertEqual((one["conflict"], one["complete"]), (True, True))
        self.assertEqual((two["conflict"], two["complete"]), (False, False))

    def test_truncated_lists_fall_back_to_rest(self):
        rest = {
            "repos/o/r/issues/1/comments": [
                {
                    "id": 9,
                    "user": {"login": "z"},
                    "html_url": "u",
                    "body": "b",
                    "updated_at": "t",
                }
            ],
            "repos/o/r/pulls/1/reviews": [
                {
                    "id": 8,
                    "user": None,
                    "html_url": "u",
                    "body": None,
                    "submitted_at": "t",
                    "commit_id": HEAD,
                    "state": "COMMENTED",
                }
            ],
            "repos/o/r/issues/1/labels": [{"name": "p"}, {"name": "q"}],
        }
        api = self.make(
            [
                page(
                    [
                        node(
                            1,
                            comments=conn([comment()], more=True),
                            reviews=conn([review()], more=True),
                            labels=conn([{"name": "x"}], more=True),
                        )
                    ]
                )
            ],
            rest,
        )
        (row,) = monitor.observe(api).items
        self.assertTrue(row["complete"])
        self.assertEqual([c["id"] for c in row["comments"]], [9])
        self.assertEqual(row["reviews"][0]["author"], None)
        self.assertEqual(row["reviews"][0]["state"], "COMMENTED")
        self.assertEqual(row["labels"], ["p", "q"])
        self.assertEqual(self.client.counts["monitor", "comments"], 1)

    def test_failed_fallback_discloses_and_drops_partial_list(self):
        api = self.make(
            [page([node(1, comments=conn([comment()], more=True))])],
            {"repos/o/r/issues/1/comments": TimeoutError()},
        )
        (row,) = monitor.observe(api).items
        self.assertFalse(row["complete"])
        self.assertEqual(row["comments"], [])
        self.assertTrue(row["reviews"])

    def test_bad_comment_node_uses_rest(self):
        bad = comment()
        bad["databaseId"] = None
        api = self.make(
            [page([node(1, comments=conn([bad]))])],
            {"repos/o/r/issues/1/comments": []},
        )
        (row,) = monitor.observe(api).items
        self.assertEqual((row["comments"], row["complete"]), ([], True))

    def test_rename_reads_previous_path_from_rest(self):
        files = conn([{"path": "docs/a", "changeType": "RENAMED"}])
        rest = {
            "repos/o/r/pulls/1/files": [
                {"filename": "docs/a", "previous_filename": "auth/a"}
            ]
        }
        api = self.make([page([node(1, files=files)])], rest)
        (row,) = monitor.observe(api).items
        self.assertEqual(row["paths"], ["docs/a", "auth/a"])
        self.assertTrue(row["complete"])

    def test_rename_without_rest_keeps_new_path_and_discloses(self):
        files = conn([{"path": "docs/a", "changeType": "RENAMED"}])
        api = self.make(
            [page([node(1, files=files)])], {"repos/o/r/pulls/1/files": TimeoutError()}
        )
        (row,) = monitor.observe(api).items
        self.assertEqual(row["paths"], ["docs/a"])
        self.assertFalse(row["complete"])

    def test_path_count_mismatch_is_incomplete(self):
        # GitHub lists at most 3000 files, so fewer paths than changedFiles is partial.
        api = self.make([page([node(1, changedFiles=3500)])])
        (row,) = monitor.observe(api).items
        self.assertFalse(row["complete"])
        self.assertEqual(row["paths"], ["a.py"])

    def test_empty_repository(self):
        rows = monitor.observe(self.make([page([])]))
        self.assertEqual((rows.items, rows.complete), ((), True))


if __name__ == "__main__":
    unittest.main()
