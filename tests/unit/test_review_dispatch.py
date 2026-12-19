import io
import json
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier, Event
from unittest.mock import patch

from benchmarks import review_dispatch as gate


class ReviewDispatchTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.helper = root / "review_dispatch.py"
        self.helper.write_bytes(Path(gate.__file__).read_bytes())
        self.path = self.helper.with_suffix(".json")
        self.enterContext(patch.object(gate, "__file__", str(self.helper)))
        self.git = self.enterContext(
            patch.object(gate.subprocess, "check_output", return_value=f"{root}\n")
        )
        self.enterContext(patch("sys.stderr", new_callable=io.StringIO))
        self.clock = self.enterContext(patch.object(gate, "time"))
        self.advance(0)

    def advance(self, seconds):
        self.clock.time_ns.return_value = (1_800_000_000 + seconds) * 10**9
        self.clock.monotonic_ns.return_value = (10_000 + seconds) * 10**9

    def read(self):
        return json.loads(self.path.read_text())

    def test_simultaneous_selection_and_shared_deadline(self):
        ready = Barrier(3, timeout=5)
        sleeping = Event()
        retrying = Event()
        release = Event()

        def request(pr):
            ready.wait()
            return gate.main([pr])

        def wait(seconds):
            self.assertEqual(seconds, 600)
            (retrying if sleeping.is_set() else sleeping).set()
            self.assertTrue(release.wait(10))

        self.clock.sleep.side_effect = wait
        with ThreadPoolExecutor(max_workers=3) as pool:
            first = {pr: pool.submit(request, pr) for pr in ("1", "2")}
            ready.wait()
            try:
                self.assertTrue(sleeping.wait(5))
                selected = str(self.read()["pr"])
                pending = first.pop(selected)
                self.assertEqual(first.popitem()[1].result(timeout=5), 0)
                retry = pool.submit(gate.main, [selected])
                self.assertTrue(retrying.wait(5))
                self.assertFalse(pending.done())
                self.assertFalse(retry.done())
                self.assertNotIn("released_ms", self.read())
            finally:
                self.advance(600)
                release.set()
            self.assertEqual(pending.result(), 0)
            self.assertEqual(retry.result(), 0)
        receipt = self.read()
        self.assertEqual(receipt["pr"], int(selected))
        self.assertEqual(receipt["held_ms"], 600_000)
        self.assertEqual(receipt["released_ms"] - receipt["started_ms"], 600_000)
        self.advance(700)
        self.assertEqual(gate.main([selected]), 0)
        self.assertEqual(self.read(), receipt)

    def test_interrupt_then_retry_and_early_sleep_return(self):
        self.clock.sleep.side_effect = KeyboardInterrupt
        self.assertNotEqual(gate.main(["9"]), 0)
        start = self.read()
        self.assertNotIn("released_ms", start)
        self.advance(400)
        self.assertEqual(gate.main(["10"]), 0)
        self.assertEqual(self.read(), start)
        remaining = iter([599, 602])
        self.clock.sleep.side_effect = lambda _: self.advance(next(remaining))
        self.assertEqual(gate.main(["9"]), 0)
        self.assertEqual(
            [c.args for c in self.clock.sleep.call_args_list], [(600,), (200,), (1,)]
        )
        self.assertEqual(
            self.read(), {**start, "held_ms": 602_000, "released_ms": 1_800_000_602_000}
        )

    def test_missing_setup_and_invalid_pr(self):
        for args in (
            [],
            ["1", "2"],
            ["0"],
            ["01"],
            ["-1"],
            ["+1"],
            [" 1"],
            ["１"],
            ["1.5"],
        ):
            self.assertNotEqual(gate.main(args), 0)
        self.git.assert_not_called()
        self.git.return_value = str(self.helper.parent.parent)
        self.assertNotEqual(gate.main(["2"]), 0)
        self.git.side_effect = subprocess.CalledProcessError(1, "git")
        self.assertNotEqual(gate.main(["2"]), 0)
        self.assertFalse(self.path.exists())

    def test_bad_state_blocks_even_other_pr(self):
        self.clock.sleep.side_effect = InterruptedError
        self.assertNotEqual(gate.main(["1"]), 0)
        start = self.read()
        self.advance(700)
        end = {
            **start,
            "released_ms": start["started_ms"] + 600_000,
            "held_ms": 600_000,
        }
        for raw in (
            "",
            "{",
            "null",
            "[]",
            "{}",
            json.dumps(start).replace("{", '{"pr":2,'),
            json.dumps({**start, "pr": True}),
            json.dumps({**start, "started_ns": 10**20}),
            json.dumps({**start, "released_ms": 1}),
            json.dumps({**end, "held_ms": 599_999}),
            json.dumps({**end, "released_ms": start["started_ms"] + 1}),
        ):
            with self.subTest(raw=raw):
                self.path.write_text(raw)
                self.assertNotEqual(gate.main(["2"]), 0)
                self.assertEqual(self.path.read_text(), raw)

    def test_state_loss_during_sleep_does_not_restart(self):
        self.clock.sleep.side_effect = lambda _: self.path.unlink()
        self.assertNotEqual(gate.main(["1"]), 0)
        self.assertFalse(self.path.exists())
