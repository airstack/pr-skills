"""Exercise actual Unix sockets and process loss in an isolated workspace."""

import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from aos.core.store import Store
from aos.core.watcher import client, server
from aos.plugins import decode
from aos.plugins.capture.reader import project, records
from tests.fixtures import SAMPLE
from tests.integration.support import until


class Watcher(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.addCleanup(self.stop)

    def stop(self):
        if client.status(self.root)["state"] == "running":
            client.request(self.root, "stop")
            until(lambda: client.status(self.root)["state"] == "off")

    def test_concurrent_start_and_new_work(self):
        self.assertEqual(client.status(self.root), {"state": "off"})
        self.assertFalse(list(self.root.iterdir()))
        with ThreadPoolExecutor(4) as pool:
            replies = list(pool.map(client.ensure, [self.root] * 4))
            self.assertEqual(len({r["generation"] for r in replies}), 1)
            future = pool.submit(client.wait, self.root, "pr/7", 5)
            until(lambda: client.status(self.root)["waiting"] == 1)
            with closing(Store(self.root, decode)) as store:
                project(records(SAMPLE), store)
            result = future.result(timeout=3)
            self.assertEqual(result["generation"], replies[0]["generation"])
            self.assertEqual(result["delivery"]["signal"]["pr"], 7)

    def test_crash_before_ack_preserves_token(self):
        with closing(Store(self.root, decode)) as store:
            project(records(SAMPLE), store)
        with subprocess.Popen(
            [sys.executable, "-I", "-m", "aos.worker", str(self.root)]
        ) as process:
            try:
                until(lambda: client.status(self.root)["state"] == "running")
                first = client.wait(self.root, "pr/7", 0)
            finally:
                process.kill()
        second = client.wait(self.root, "pr/7", 0)
        self.assertNotEqual(first["generation"], second["generation"])
        self.assertEqual(first["delivery"], second["delivery"])

    def test_initial_waiter_dies_and_service_keeps_the_next_wait(self):
        child = subprocess.Popen(
            [sys.executable, "-I", "-S", client.__file__, str(self.root), "pr/9", "10"]
        )
        try:
            until(lambda: client.status(self.root).get("waiting") == 1)
            generation = client.status(self.root)["generation"]
            with ThreadPoolExecutor(1) as pool:
                future = pool.submit(client.wait, self.root, "pr/7", 5)
                until(lambda: client.status(self.root)["waiting"] == 2)
                child.kill()
                child.wait()
                until(lambda: client.status(self.root)["waiting"] == 1)
                self.assertEqual(client.status(self.root)["generation"], generation)
                client.request(self.root, "stop")
                with self.assertRaisesRegex(OSError, "watcher stopped"):
                    future.result(timeout=2)
        finally:
            child.kill()
            child.wait()

    def test_shared_refresh_reads_each_scope_once(self):
        with closing(Store(self.root, decode)) as store:
            project(records(SAMPLE), store)
            watcher = server.Watcher(store)
            first, other, again = Future(), Future(), Future()
            watcher.waits = {first: "pr/7", other: "pr/8", again: "pr/7"}
            with (
                patch.object(store, "wait", wraps=store.wait) as read,
                patch.object(store, "counts", wraps=store.counts) as counts,
            ):
                watcher.refresh()
                watcher.refresh()
                self.assertEqual(read.call_count, 2)
                counts.assert_called_once()
            self.assertEqual(first.result(timeout=0), again.result(timeout=0))
            self.assertFalse(other.done())

    def test_inflight_wait_recovers_after_crash(self):
        with ThreadPoolExecutor(1) as pool:
            with subprocess.Popen(
                [sys.executable, "-I", "-m", "aos.worker", str(self.root)]
            ) as process:
                try:
                    until(lambda: client.status(self.root)["state"] == "running")
                    generation = client.status(self.root)["generation"]
                    future = pool.submit(client.wait, self.root, "pr/7", 5)
                    until(lambda: client.status(self.root)["waiting"] == 1)
                finally:
                    process.kill()
            with closing(Store(self.root, decode)) as store:
                project(records(SAMPLE), store)
            result = future.result(timeout=3)
            self.assertNotEqual(result["generation"], generation)
            self.assertEqual(result["delivery"]["signal"]["pr"], 7)

    def test_busy_writer_does_not_block_other_clients(self):
        client.ensure(self.root)
        with ThreadPoolExecutor(1) as pool, closing(Store(self.root, decode)) as store:
            store.db.execute("BEGIN EXCLUSIVE")
            future = pool.submit(client.wait, self.root, "pr/7", 5)
            until(lambda: client.status(self.root)["waiting"] == 1)
            with self.assertRaisesRegex(OSError, "state read failed"):
                client.wait(self.root, "pr/8", 0)
            store.db.rollback()
            project(records(SAMPLE), store)
            self.assertEqual(future.result(timeout=3)["delivery"]["signal"]["pr"], 7)
