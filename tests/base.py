from aos.plugins.inbox import Policy
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from aos.core.store import Store, create, uid, Failure
from aos.core import content, router, mail


def retry_fixture_writes(store):
    """Allow descheduled fixtures to replay only rolled-back transactions."""
    write = store.write

    def retry(handler, **kwargs):
        end = min(time.monotonic() + 5, kwargs.get("deadline", float("inf")))
        while True:
            try:
                return write(handler, **kwargs)
            except Failure as exc:
                # Store reports elapsed time or an interrupted SQLite statement.
                # Preserve injected failures and semantic limits such as page size.
                interrupted = (
                    getattr(exc.__cause__, "sqlite_errorcode", None)
                    == sqlite3.SQLITE_INTERRUPT
                )
                if (
                    exc.code != "BUDGET"
                    or not (interrupted or "elapsed" in exc.details)
                    or time.monotonic() >= end
                ):
                    raise

    store.write = retry


def settle(store, providers, policy, operation):
    from aos.core import sync
    from aos.host import sync as delivery

    deadline = time.monotonic() + 5
    while True:
        delivery.drain(store, providers, policy)
        attempt = sync.latest(store.db, operation)
        if attempt.status == "confirmed" or time.monotonic() >= deadline:
            return attempt
        time.sleep(0.01)


class Case(unittest.TestCase):
    def setUp(self):
        # A detached duty can still write history while the directory goes away.
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "p7"
        create(self.root, "p7")
        self.store = Store(self.root, "p7")
        self.store.routing = Policy()
        self.addCleanup(self.store.close)
        self.db = self.store.db
        self.db.executescript("""
            INSERT INTO seats(id) VALUES('a'),('b');
            INSERT INTO topics(id,address) VALUES('pr:1','pr:1');
            INSERT INTO subscriptions(topic,seat,condition,baseline) VALUES('pr:1','a','merged',0),('pr:1','b','merged',0);
        """)

    def send(self, subject=None, previous=0, body=b"private", store=None):
        subject = subject or uid()
        store = store or self.store
        store.routing = Policy()
        with content.publish(store, subject, previous, body, (b"attachment",)) as files:
            return store.write(
                lambda tx: router.message(
                    tx, subject, previous, "pr:1", files, mail.fixture_post("pr:1")
                )
            )
