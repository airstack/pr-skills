"""All read paths use local, deterministic Git and GitHub evidence."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from click.testing import CliRunner

from aos.bundle import registry
from aos.core.api import Refused
from aos.core.context import Workspace
from aos.plugins import decode
from aos.plugins.project.commands import pr
from aos.plugins.project.github import collisions, stack
from aos.plugins.project.package import package
from aos.plugins.rounds.github import package as verify_package
from aos.plugins.scheduler.github import synchronize
from aos.sdk import connect
from tests.integration.test_scheduler import HEAD, Forge


class Repo:
    repo = "example/project"
    first = HEAD
    second = "b" * 40
    base = "c" * 40
    missing = False
    extra = False
    contains = False

    def api(self, path, body=None):
        if path == "graphql":
            node = {
                "number": 42,
                "state": "OPEN",
                "repository": {"nameWithOwner": self.repo},
            }
            item = {
                "commit": {
                    "oid": self.first,
                    "message": "Fixes #43" if self.extra else "Fixes #42",
                }
            }
            row = {
                "number": 7,
                "state": "OPEN",
                "headRefOid": self.first,
                "body": "Closes #42",
                "closingIssuesReferences": {"totalCount": 1, "nodes": [node]},
                "commits": {"totalCount": 1, "nodes": [item]},
            }
            return {
                "data": {"repository": {"nameWithOwner": self.repo, "pullRequest": row}}
            }
        if "/compare/" in path:
            base = path.split("/compare/")[1].split("...")[0]
            return {
                "base_commit": {"sha": base},
                "merge_base_commit": {"sha": base if self.contains else self.base},
            }
        if "/files?" in path:
            if self.missing:
                return []
            if "/7/" in path:
                return [{"filename": "new", "previous_filename": "old"}]
            return [{"filename": "old"}]
        n = int(path.split("/")[-1])
        remote = {"full_name": self.repo}
        return {
            "number": n,
            "state": "open",
            "draft": False,
            "changed_files": 1,
            "base": {
                "ref": "main" if n == 7 else "one",
                "sha": self.base if n == 7 else self.first,
                "repo": remote,
            },
            "head": {
                "ref": "one" if n == 7 else "two",
                "sha": self.first if n == 7 else self.second,
                "repo": remote,
            },
        }


class Project(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.ws = Workspace(self.root, decode, False, registry)
        self.repo = Repo()

    def test_snapshot_summary_and_generation(self):
        actor = self.enterContext(connect(self.root))
        self.assertIsNone(actor.call("project.status", {}).data["open_prs"])
        self.assertEqual(
            actor.call("project.sweep", {}).code, "project.snapshot_required"
        )
        self.assertEqual(synchronize(actor, Forge()).exit_code, 0)
        actor.call("control.hold", {"issue": 42, "token": "stop"})
        before = actor.state.describe()
        with self.ws.authority(readonly=True) as read:
            summary = read.call("project.status", {}).data
            self.assertEqual(summary["open_prs"], 2)
            page = read.call("project.sweep", {"limit": 1}).data
            self.assertTrue(page["more"])
            self.assertEqual(page["rows"][0]["holds"], ["issue/42"])
            second = read.call(
                "project.sweep",
                {"after": page["after"], "generation": page["generation"]},
            ).data
            self.assertEqual([r["pr"] for r in second["rows"]], [8])
            self.assertEqual(
                read.call("project.sweep", {"generation": 50}).code,
                "project.snapshot_changed",
            )
            self.assertEqual(
                read.call("project.pr", {"pr": 7}).data["row"]["signals"]["ci"],
                "PENDING",
            )
        self.assertEqual(actor.state.describe(), before)

    def test_closing_intent_checks_each_commit(self):
        with patch(
            "aos.plugins.project.commands._common.GitHub", return_value=self.repo
        ):
            for extra in (False, True):
                self.repo.extra = extra
                result = CliRunner(env={"AOS_RAW_JSON": "1"}).invoke(
                    pr,
                    ["closing-intent", "7", "--repo", self.repo.repo, "--expect", "42"],
                    obj=self.ws,
                )
                self.assertEqual(
                    result.exit_code, int(extra), (result.output, result.exception)
                )
                self.assertEqual(json.loads(result.output)["ok"], not extra)

    def test_stack_and_renamed_paths(self):
        self.assertEqual(stack(self.repo, [7, 8])["next"], 8)
        self.repo.contains = True
        self.assertIsNone(stack(self.repo, [7, 8])["next"])
        self.assertEqual(
            collisions(self.repo, [7, 8])["collisions"][0]["sample"], ["old"]
        )
        self.repo.missing = True
        with self.assertRaisesRegex(ValueError, "incomplete file list"):
            collisions(self.repo, [7, 8])

    def test_local_package_accepted_by_review_planner(self):
        def git(*args):
            return (
                subprocess.check_output(
                    [
                        "git",
                        "-c",
                        "user.name=Fixture",
                        "-c",
                        "user.email=f@example.invalid",
                        *args,
                    ],
                    cwd=self.root,
                    env={
                        **{
                            k: v
                            for k, v in os.environ.items()
                            if not k.startswith("GIT_")
                        },
                        "GIT_CONFIG_GLOBAL": os.devnull,
                        "GIT_CONFIG_NOSYSTEM": "1",
                    },
                    stderr=subprocess.PIPE,
                )
                .decode()
                .strip()
            )

        git("init", "-q")
        git("commit", "--allow-empty", "-qm", "base")
        self.repo.base = git("rev-parse", "HEAD")
        (self.root / "note.txt").write_text("changed\n")
        git("add", "note.txt")
        git("commit", "-qm", "feature")
        self.repo.first = git("rev-parse", "HEAD")
        info = package(self.repo, self.root, self.root, 7, self.repo.first)
        file = Path(info["file"])
        self.assertEqual(
            verify_package(file, 7, self.repo.first), (info["package"], self.repo.base)
        )
        self.assertIn("+changed", file.read_text())
        with self.assertRaisesRegex(Refused, "project.moved"):
            package(self.repo, self.root, self.root, 7, self.repo.base)
