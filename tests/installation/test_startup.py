"""A T3 route can resume only its own seat. No provider calls."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from click.testing import CliRunner

from aos.bundle import registry
from aos.cli import cli
from aos.core.enrollment import host, initialize
from aos.plugins import decode
from scripts.candidate import candidate


class Startup(TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.repo = base / "checkout"
        self.enterContext(
            patch.dict(
                os.environ,
                AOS_HOST_FILE=str(base / "host"),
                T3CODE_THREAD_ID="test-thread",
                AOS_SEAT="",
                AOS_EXECUTION="",
            )
        )
        candidate(self.repo)
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        host(create=True)
        initialize(self.repo / ".git/aos", "org/test", "node", registry(None), decode)
        self.enterContext(patch("aos.cli.lookup", return_value="node"))
        self.read = self.enterContext(
            patch("aos.plugins.scheduler.github.read", return_value=[])
        )

    def invoke(self, *args, role="director", expected=0):
        result = CliRunner().invoke(
            cli,
            [
                "--repo-root",
                str(self.repo),
                "--raw-json",
                "protocol",
                "pr-" + role,
                "--skill-version",
                "0.9.0",
                "--bind-seat",
                *args,
            ],
            catch_exceptions=False,
        )
        self.assertEqual(result.exit_code, expected, result.output[:400])
        return result.output

    def test_admit_resume_and_reject_other_thread(self):
        self.assertIn("would bind", self.invoke("--dry-run"))
        self.read.assert_not_called()
        self.assertIn("No assignment", self.invoke(role="owner", expected=1))
        data = json.loads(self.invoke())["data"]["startup"]
        self.assertEqual(data["action"], "start")
        self.assertTrue(data["fleet"]["fresh"])
        self.assertIn("Role mismatch", self.invoke(role="queue", expected=1))
        again = json.loads(self.invoke())["data"]["startup"]
        self.assertEqual(again["binding"], data["binding"])
        self.assertEqual(again["action"], "resume")
        os.environ["T3CODE_THREAD_ID"] = "different"
        self.assertIn("Another root", self.invoke(expected=1))

    def test_unavailable_forge_preserves_binding(self):
        self.read.side_effect = OSError()
        data = json.loads(self.invoke())["data"]["startup"]
        self.assertIn("fleet sync", data["retry"])
        self.assertIn("resume", self.invoke())
