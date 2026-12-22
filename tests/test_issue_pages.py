import unittest
from types import SimpleNamespace
from unittest.mock import patch

from aos.adapters.github import Github, APIError
from aos.core.actions import Action
from aos.core.store import Failure
from aos.plugins.workflow import render_issues


class Pages(unittest.TestCase):
    def scan(self, count, *, fail=None, change=0, identity=7, budget=999999):
        pages = []

        def client(path, method=None, data=None, timeout=None):
            self.assertEqual((path, method), ("graphql", "POST"))
            self.assertEqual(data["variables"], dict(owner="acme", name="api",
                                                    after=str(len(pages)) if pages else None))
            start = len(pages) * 100
            pages.append(start)
            if len(pages) == fail:
                raise APIError()
            nodes = [dict(number=n, title="x", labels=dict(nodes=[dict(name="bug")]))
                     for n in range(start+1, min(start+100, count)+1)]
            info = dict(hasNextPage=start+100<count, endCursor=str(len(pages)))
            issues = dict(nodes=nodes, totalCount=count+(change if start else 0), pageInfo=info)
            return dict(data=dict(repository=dict(databaseId=identity, issues=issues)))

        a = Action("issue list", "github", "api", "board:api", "acme/api", 7, "", dict(budget=budget), echo="none")
        result = Github(None, client=client).read(a)
        return (render_issues(SimpleNamespace(structured=True), result),
                render_issues(SimpleNamespace(structured=False), result))

    def test_complete_board(self):
        data, text = self.scan(137)
        self.assertEqual(data["listed"], 137)
        self.assertTrue(data["complete"])
        self.assertNotIn("next", data)
        self.assertIn("acme/api · board:api · 137 of 137", text)
        self.assertIn("#137 · x · bug", text)

    def test_partial(self):
        data, text = self.scan(1342)
        self.assertEqual(data["listed"], 1000)
        self.assertFalse(data["complete"])
        self.assertIn("stopped at 10 pages", text)
        self.assertIn("gh issue list --repo acme/api --state open --limit 1342", text)
        data, text = self.scan(400, fail=4)
        self.assertEqual(data["listed"], 300)
        self.assertIn("partial · GitHub error on page 4", text)
        self.assertIn("GitHub error on page 4 · issues changed during the read",
                      self.scan(400, fail=4, change=1)[1])
        self.assertIn("137→139 open issues · partial", self.scan(137, change=2)[1])
        self.assertIn("read budget", self.scan(137, budget=50)[1])

    def test_deadline(self):
        with patch("aos.adapters.github.time.monotonic", side_effect=[0, 1, 46]):
            data, text = self.scan(137)
        self.assertEqual(data["listed"], 100)
        self.assertIn("partial · deadline", text)

    def test_identity(self):
        with self.assertRaises(Failure) as error:
            self.scan(137, identity=8)
        self.assertEqual(error.exception.code, "CONFLICT")
