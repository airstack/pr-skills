"""Exercise installed routing through the pinned launcher without enrollment."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from aos.distribution.packaging import prepare
from aos.installed import WORK, scoped_request
from scripts.candidate import candidate


class InstalledWork(TestCase):
    @classmethod
    def setUpClass(cls):
        base = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.enterClassContext(
            patch.dict(
                os.environ,
                AOS_RUNTIME_CACHE=str(base / "cache"),
                AOS_SEAT="obsolete",
                AOS_EXECUTION="",
                GIT_CONFIG_GLOBAL=os.devnull,
            )
        )
        cls.repo = base / "checkout"
        candidate(cls.repo)
        subprocess.run(["git", "init", "-q", cls.repo], check=True)
        prepare(cls.repo)

    def invoke(self, *args, code=0, **env):
        result = subprocess.run(
            [".aos/aos", *args],
            cwd=self.repo,
            env={**os.environ, **env},
            text=True,
            capture_output=True,
            timeout=10,
            check=False,
        )
        self.assertEqual(result.returncode, code, result.stderr + result.stdout[:300])
        self.assertNotIn("Traceback", result.stderr)
        self.assertFalse((self.repo / ".git/aos/state.sqlite").exists())
        return result

    def test_board_preview(self):
        policy = self.repo / ".aos/config/config.jsonc"
        if not policy.exists():
            policy.write_text("{}")
            self.addCleanup(policy.unlink)
        output = json.loads(self.invoke("board", "preview", "assign", "--json").stdout)
        self.assertNotIn("trace", output)
        self.assertIn("PR #42", output["data"]["markdown"])
        self.assertIn(
            "Scoped work board", self.invoke("board", "preview", "issue").stdout
        )

        templates = self.repo / ".aos/templates/board"
        templates.mkdir(parents=True, exist_ok=True)
        for name in ("assign", "decision"):
            path = templates / (name + ".md")
            path.write_text("Preview " + name)
            self.addCleanup(path.unlink)
        for name in ("assign", "decision"):
            self.assertIn(
                "Preview " + name, self.invoke("board", "preview", name).stdout
            )

    def test_read_without_enrollment(self):
        self.assertNotIn("read-files", self.invoke("--help-all").stdout)
        self.assertIn(
            "read-files",
            self.invoke("read-files", "--help", code=2, AOS_SEAT="").stderr,
        )
        path = self.repo / "example.md"
        path.write_text("one\ntwo\nthree\n")
        result = self.invoke("read", "example.md:2-2")
        self.assertIn("==> example.md (lines 2-2 of 3)\n2 | two\n", result.stdout)
        self.assertNotIn("three", result.stdout)
        self.assertRegex(result.stdout, r"\[aos:trace:[A-Za-z0-9_-]{8}\]\n$")
        payload = json.loads(self.invoke("read", "example.md", "--json").stdout)
        detail = json.loads(
            self.invoke("events", "trace", payload["trace"], "--json").stdout
        )
        self.assertNotIn("trace", detail)
        self.assertEqual(detail["data"]["operation"], "read")

    def test_help_and_admission(self):
        help_text = self.invoke("--help").stdout
        for name in ("pr", "issue", "test-broker", "git", "gh", "setup"):
            self.assertIn(name, help_text)
        self.assertNotIn("policy", help_text)
        self.assertIn("service", self.invoke("--help-all").stdout)
        for args in (
            ("--operator", "pr", "status"),
            ("protocol", "pr-merger", "--operator"),
            ("--raw-json", "report"),
            ("board", "--raw-json", "pause", "--fleet"),
        ):
            error = self.invoke(*args, code=2).stderr
            self.assertIn("Remove --operator", error)
            self.assertIn("use --json", error)
        self.assertIn("pr-merger", self.invoke("protocol", "pr-merger").stdout)
        self.assertIn("aos pr review", self.invoke("pr", "review", "--help").stdout)
        self.assertIn("together", self.invoke("fleet", "status", code=2).stderr)
        self.assertIn(
            "setup", self.invoke("--operator", "setup", "--help", AOS_SEAT="").stdout
        )

    def test_globals_and_refusals(self):
        result = self.invoke(
            "--repo",
            "example/repo",
            "--trace",
            "pr",
            "create",
            "--dry-run",
            "--json",
            AOS_EXECUTION="stale",
        )
        self.assertIn("ignores AOS_SEAT", result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["route"], "pr.create")
        self.assertEqual(payload["execution"], "skipped")
        self.assertTrue(payload["steps"])
        self.assertIn("No such command", self.invoke("pr", "missing", code=2).stderr)
        self.assertIn(
            "requires", self.invoke("issue", "view", "1", "--repo", code=2).stderr
        )

    def test_classification(self):
        for name in WORK:
            self.assertTrue(
                scoped_request(["--repo=x/y", "--account", "current", name])
            )
        self.assertFalse(scoped_request(["--repo", "pr", "setup"]))
        self.assertFalse(scoped_request(["--operator", "setup", "report", "--help"]))
