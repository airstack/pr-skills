"""Exercise the two seatless runbooks against command help in disposable state."""

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aos.host import projects
from tests.test_host import LAUNCHER, repo
from tests.test_skills import SKILLS, SPAN


def documents():
    for name in ("pr-session-analyze", "pr-skills-improve"):
        yield name, (SKILLS / name / "SKILL.md").read_text()


def examples(tool):
    for name, text in documents():
        for span in SPAN.findall(text):
            for match in re.finditer(rf"(?<![\w./-]){tool} ([^`\n]+)", span):
                yield name, match[1]


class Improvement(unittest.TestCase):
    def test_outlines(self):
        specific = {
            "pr-session-analyze": ["Scope", "Requirements", "Transcript retention", "Daily run",
                                   "Findings format", "Other questions and command reference"],
            "pr-skills-improve": ["Purpose", "Policy", "Before you start", "Gather", "Decide",
                                  "Prove each claim first", "Edit rules", "Act", "Measure", "The log",
                                  "Command reference"],
        }
        for name, text in documents():
            for heading in [*specific[name], "Scheduling", "Then stop"]:
                self.assertIn(f"\n## {heading}\n", text)
            for obsolete in ("aos reports", "{{AOS_DOC_", "OP|", "pr-session-report"):
                self.assertNotIn(obsolete, text)
            self.assertEqual(list((SKILLS / name).glob("*.md")), [SKILLS / name / "SKILL.md"])

    def test_findings_only(self):
        text = dict(documents())["pr-skills-improve"]
        script = re.search(r"`awk '([^']+)'", text)[1]
        for mark, title in [("##", "Findings"), ("###", "2 Findings")]:
            digest = f"header\n{mark} {title}\n- evidence\n{mark} By role\nprivate\n"
            self.assertEqual(subprocess.check_output(["awk", script], input=digest, text=True),
                             "- evidence\n")

    def check_help(self, tool, cli, cwd, env):
        cache = {}
        for name, command in examples(tool):
            with self.subTest(skill=name, command=command):
                words = command.split()
                path = tuple(words[:2] if words[0] in ("report", "events", "seat") else words[:1])
                if path not in cache:
                    cache[path] = subprocess.check_output([*cli, *path, "--help"], cwd=cwd, env=env, text=True)
                help_text = cache[path]
                flags = set(re.findall(r"--[\w-]+", command))
                self.assertFalse(flags - set(re.findall(r"--[\w-]+", help_text)), command)
        self.assertTrue(cache)

    def test_aos_help(self):
        with tempfile.TemporaryDirectory() as directory:
            checkout = Path(directory) / "checkout"
            repo(checkout)
            with patch.dict(os.environ, AIRSTACK_AOS_HOME=directory + "/home"):
                projects.register(checkout, "dev", "name")
                self.check_help("aos", [LAUNCHER], checkout, os.environ)

    @unittest.skipUnless(os.getenv("PR_TELEMETRY_SOURCE"), "requires pr-telemetry checkout")
    def test_telemetry_help(self):
        with tempfile.TemporaryDirectory() as directory:
            self.check_help("pr-telemetry", [sys.executable, "pr-telemetry"],
                            Path(os.environ["PR_TELEMETRY_SOURCE"]).resolve(),
                            dict(HOME=directory, PATH=os.environ["PATH"],
                                 AOS_PR_TELEMETRY_STATE_DIR=directory + "/state"))
