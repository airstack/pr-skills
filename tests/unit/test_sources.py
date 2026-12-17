import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from aos.core.watcher.sources import Sources


class Polling(unittest.IsolatedAsyncioTestCase):
    async def test_partial_reads_preserve_cadence_and_last_complete_time(self):
        replies = iter([{}, {"gaps": list(range(40))}, {"incomplete": True}, {}])

        def read():
            return SimpleNamespace(exit_code=0, data=next(replies))

        sources = Sources({"pulls": (60, read)})
        clock = [1]
        samples = []

        async def sleep(delay):
            samples.append((delay, sources.status()["pulls"]))
            clock[0] += 60
            if len(samples) == 4:
                raise asyncio.CancelledError

        with (
            patch("aos.core.watcher.sources.monotonic", side_effect=lambda: clock[0]),
            patch("aos.core.watcher.sources.asyncio.sleep", sleep),
            self.assertRaises(asyncio.CancelledError),
        ):
            await sources.poll("pulls", 60, read)
        self.assertEqual([delay for delay, _ in samples], [60] * 4)
        self.assertEqual(
            [row["state"] for _, row in samples], ["ok", "degraded", "degraded", "ok"]
        )
        self.assertEqual(samples[1][1]["gap_count"], 40)
        self.assertEqual(len(samples[1][1]["gaps"]), 32)
        self.assertEqual(samples[2][1]["last_ok_s"], 120)
        self.assertNotIn("gaps", samples[3][1])

    async def test_conflict_preserves_outage_and_retry_count(self):
        sources = Sources({"pulls": (60, None)})
        samples = []
        error = SimpleNamespace(exit_code=2, code="failed")
        replies = iter([error, SimpleNamespace(outcome="conflict"), error])

        async def sleep(delay):
            samples.append((delay, sources.status()["pulls"]))
            if len(samples) == 3:
                raise asyncio.CancelledError

        with (
            patch("aos.core.watcher.sources.asyncio.sleep", sleep),
            self.assertRaises(asyncio.CancelledError),
        ):
            await sources.poll("pulls", 60, lambda: next(replies))
        self.assertEqual([r["failures"] for _, r in samples], [1, 1, 2])
        self.assertEqual(samples[1][1]["state"], "degraded")
        self.assertEqual(samples[-1][0], 10)

    async def test_conflicts_are_not_outages_or_successful_observations(self):
        sources = Sources({"pulls": (60, None)})
        samples = []

        def conflict():
            return SimpleNamespace(exit_code=2, outcome="conflict")

        async def sleep(delay):
            samples.append((delay, sources.status()["pulls"]))
            if len(samples) == 8:
                raise asyncio.CancelledError

        with (
            patch("aos.core.watcher.sources.asyncio.sleep", sleep),
            self.assertRaises(asyncio.CancelledError),
        ):
            await sources.poll("pulls", 60, conflict)
        for delay, health in samples:
            self.assertGreater(delay, 50)
            self.assertLessEqual(delay, 60)
            self.assertEqual(health["failures"], 0)
            self.assertIsNone(health["last_ok_s"])
            self.assertEqual(health["state"], "contended")
