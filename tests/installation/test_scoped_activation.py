"""Installed setup and scoped execution agree on the approved command contracts."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from click.testing import CliRunner

from aos.cli import main
from aos.plugins.scoped.commands import cli as work


class ScopedActivation(unittest.TestCase):
    def test_mixed_hook_snapshot(self):
        repo = Path(self.enterContext(TemporaryDirectory()))
        subprocess.run(["git", "init", "-q", repo], check=True)
        self.enterContext(patch.dict(os.environ, AOS_SEAT="", AOS_EXECUTION=""))
        root = repo / ".aos-pr-skills"
        plugin = root / "plugins/example"
        (plugin / "hooks").mkdir(parents=True)
        (root / "config").mkdir()
        (root / "config/pr-skills.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "aos": {"path": "runtime"},
                    "plugins": ["plugins/example"],
                }
            )
        )
        paths = ["policy.requirements", "policy.carry", "pr.status", "fleet.status"]
        (plugin / "plugin.json").write_text(
            json.dumps(
                {
                    "name": "example",
                    "version": "1",
                    "api": 1,
                    "hooks": [
                        {"command": name, "after": "hooks/inspect.py"} for name in paths
                    ],
                }
            )
        )
        (plugin / "hooks/inspect.py").write_text(
            "from aos.sdk import after_hook\n"
            "@after_hook(write=False)\n"
            "def after(ctx, result): return None\n"
        )
        runner = CliRunner(env={"AOS_RAW_JSON": "1"})

        def setup(*args):
            argv = ["aos", "--repo-root", str(repo), "--operator", "setup", *args]
            with (
                patch("sys.argv", argv),
                runner.isolation() as streams,
                self.assertRaises(SystemExit) as exit,
            ):
                main(installed=True)
            self.assertIn(
                exit.exception.code,
                (0, 1) if args[0] == "check" else (0,),
                streams[1].getvalue(),
            )
            return json.loads(streams[0].getvalue())

        digest = setup("check")["extensions"]["digest"]
        setup("activate", digest)
        catalog = setup("explain")["commands"]
        self.assertEqual(catalog["pr.status"]["provider"], "aos/scoped")
        self.assertNotIn("pr.landing.run", catalog)
        for path in paths:
            self.assertEqual(catalog[path]["hooks"][0]["provider"], "example")
        with runner.isolation() as streams:
            command = work(repo)
            with command.make_context("aos", ["pr", "status"]) as ctx:
                command.callback()
                self.assertEqual(ctx.meta["selection"].digest, digest)
        self.assertFalse(streams[1].getvalue())
