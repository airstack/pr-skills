"""Install the proposed roles and run the commands in their instructions offline."""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import get_args
from unittest import TestCase
from unittest.mock import patch

from aos.cli import cli
from aos.distribution.packaging import prepare
from aos.distribution.release import release
from aos.plugins.protocol.pages import load
from aos.plugins.seats import Role
from scripts.candidate import candidate
from scripts.package import SOURCE


class Candidate(TestCase):
    def test_role_routes_and_links(self):
        paths = {
            cmd.aos_path.replace(".", " "): cmd for _, cmd in cli.commands.leaves()
        }
        for page in (SOURCE / "skills").glob("pr-*/**/*.md"):
            text = page.read_text()
            if page.name == "SKILL.md":
                self.assertIn(f"\nname: {page.parent.name}\n", text)
            for link in re.findall(r"\]\(([^)]+)\)", text):
                name, _, anchor = link.partition("#")
                dest = page.parent / name if name else page
                self.assertTrue(dest.is_file(), (page, link))
                if anchor:
                    headings = re.findall(r"^#+ (.+)$", dest.read_text(), re.MULTILINE)
                    self.assertIn(
                        anchor,
                        [h.lower().replace(" ", "-") for h in headings],
                        (page, link),
                    )
            for command in re.findall(r"`(?:\.aos-pr-skills/)?aos ([^`]+)`", text):
                words = command.removeprefix("--operator ")
                if words == "--dry-run":
                    continue
                # Prefer "watch ack" over the bare "watch" action.
                path = max(
                    (p for p in paths if words == p or words.startswith(p + " ")),
                    key=len,
                    default="",
                )
                self.assertTrue(path, (page, command))
                flags = {
                    opt
                    for arg in paths[path].params
                    for opt in (*arg.opts, *arg.secondary_opts)
                }
                for flag in re.findall(r"(?:^| )(--[a-z][a-z-]*)", words):
                    self.assertIn(flag, flags, (page, command))

    def test_installed_skills_and_version_provider(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ,
                AOS_RUNTIME_CACHE=str(base / "cache"),
                GIT_CONFIG_GLOBAL=os.devnull,
                AOS_SEAT="",
                AOS_EXECUTION="",
            )
        )
        repo = base / "checkout"
        candidate(repo)
        subprocess.run(["git", "init", "-q", repo], check=True)
        prepare(repo)
        self.assertEqual(release(repo).tag, "v0.9.0")
        skills = repo / ".agents/skills"
        self.assertEqual(len(list(skills.glob("pr-*/SKILL.md"))), 13)
        self.assertFalse(list(skills.rglob("*.py")))
        self.assertFalse(list(skills.rglob("*.html")))
        for role in (*get_args(Role), "security-reviewer"):
            startup = (
                "pr-coordinator/references/queue.md"
                if role == "queue"
                else f"pr-{role}/SKILL.md"
            )
            self.assertIn(
                f".aos-pr-skills/aos protocol pr-{role} --skill-version 0.9.0",
                (repo / ".agents/skills" / startup).read_text(),
            )
            pages = load(repo / ".git/aos", role)
            paths = [page.path for page in pages]
            self.assertIn(".agents/skills/pr-protocol/protocol.md", paths)
            self.assertNotIn(f".agents/skills/pr-{role}/SKILL.md", paths)

        def run(*args, expected=0):
            result = subprocess.run(
                [".aos-pr-skills/aos", "--operator", "--raw-json", *args],
                cwd=repo,
                check=False,
                text=True,
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(
                result.returncode, expected, result.stderr + result.stdout[:300]
            )
            return json.loads(result.stdout)

        (repo / "issue.md").write_text("Reproduction steps")
        preview = run(
            "--dry-run",
            "setup",
            "report",
            "--title",
            "Example",
            "--body-file",
            "issue.md",
            "--publish",
        )
        self.assertIn("From operator on v0.9.0", preview["data"]["body"])
        self.assertFalse((repo / ".git/aos").exists())

        for route in (
            ["pr", "report"],
            ["events", "session", "analyze-aos-calls"],
            ["events", "session", "compact-payback"],
        ):
            tool = subprocess.run(
                [".aos-pr-skills/aos", "--operator", *route, "--", "--help"],
                cwd=repo,
                text=True,
                capture_output=True,
                timeout=10,
                check=False,
            )
            self.assertEqual(tool.returncode, 0, tool.stderr + tool.stdout[:100])
            self.assertIn("usage", tool.stdout.lower())
        directory = repo / ".aos-pr-skills"
        adapter = directory / "pr-telemetry-fleet.py"
        directory.chmod(0o775)
        adapter.chmod(0o664)
        self.assertIn("repair-adapter", run("setup", "doctor")["telemetry_warning"])
        extra = directory / "unexpected.py"
        extra.touch()
        refused = subprocess.run(
            [".aos-pr-skills/aos", "--operator", "setup", "repair-adapter"],
            cwd=repo,
            capture_output=True,
            check=False,
        )
        self.assertNotEqual(refused.returncode, 0)
        self.assertEqual(directory.stat().st_mode & 0o777, 0o775)
        extra.unlink()
        self.assertEqual(run("setup", "repair-adapter")["repaired"], 2)
        self.assertEqual(adapter.stat().st_mode & 0o777, 0o644)
        self.assertEqual(directory.stat().st_mode & 0o777, 0o755)
        self.assertNotIn("telemetry_warning", run("setup", "doctor"))

        def inspect_director(*args):
            return subprocess.run(
                [".aos-pr-skills/aos", *args],
                check=False,
                cwd=repo,
                env={**os.environ, "T3CODE_THREAD_ID": ""},
                text=True,
                capture_output=True,
                timeout=10,
            )

        leading = inspect_director("--operator", "protocol", "pr-director")
        trailing = inspect_director("protocol", "pr-director", "--operator")
        self.assertEqual(leading.returncode, 0, leading.stderr)
        self.assertEqual(trailing.returncode, 0, trailing.stderr)
        self.assertEqual(trailing.stdout, leading.stdout)
        missing = inspect_director("protocol", "pr-director")
        self.assertEqual(missing.returncode, 2)
        self.assertIn("--operator", missing.stderr)
        self.assertIn("aos protocol --help", missing.stderr)
        self.assertNotIn("--as ", missing.stderr)
        reserved = inspect_director("protocol", "pr-director", "--as", "s", "private")
        self.assertEqual(reserved.returncode, 2)
        self.assertIn("remove --as", reserved.stderr)
        self.assertNotIn("private", reserved.stderr)
        self.assertFalse((repo / ".git/aos").exists())

        merger = run("protocol", "pr-merger")
        self.assertNotIn("command", merger)
        self.assertNotIn(
            "pr-merger/SKILL.md", str([p["path"] for p in merger["pages"]])
        )
        prefix = repo / ".aos-pr-skills"
        shutil.copytree(
            SOURCE / "examples/version-intents",
            prefix / "plugins/example/version-intents",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        (prefix / "config/pr-skills.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "aos": {"path": "runtime"},
                    "plugins": ["plugins/example/version-intents"],
                }
            )
        )
        info = run("setup", "check", expected=1)
        run("setup", "activate", info["extensions"]["digest"])
        self.assertEqual(
            run("setup", "explain", "pr.landing.run")["commands"]["pr.landing.run"][
                "hooks"
            ][0]["phase"],
            "after",
        )
        (repo / ".changeset").mkdir()
        (repo / ".changeset/feature.md").write_text("minor")

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

        git("add", ".changeset")
        git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "Fixture",
        )
        result = run(
            "release", "version", "pending", "--commit", git("rev-parse", "HEAD")
        )
        self.assertEqual(result["data"]["pending"], [".changeset/feature.md"])
        self.assertFalse((repo / ".git/aos/state.sqlite").exists())
