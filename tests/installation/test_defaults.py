"""Check the initial files with the policy readers used in a managed checkout."""

import json
import os
import subprocess
import unittest
from base64 import b64encode
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import get_args
from unittest.mock import patch

from aos.core.api import Refused
from aos.core.extensions import manifest
from aos.core.watcher.config import settings
from aos.distribution.defaults import seed
from aos.distribution.packaging import HOME
from aos.plugins.landing import preflight
from aos.plugins.rounds.github import _config, _policy
from aos.plugins.runtime.contracts import Role
from aos.plugins.runtime.policy import resolve


class Defaults(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.home = self.root / HOME
        self.config = self.home / "config"
        self.state = self.root / ".git/aos"

    def test_install_applies_defaults_after_preview(self):
        from aos.distribution.publication import install
        from scripts.package import build

        self.enterContext(
            patch.dict(
                os.environ,
                AOS_RUNTIME_CACHE=str(self.root / "cache"),
                GIT_CONFIG_GLOBAL=os.devnull,
            )
        )
        target = self.root / "checkout"
        source = self.root / "package"
        build(source)
        subprocess.run(["git", "init", "-q", target], check=True)
        args = (target, target / ".git", source, "init")
        preview = install(*args)
        self.assertIn("start fresh", preview["guidance"])
        self.assertNotIn("startup command", preview["guidance"])
        self.assertFalse((target / HOME).exists())
        report = install(*args, apply=preview["digest"])
        self.assertIn(f"{HOME}/config/config.json", report["created"])
        self.assertTrue((target / HOME / "policy/docs-only-prs.md").is_file())
        self.assertFalse((target / ".git/aos").exists())

    def test_shared_settings_and_local_inventory(self):
        self.enterContext(patch.dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull))
        subprocess.run(["git", "init", "-q", self.root], check=True)
        created = seed(self.root)
        self.assertIn(f"{HOME}/config/pr-skills.env", created)
        self.assertFalse(self.state.exists())
        self.assertFalse(settings(self.state).enabled)
        self.assertEqual(manifest.read(self.home)[0].plugins, ())
        self.assertFalse((self.config / "config.local.json").exists())
        with self.assertRaisesRegex(Refused, "runtime.invalid_machine"):
            resolve(self.state, "director")
        ignored = subprocess.check_output(
            [
                "git",
                "check-ignore",
                "config.json",
                "pr-skills.env",
                "config.local.json",
                "pr-skills.local.env",
            ],
            cwd=self.config,
            text=True,
        )
        self.assertEqual(
            ignored.splitlines(), ["config.local.json", "pr-skills.local.env"]
        )
        inventory = {
            "schema": 1,
            "catalog": {"chosen": {"tier": "top", "vendor": "openai"}},
            "instances": {"team": {"driver": "codex", "models": ["chosen"]}},
        }
        (self.config / "config.local.json").write_text(json.dumps(inventory))
        for role in get_args(Role):
            self.assertEqual(resolve(self.state, role).models, ("chosen",))

    def test_defaults_preserve_review_and_ci_requirements(self):
        seed(self.root)

        class Policy:
            repo = "example/project"

            def api(_, path):
                body = (
                    self.root / path.split("/contents/", 1)[1].split("?", 1)[0]
                ).read_bytes()
                return {
                    "encoding": "base64",
                    "type": "file",
                    "size": len(body),
                    "content": b64encode(body).decode(),
                }

        source = Policy()
        cfg = _config(source, "base")
        self.assertFalse(cfg["AOS_BASE_BRANCH"])
        _, priorities, _, reports_exempt, _ = _policy(source, "base", cfg)
        self.assertFalse(reports_exempt)
        self.assertEqual(priorities, ["P0", "P1", "P2"])
        self.assertEqual(preflight.policy(source, "base")["AOS_MERGE_ASIS_CI"], "yes")

    def test_retry_keeps_existing_files(self):
        self.config.mkdir(parents=True)
        settings_file = self.config / "pr-skills.env"
        settings_file.write_text('AOS_BASE_BRANCH="develop"\n')
        self.assertNotIn(f"{HOME}/config/pr-skills.env", seed(self.root))
        self.assertEqual(seed(self.root), [])
        self.assertEqual(settings_file.read_text(), 'AOS_BASE_BRANCH="develop"\n')

    def test_reject_link_before_creating_any_defaults(self):
        self.home.mkdir()
        (self.home / "policy").symlink_to(self.root)
        with self.assertRaisesRegex(ValueError, "linked install path"):
            seed(self.root)
        self.assertFalse(self.config.exists())
        self.assertFalse((self.root / "pr-review.md").exists())
