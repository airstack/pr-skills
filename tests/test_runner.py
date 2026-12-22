"""Probe setup and teardown without waiting for a load interval."""

import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from benchmarks.contention import run


class Runner(unittest.TestCase):
    def test_cleanup_success_interrupt_and_low_space(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ),
            patch.object(run, "HOME", Path(directory)),
        ):
            with run.setup(False) as (cwd, layers, root):
                self.assertTrue(root.is_dir())
                first = cwd.parent
            self.assertFalse(first.exists())
            with self.assertRaises(KeyboardInterrupt):
                with run.setup(False) as (cwd, layers, root):
                    interrupted = cwd.parent
                    raise KeyboardInterrupt
            self.assertFalse(interrupted.exists())
            with patch("benchmarks.shutil.disk_usage") as usage:
                usage.return_value.free = (5 << 30) - 1
                with self.assertRaisesRegex(SystemExit, "5 GiB"):
                    with run.setup(False):
                        self.fail("Allocated a trial home")
                self.assertFalse(list(Path(directory).glob(".aos-gate-*")))

    def test_importing_launcher_does_not_run_benchmark(self):
        import importlib

        with patch.object(run, "main") as launch:
            importlib.import_module("benchmarks.contention.__main__")
            launch.assert_not_called()

    def test_frozen_short_model(self):
        self.assertEqual((run.WARMUP, run.SAMPLE, run.DURATION), (30, 150, 180))

    def test_long_snapshot(self):
        from benchmarks.contention.faults import pinned

        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ),
            patch.object(run, "HOME", Path(directory)),
        ):
            with run.setup(False) as (_, __, root):
                result = pinned(root)
                self.assertTrue(result["pinned"]["blocked"])
                self.assertGreater(result["pinned"]["bytes"], 0)
                self.assertEqual(result["final"]["bytes"], 0)

    def test_isolated_full_volume(self):
        import shutil
        from benchmarks.contention.faults import full

        if not shutil.which("bwrap"):
            self.skipTest("Bubblewrap required for isolated tmpfs")
        result = full(None)
        self.assertEqual(result["intent"], "STATE_FULL")
        self.assertEqual(result["persisted"], "started")
