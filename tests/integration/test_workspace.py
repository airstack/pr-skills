"""Offline artifact placement and guarded Git disposal in a private repository."""

import os
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aos.bundle import registry
from aos.core.api import Caller, Refused
from aos.core.context import Workspace
from aos.core.enrollment import host, initialize
from aos.core.location import location
from aos.plugins import decode
from aos.plugins.workspace.local import Local, git


class Workspaces(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ, {"HOME": str(base), "AOS_HOST_FILE": str(base / "host")}
            )
        )
        self.repo = base / "primary"
        self.repo.mkdir()
        git(self.repo, "init", "-q")
        (self.repo / ".gitignore").write_text("dist/\n")
        self.commit(self.repo)
        host(True)
        root = location(self.repo)
        initialize(root, "org/project", "node", registry(), decode)
        self.ws = Workspace(root, decode, registry=registry, managed=True)
        self.local = Local(self.ws)

    def commit(self, repo):
        git(repo, "add", "-A")
        git(
            repo,
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "file",
        )

    def test_private_shared_scratch_and_authority(self):
        private = Path(self.local.scratch(pr=12)["path"])
        self.assertEqual(private.stat().st_mode & 0o777, 0o700)
        self.assertNotEqual(private, Path(self.local.scratch(issue=12)["path"]))
        with self.assertRaisesRegex(Refused, "ambiguous"):
            self.local.scratch(issue=12, pr=12)
        with self.ws.authority() as authority:
            self.assertFalse(
                authority.call(
                    "seat.bind",
                    {
                        "seat": "root",
                        "execution": "ex",
                        "role": "director",
                        "identity": "alpha",
                        "route": "dir",
                        "routing_verified": True,
                    },
                ).exit_code
            )
        root = replace(self.ws, caller=Caller("root", "ex"))
        self.assertEqual(Path(Local(root).scratch(pr=12)["path"]), private)
        with root.authority() as authority:
            self.assertFalse(
                authority.call(
                    "seat.bind",
                    {
                        "seat": "lane",
                        "execution": "cx",
                        "role": "coordinator",
                        "parent": "root",
                        "identity": "beta",
                        "lane": "dev",
                        "route": "coord",
                        "routing_verified": True,
                    },
                ).exit_code
            )
        lane = Local(replace(root, caller=Caller("lane", "cx")))
        self.assertEqual(lane.scratch(lane="dev")["scope"], "lane/dev")
        with self.assertRaisesRegex(Refused, "outside_scope"):
            lane.scratch(lane="other")
        with self.assertRaisesRegex(Refused, "stale_execution"):
            Local(replace(root, caller=Caller("lane", "wrong"))).scratch()
        private.rmdir()
        private.symlink_to(self.repo)
        with self.assertRaisesRegex(Refused, "private_directory"):
            self.local.scratch(pr=12)
        self.assertFalse(self.local.inspect()["dirty"])

    def test_clean_disposal_and_preserving_ignored_files(self):
        with self.assertRaisesRegex(Refused, "invalid_name"):
            self.local.create("../external", "HEAD")
        info = self.local.create("check", "HEAD")
        tree = Path(info["path"])
        self.assertEqual(location(tree), self.ws.root)
        self.assertFalse(self.local.inspect()["dirty"])
        self.assertFalse(self.local.cleanup("check")["removed"])
        for rel in ("notes", "dist/ignored"):
            path = tree / rel
            path.parent.mkdir(exist_ok=True)
            path.write_text("keep")
            with self.assertRaisesRegex(Refused, "preserve"):
                self.local.cleanup("check", True)
            self.assertEqual(path.read_text(), "keep")
            path.unlink()
        (tree / "dist").rmdir()
        git(tree, "update-index", "--assume-unchanged", ".gitignore")
        with self.assertRaisesRegex(Refused, "hidden_changes"):
            self.local.cleanup("check", True)
        git(tree, "update-index", "--no-assume-unchanged", ".gitignore")
        git(self.repo, "worktree", "lock", tree)
        with self.assertRaisesRegex(Refused, "in_use"):
            self.local.cleanup("check", True)
        git(self.repo, "worktree", "unlock", tree)
        self.assertTrue(self.local.cleanup("check", True)["removed"])
        self.assertFalse(tree.exists())

    def test_unshared_dependencies_and_changed_head(self):
        tree = Path(self.local.create("review", "HEAD")["path"])
        (tree / "note").write_text("keep")
        self.commit(tree)
        with self.assertRaisesRegex(Refused, "preserve"):
            self.local.cleanup("review", True)
        (self.repo / ".venv").symlink_to("/tmp")
        self.commit(self.repo)
        with self.assertRaisesRegex(Refused, "linked_dependency"):
            self.local.create("copy", "HEAD")

    def view(self, *args, status=0):
        import json

        from click.testing import CliRunner

        from aos.plugins.workspace.commands import workspace

        result = CliRunner().invoke(workspace, args, obj=self.ws)
        self.assertEqual(
            result.exit_code, status, repr(result.exception) + result.output
        )
        return json.loads(result.output)

    def test_plans_do_not_create_or_follow_paths(self):
        self.assertEqual(self.view("size")["bytes"], 0)
        self.assertFalse(self.view("prune")["trees"])
        self.assertFalse((self.repo / ".aos-work").exists())
        tree = Path(self.local.create("check", "HEAD")["path"])
        self.assertTrue(self.view("prepare", "check")["clean_start"])
        self.assertEqual(self.view("prune")["trees"][0]["status"], "eligible")
        (self.repo / "notes.local").write_text("keep")
        (self.repo / "other.local").symlink_to(self.repo / "notes.local")
        (self.repo / "skip.local").write_text("keep")
        (tree / "skip.local").symlink_to("missing")
        self.assertEqual(self.view("link", "check", "*")["candidates"], ["notes.local"])
        self.assertFalse((tree / "notes.local").exists())
        self.assertFalse(self.view("prepare", "check", status=1)["clean_start"])
        (tree / "loop").symlink_to(self.repo)
        before = self.view("size", "check")
        (self.repo / "notes.local").write_bytes(b"x" * 100000)
        self.assertEqual(before, self.view("size", "check"))
        scratch = Path(self.local.scratch()["path"])
        (scratch / "preserved").write_text("keep")
        plan = self.view("prune", "--days", "0")
        self.assertTrue(plan["private_scratch"]["review"])
        self.assertEqual(plan["trees"][0]["status"], "workspace.preserve")
        self.assertTrue((scratch / "preserved").exists())
        self.assertTrue(tree.exists())

    def test_dirty_branch_links_rename_and_limit(self):
        branch = self.local.inspect()["branch"]
        self.assertFalse(self.view("dirty", "--base-branch", branch)["dirty"])
        self.assertTrue(self.view("dirty", "--base-branch", "wrong", status=1)["dirty"])
        git(self.repo, "mv", ".gitignore", "renamed")
        (self.repo / "extra").write_text("extra")
        (self.repo / ".venv").symlink_to(self.repo)
        status = self.view("dirty", "--base-branch", branch, "--max", "1", status=1)
        self.assertEqual(status["files"], [{"path": "renamed", "status": "R "}])
        self.assertEqual(status["omitted"], 2)
        self.assertEqual(status["linked_dependencies"], [".venv"])

    def test_dependency_sweep_flags_cross_tree_packages_even_on_clean_git_status(self):
        (self.repo / ".gitignore").write_text("node_modules\n.readers/\n")
        self.commit(self.repo)
        branch = self.local.inspect()["branch"]
        tree = Path(self.local.create("reader", "HEAD")["path"])
        modules = self.repo / "node_modules"
        (modules / "@tools").mkdir(parents=True)
        (modules / ".bin").mkdir()
        (modules / ".pnpm/lib").mkdir(parents=True)
        (modules / "lib").symlink_to(".pnpm/lib")
        self.assertFalse(self.view("dirty", "--base-branch", branch)["dirty"])
        child = self.repo / ".readers/other"
        git(self.repo, "worktree", "add", "--detach", "--quiet", child)
        (modules / "runner").symlink_to(child)
        (modules / "@tools/test").symlink_to(tree / ".gitignore")
        (modules / ".bin/cli").symlink_to(self.repo.parent / "pruned" / "cli")
        nested = self.repo / "packages/sub/node_modules"
        nested.parent.mkdir(parents=True)
        nested.symlink_to(tree / "node_modules")
        checks = self.view("dirty", "--base-branch", branch, status=1)
        self.assertEqual(checks["count"], 0)
        self.assertEqual(
            checks["linked_dependencies"],
            [
                "node_modules/.bin/cli",
                "node_modules/@tools/test",
                "node_modules/runner",
                "packages/sub/node_modules",
            ],
        )
        short = self.view("dirty", "--base-branch", branch, "--max", "1", status=1)
        self.assertEqual((short["linked_count"], short["linked_omitted"]), (4, 3))
        with self.assertRaisesRegex(Refused, "linked_dependency"):
            self.local.inspect()
        self.assertTrue(nested.is_symlink())
        self.assertTrue((tree / ".gitignore").exists())

    def test_review_worktree_cannot_prepare_with_shared_nested_dependencies(self):
        tree = Path(self.local.create("reader", "HEAD")["path"])
        shared = self.repo / "node_modules"
        shared.mkdir()
        child = tree / "packages/sub/node_modules"
        child.parent.mkdir(parents=True)
        child.symlink_to(shared)
        with self.assertRaisesRegex(Refused, "linked_dependency"):
            self.local.inspect("reader")
        self.assertTrue(child.is_symlink())
        self.assertTrue(shared.is_dir())

    def test_separate_git_directory_uses_verified_primary_for_linked_checkout(self):
        from aos.core.local_config import primary, settings
        from aos.plugins.telemetry.projection import gitdir

        home = self.repo.parent / "separate primary"
        common = self.repo.parent / "metadata" / "external"
        common.parent.mkdir()
        home.mkdir()
        git(home, "init", "--quiet", "--separate-git-dir", common)
        (home / "tracked").write_text("content")
        self.commit(home)
        linked = self.repo.parent / "linked"
        git(home, "worktree", "add", "--detach", "--quiet", linked)
        self.assertEqual(location(linked).parent, common)
        self.assertEqual(gitdir(linked), common)
        with self.assertRaisesRegex(ValueError, "missing pr-skills-primary"):
            primary(common)
        marker = common / "pr-skills-primary"
        for wrong in (linked, self.repo, "relative"):
            marker.write_text(str(wrong) + "\n")
            with self.assertRaisesRegex(ValueError, "invalid pr-skills-primary"):
                primary(common)
        marker.write_text(str(home) + "\n")
        config = home / ".aos-pr-skills/config"
        config.mkdir(parents=True)
        (config / "pr-skills.local.env").write_text('AOS_MACHINE_ALIAS="mine"\n')
        self.assertEqual(
            settings(primary(gitdir(linked)), linked)["AOS_MACHINE_ALIAS"], "mine"
        )
        initialize(location(linked), "org/project", "node", registry(), decode)
        workspace = Local(replace(self.ws, root=location(linked)))
        self.assertEqual(workspace.primary(), home)
        self.assertEqual(workspace.inspect()["path"], str(home))
        self.assertTrue(Path(workspace.scratch()["path"]).is_relative_to(home))
        self.assertFalse((common.parent / ".aos-work").exists())

    def test_repo_commands_do_not_run_in_checkout_or_status(self):
        marker = self.repo.parent / "executed"
        (self.repo / ".gitattributes").write_text("tracked filter=custom\n")
        (self.repo / "tracked").write_text("content")
        self.commit(self.repo)
        script = self.repo / ".git" / "hooks" / "post-checkout"
        script.write_text(f'#!/bin/sh\ntouch "{marker}"\ncat\n')
        script.chmod(0o700)
        for key in [
            "core.fsmonitor",
            "filter.custom.clean",
            "filter.custom.smudge",
            "filter.custom.process",
        ]:
            git(self.repo, "config", key, str(script))
        tree = Path(self.local.create("check", "HEAD")["path"])
        self.assertEqual((tree / "tracked").read_text(), "content")
        (tree / "tracked").write_text("content2")
        self.assertTrue(self.local.inspect("check")["dirty"])
        self.assertFalse(marker.exists())
