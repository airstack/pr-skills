import unittest

from aos.core import topics
from aos.core.store import Failure
from tests import test_workflow


class BoardTopics(unittest.TestCase):
    def test_selection(self):
        project = {"board": "main", "boards": {"main": {}, "web": {}}}
        self.assertEqual(topics.board_for(project, "pr:5"), "main")
        for board in project["boards"].values():
            board["repo"] = "Acme/App"
        self.assertEqual(topics.board_for(project, "issue:acme/app#5"), "main")
        project["boards"]["api"] = {"repo": "acme/api"}
        project["board"] = "api"
        with self.assertRaises(Failure) as caught:
            topics.board_for(project, "pr:acme/app#5")
        self.assertEqual(caught.exception.code, "AMBIGUOUS")
        self.assertEqual(caught.exception.details["choices"], ["--board main", "--board web"])

    def workflow(self):
        workflow = test_workflow.Workflow()
        self.addCleanup(workflow.doCleanups)
        workflow.setUp()
        workflow.start()
        boards = workflow.host.layers["project"]["boards"]
        boards["main"]["repo"] = "acme/app"
        boards["api"] = {"repo": "acme/api"}
        return workflow

    def test_link_issues_uses_explicit_board(self):
        workflow = self.workflow()
        workflow.call("pr", "link-issues", "5", "7", "8", "--board", "api")
        self.assertEqual(
            [tuple(row) for row in workflow.db.execute("SELECT pr, issue FROM issue_links ORDER BY issue")],
            [("pr:acme/api#5", "issue:acme/api#7"), ("pr:acme/api#5", "issue:acme/api#8")],
        )

    def test_mixed_assignment_names_repositories(self):
        workflow = self.workflow()
        error = workflow.failure(
            "board", "assign", "pr:acme/api#5", "issue:acme/app#7", "--role", "owner"
        )
        self.assertEqual(error.code, "USAGE")
        for text in ("acme/api", "acme/app", "--board"):
            self.assertIn(text, error.details["message"])
        self.assertNotIn("board:api", error.details["message"])

    def test_routing(self):
        workflow = self.workflow()
        api = "pr:acme/api#5"
        for args in [
            ("pr", "merge", api),
            ("board", "hold", api),
            ("board", "assign", api, "--role", "owner"),
            ("inbox", "follow", "issue:acme/api#5", "--until", "closed"),
        ]:
            error = workflow.failure(*args, "--board", "main")
            self.assertEqual(error.code, "USAGE")
            self.assertIn("board:api", error.details["message"])
        error = workflow.failure("pr", "merge", "5")
        self.assertEqual(error.code, "AMBIGUOUS")
        self.assertIn(api, error.details["choices"])
        workflow.call("seat", "start", "owner", "--board", "api", actor=3)
        workflow.call("board", "pause", "board:api")
        for args in [("merge", api), ("merge", "5", "--board", "api"), ("ready", api)]:
            self.assertEqual(workflow.failure("pr", *args, actor=3).code, "PAUSED")
        workflow.call("pr", "ready", "pr:acme/app#7", actor=1)
