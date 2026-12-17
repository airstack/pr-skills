"""The operator can retire only a specific, stopped watcher registration."""

import fcntl
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from aos.cli import cli
from aos.core.api import Refused
from aos.sdk import connect


class WatchRepair(unittest.TestCase):
    def test_force_rechecks_registration_and_service_lock(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = base / "local" / "demo"
        path.parent.mkdir()
        self.enterContext(patch("aos.cli.__file__", str(base / "aos/cli.py")))
        authority = self.enterContext(connect(path))

        def start(key):
            self.assertEqual(
                authority.provider_call("watch.start", {"generation": key}).exit_code, 0
            )

        def invoke(*args):
            return CliRunner(env={"AOS_RAW_JSON": "1"}).invoke(
                cli, ["--operator", *args], catch_exceptions=False
            )

        start("first")
        root = ["service", "watcher", "repair"]
        flags = json.loads(invoke(*root).output)["next"].split()[2:]
        self.assertEqual(
            json.loads(invoke("--dry-run", *flags).output)["execution"], "planned"
        )
        self.assertFalse((path / "owner.lock").exists())
        start("second")
        start("first")
        with self.assertRaisesRegex(Refused, "registration_changed"):
            invoke(*flags)
        flags = json.loads(invoke(*root).output)["next"].split()[2:]
        with (path / "owner.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            with self.assertRaisesRegex(Refused, "still_running"):
                invoke(*flags)
        self.assertEqual(invoke(*flags).exit_code, 0)
        self.assertEqual(json.loads(invoke(*root).output), {"registered": False})
