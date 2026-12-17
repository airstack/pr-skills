import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from click.testing import CliRunner

from aos.cli import cli
from aos.core.api import Refused


class Distribution(unittest.TestCase):
    def test_locked_auxiliary_tool_before_enrollment(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        subprocess.run(["git", "init", "-q", root], check=True)
        script = root / ".agents/skills/pr-session-analyze/scripts/analyze_aos_calls.py"
        script.parent.mkdir(parents=True)
        body = b'#!/bin/sh\n[ "$1" = "--help" ] && exit 17\nexit 8\n'
        script.write_bytes(body)
        script.chmod(0o700)
        lock = root / ".aos-pr-skills/config/pr-skills.lock"
        lock.parent.mkdir(parents=True)
        digest = subprocess.check_output(
            ["git", "hash-object", script], text=True
        ).strip()
        lock.write_text(f"tag v0.9.0\nfile {digest} {script.relative_to(root)}\n")

        def go():
            return CliRunner().invoke(
                cli,
                [
                    "--repo-root",
                    str(root),
                    "--operator",
                    "session",
                    "analyze-aos-calls",
                    "--",
                    "--help",
                ],
            )

        self.assertEqual(go().exit_code, 17)
        script.write_bytes(body + b"# edit\n")
        self.assertIsInstance(go().exception, Refused)
        self.assertFalse((root / ".git/aos").exists())
