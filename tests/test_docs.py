"""Check the links, anchors and commands in the documentation, and what the 0.8 updater reads."""

import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from functools import cache
from pathlib import Path
from urllib.parse import unquote

from aos.docs.reader import outline
from aos.host.catalog import DOCTOR
from aos.host.registry import Registry
from aos.plugins import installed
from tests.test_skills import commands, resolve, setup_paths

ROOT = Path(__file__).resolve().parents[1]
LINK = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")
FENCE = re.compile(r"^( *)(```|~~~).*?^\1\2", re.S | re.M)
FOLDERS = ("docs", "guides", "migrations", "skills", ".agents")
# These pages describe commands of older versions.
HISTORY = ("CHANGELOG.md", "MIGRATION.md", "migrations/")
# A spec names commands before they exist.
PLANNED = ("docs/specs/",)


def pages():
    yield from sorted(ROOT.glob("*.md"))
    for folder in FOLDERS:
        yield from sorted((ROOT / folder).rglob("*.md"))


@cache
def anchors(path):
    return {row["fragment"] for row in outline(path.read_text().splitlines())}


class Docs(unittest.TestCase):
    def test_links(self):
        for page in pages():
            name = str(page.relative_to(ROOT))
            for target in LINK.findall(FENCE.sub("", page.read_text())):
                if re.match(r"[a-z]+:", target):
                    continue
                path, _, anchor = unquote(target).partition("#")
                file = (page.parent / path).resolve() if path else page
                with self.subTest(page=name, target=target):
                    self.assertTrue(file.is_relative_to(ROOT) and file.exists())
                    if anchor and file.suffix == ".md":
                        self.assertIn(anchor, anchors(file))

    def test_index_lists_every_guide(self):
        index = (ROOT / "docs/README.md").read_text()
        for page in (ROOT / "docs").glob("*.md"):
            if page.name != "README.md":
                self.assertIn(f"]({page.name})", index)

    def test_commands(self):
        registry = Registry()
        for plugin in installed():
            registry.add(plugin)
        known = set(registry.commands) | setup_paths() | {
            "git", "gh", "read", "docs list", "docs check", DOCTOR, "t3 status", "t3 mcp", "project restore", "setup steering",
            "serve", "link", *(f"serve {x}" for x in ("enable", "disable", "status", "add", "remove")),
            *(f"link {x}" for x in ("enable", "disable", "status", "drop"))}
        for page in pages():
            name = str(page.relative_to(ROOT))
            if name.startswith((*HISTORY, *PLANNED, "skills/")):
                continue
            for tokens in commands(page.read_text()):
                if tokens[1:2] == ["--help"] and any(path.startswith(tokens[0]) for path in known):
                    continue
                with self.subTest(page=name, command=" ".join(tokens[:4])):
                    self.assertIsNotNone(resolve(tokens, known))


class OldUpdater(unittest.TestCase):
    """The 0.8 updater must reach the notes and then stop before it changes a file."""

    TAG = "v0.8.5"
    SCRIPTS = "skills/pr-protocol/scripts"

    def test_layout(self):
        layout = json.loads((ROOT / "pr-skills.json").read_text())
        self.assertEqual(layout, {"schema": 1, "skills": "skills", "migrations": "migrations"})
        self.assertTrue((ROOT / "migrations/v0.10.0/README.md").exists())
        self.assertFalse((ROOT / self.SCRIPTS).exists())
        self.assertIn("\n## v0.10.0\n", (ROOT / "MIGRATION.md").read_text())

    def test_refuses(self):
        env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

        def git(*args, cwd=ROOT):
            return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                                  cwd=cwd, check=True, capture_output=True, env=env).stdout

        try:
            archive = git("archive", self.TAG, self.SCRIPTS)
        except subprocess.CalledProcessError:
            self.skipTest(f"Needs the {self.TAG} tag")
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            subprocess.run(["tar", "-x"], input=archive, cwd=folder, check=True)
            upstream, consumer = folder / "upstream", folder / "consumer"
            git("clone", "-q", "--bare", ROOT, upstream)
            git("tag", "-f", "v0.10.0", "HEAD", cwd=upstream)
            git("init", "-q", consumer)
            settings = consumer / ".aos-pr-skills/config"
            settings.mkdir(parents=True)
            (settings / "pr-skills.env").write_text(f'AOS_SKILLS_UPSTREAM="{upstream}"\n')
            commit = git("rev-parse", self.TAG + "^{commit}").decode().strip()
            (settings / "pr-skills.lock").write_text(
                f"upstream {upstream}\ntag {self.TAG}\ncommit {commit}\n")
            git("add", "-A", "-f", cwd=consumer)
            git("commit", "-qm", "0.8", cwd=consumer)
            for action, code, reason in (("run", 1, "REFUSED|"), ("merge", 1, "REFUSED|"),
                                         ("preview", 2, "ERROR|incomplete-skills")):
                run = subprocess.run([sys.executable, "-B", folder / self.SCRIPTS / "aos-skills-update.py",
                                      action, "v0.10.0"], cwd=consumer, capture_output=True, text=True, env=env)
                with self.subTest(action=action):
                    self.assertEqual(run.returncode, code, run.stdout + run.stderr)
                    self.assertIn(reason, run.stdout)
                    if code == 1:
                        self.assertIn("TRANSITION|required|v0.10.0|", run.stdout)
                    self.assertFalse(git("status", "--porcelain", cwd=consumer))
                    self.assertFalse((consumer / ".agents").exists())
