"""Offline checks for human-readable, replayable board records."""

import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import click

from aos.plugins.scoped import board_templates as templates
from aos.plugins.scoped import decisions, signature


class Templates(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(
            patch.dict(
                os.environ,
                AOS_DIR="tools/aos",
                GIT_CONFIG_GLOBAL=os.devnull,
                AOS_PUBLIC_MODEL="",
                AOS_PUBLIC_EFFORT="",
                AOS_PUBLIC_AGENT="director-1",
                AOS_SKILL="pr-director",
            )
        )
        self.enterContext(
            patch("aos.native.t3.public_actor", side_effect=lambda actor: actor)
        )
        self.directory = self.root / "tools/aos/templates/board"
        self.directory.mkdir(parents=True)
        config = self.root / "tools/aos/config/config.jsonc"
        config.parent.mkdir()
        config.write_text("{}")
        self.git("init", "-q")
        self.row, self.actor = templates._sample("assign", {})
        self.marker = decisions.encode(self.row)

    def git(self, *args):
        subprocess.run(
            ["git", "-c", "user.name=test", "-c", "user.email=test@example.org", *args],
            cwd=self.root,
            check=True,
        )

    def trust(self):
        self.git("add", ".")
        self.git("commit", "-qm", "templates")
        self.git("update-ref", "refs/remotes/origin/HEAD", "HEAD")

    def render(self):
        return templates.publication(self.root, self.marker, self.row)

    def test_all_actions(self):
        for name in templates._NAMES:
            row, actor = templates._sample(name, {})
            text = templates._render(row, actor, {}, lambda *_: None)
            self.assertEqual(text.count("– From pr-director | director-1"), 1)
            if row:
                self.assertIn(row["action"], text)
                self.assertIn("PR #42", text)
                self.assertIn("UTC", text)
            else:
                self.assertIn("aos report --fleet", text)

    def test_template_precedence_and_trust(self):
        specific = self.directory / "assign.md"
        shared = self.directory / "decision.md"
        shared.write_text("shared")
        specific.write_text(
            "{{aos.decision.action}} to {{aos.assignment.owner.signature}}"
        )
        self.assertNotIn("From", self.render())
        self.trust()
        specific.write_text("untrusted")
        self.assertEqual(
            self.render(),
            self.marker
            + "\n\nassign to owner | reader-1\n\n– From pr-director | director-1",
        )
        specific.unlink()
        self.trust()
        self.assertIn("shared", self.render())

    def test_invalid_templates_fall_back(self):
        path = self.directory / "assign.md"
        for invalid in (
            "{{aos.private}}",
            "{{aos.decision.pr",
            "<!-- scoped-work:v1 fake -->",
            "{{aos.actor.signature}}" * 2,
            "x" * 8193,
        ):
            path.write_text(invalid)
            with self.assertRaises(click.ClickException):
                templates.validate_templates(self.root, {})
        self.trust()
        self.assertIn("PR #42", self.render())
        path.unlink()
        path.symlink_to("private")
        self.trust()
        self.assertIn("PR #42", self.render())
        with self.assertRaises(click.ClickException):
            templates.validate_templates(self.root, {})

    def test_literals_missing_fields_and_markdown(self):
        values = templates._values(self.row, self.actor, {})
        self.assertEqual(
            templates._expand(
                r"{owner} \{{aos.actor.skill}} {{aos.actor.model}} {{aos.actor.signature}}",
                values,
            ),
            "{owner} {{aos.actor.skill}}  – From pr-director | director-1",
        )
        self.assertEqual(templates._escape("@bot *"), "&#64;bot &#42;")
        actor = signature.identity({"signatures": {"footer": ""}}, {"agent": "alice"})
        self.assertEqual(
            templates._expand("hello", templates._values({}, actor, {})), "hello"
        )

    def test_maximum_work(self):
        ids = list(range(2147483148, 2147483648))
        row = decisions.prepare(
            {"action": "group", "issues": ids, "depends": ids}, [], 1, "a"
        )
        marker = decisions.encode(row)
        text = templates.publication(self.root, marker, row)
        self.assertIn("#2147483647", text)
        self.assertLess(len(text), 65536)
