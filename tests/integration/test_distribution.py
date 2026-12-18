"""Runtime-only auxiliary tools work before enrollment and without skill files."""

import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aos.distribution.packaging import prepare
from aos.plugins.distribution.commands import session
from scripts.package import build


class Distribution(unittest.TestCase):
    def test_reporting_without_skill_tree(self):
        base = Path(self.enterContext(TemporaryDirectory())).resolve()
        root = base / "checkout"
        cache = base / "private"
        pin = build(root)
        self.assertFalse((root / ".agents").exists())
        with patch.dict(os.environ, AOS_RUNTIME_CACHE=str(cache)):
            prepare(root)
        subprocess.run(["git", "init", "-q", root], check=True)

        def run(*args, code=0):
            result = subprocess.run(
                args,
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
                env={
                    "PATH": os.environ["PATH"],
                    "AOS_RUNTIME_CACHE": str(cache),
                    "HOME": str(base),
                },
                timeout=10,
            )
            self.assertEqual(result.returncode, code, result.stderr)
            return result.stdout

        launcher = root / ".aos-pr-skills/aos"
        self.assertIn("generate", run(launcher, "pr", "report", "--", "--help"))
        self.assertEqual(len(session.commands), 9)
        for name in session.commands:
            with self.subTest(name=name):
                self.assertIn(
                    "usage:", run(launcher, "events", "session", name, "--", "--help")
                )
        run(launcher, "pr", "report", "--", "invalid", code=2)
        html = run(
            cache / pin / "bin/python",
            "-I",
            "-B",
            "-c",
            "from aos.plugins.distribution.reports.pr_report import render; print(render({'repo':'fixture</script>'}))",
        )
        self.assertNotIn("__DATA__", html)
        self.assertIn(r'const D = {"repo": "fixture<\/script>"};', html)
        self.assertFalse((root / ".git/aos/managed").exists())
        self.assertTrue((root / ".git/aos/events.sqlite").is_file())
