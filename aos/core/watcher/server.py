"""One local watcher per offline workspace. Serve waiters from a shared change check."""

import asyncio
import fcntl
import math
import os
import signal
import sqlite3
from contextlib import closing
from pathlib import Path
from time import monotonic
from uuid import uuid4

import msgspec

from ..api import Refused
from ..contracts import WatchRequest
from ..store import Store
from .client import VERSION, socket_path

IDLE = 60
TICK = 0.2
STOPPED = {"error": "watcher stopped. Check the source manually."}
READ_ERROR = {"error": "state read failed"}


def busy(exc):
    return (getattr(exc, "sqlite_errorcode", 0) & 255) in (
        sqlite3.SQLITE_BUSY,
        sqlite3.SQLITE_LOCKED,
    )


def answer(delivery, counts):
    return {"delivery": delivery, "pending": counts, "history_drops": 0}


class Watcher:
    def __init__(self, store):
        self.store = store
        self.generation = uuid4().hex
        self.clients = set()
        self.waits = {}
        self.stop = asyncio.Event()
        self.last = monotonic()
        self.version = None
        self.sources = None

    def resolve(self, result):
        for future in self.waits:
            if not future.done():
                future.set_result(result)

    def lookup(self, target):
        if isinstance(target, tuple):
            return self.store.wait(*target)
        return self.store.wait(target)

    def manual(self, target):
        return self.store.manual(target[1] if isinstance(target, tuple) else None)

    def refresh(self):
        """Share lookups for one version change. Never reuse a result on a new arm."""
        version = self.store.db.execute("PRAGMA data_version").fetchone()[0]
        if version == self.version:
            return
        if self.store.manual():
            self.resolve(
                {
                    "delivery": None,
                    "mode": "manual",
                    "next": "Check sources manually.",
                }
            )
            self.stop.set()
            return
        ready = {}
        counts = None
        for future, scope in self.waits.items():
            if future.done():
                continue
            if self.manual(scope):
                future.set_result(
                    {
                        "delivery": None,
                        "mode": "manual",
                        "next": "Check the board, inbox and PRs directly.",
                    }
                )
                continue
            if scope not in ready:
                try:
                    delivery = self.lookup(scope)
                except Refused as exc:
                    ready[scope] = {"error": str(exc)}
                except ValueError:
                    # An undecodable hint is local to its scope.
                    ready[scope] = READ_ERROR
                else:
                    if delivery and counts is None:
                        counts = self.store.counts()
                    ready[scope] = answer(delivery, counts) if delivery else None
            if ready[scope]:
                future.set_result(ready[scope])
        # A read interrupted by a writer must retry, even at the same version.
        self.version = version

    async def observe(self):
        while not self.stop.is_set():
            await asyncio.sleep(TICK)
            if (
                not self.store.production
                and not self.clients
                and monotonic() - self.last >= IDLE
            ):
                self.stop.set()
                return
            if self.waits or self.store.production:
                try:
                    self.refresh()
                except sqlite3.Error as exc:
                    if not busy(exc):
                        self.resolve(READ_ERROR)

    async def pending(self, reader, scope, timeout):
        if self.stop.is_set():
            return STOPPED
        if self.manual(scope):
            return {
                "delivery": None,
                "mode": "manual",
                "next": "Check sources manually.",
            }
        deadline = monotonic() + timeout
        result = asyncio.get_running_loop().create_future()
        # Register before checking, even when another client is already waiting.
        self.waits[result] = scope
        disconnected = None
        try:
            try:
                delivery = self.lookup(scope)
                if delivery or timeout == 0:
                    return answer(delivery, self.store.counts())
            except sqlite3.Error as exc:
                if not busy(exc) or timeout == 0:
                    return READ_ERROR
                self.version = None
            disconnected = asyncio.create_task(reader.read(1))
            await asyncio.wait(
                [disconnected, result],
                timeout=max(0, deadline - monotonic()),
                return_when=asyncio.FIRST_COMPLETED,
            )
            if disconnected.done():
                return {}
            if result.done():
                return result.result()
            # The timeout can land between a commit and the next watcher tick.
            return answer(self.lookup(scope), self.store.counts())
        except Refused as exc:
            return {"error": str(exc)}
        except (sqlite3.Error, ValueError):
            return READ_ERROR
        finally:
            if disconnected is not None:
                disconnected.cancel()
            del self.waits[result]

    async def handle(self, reader, writer):
        self.clients.add(asyncio.current_task())
        try:
            req = msgspec.json.decode(
                await asyncio.wait_for(reader.readline(), 1), type=WatchRequest
            )
            if req.version != VERSION:
                response = {"error": "incompatible protocol"}
            elif req.op == "status":
                response = {
                    "state": "stopping" if self.stop.is_set() else "running",
                    "waiting": len(self.waits),
                    "sources": self.sources.status() if self.sources else {},
                }
            elif req.op == "stop" and req.caller is not None:
                response = {"error": "operator required"}
            elif req.op == "stop":
                self.stop.set()
                response = {"state": "stopping"}
            elif req.op == "wait":
                if (
                    not req.scope
                    or not math.isfinite(req.timeout)
                    or not 0 <= req.timeout <= 86400
                ):
                    response = {"error": "invalid wait"}
                else:
                    response = await self.pending(
                        reader,
                        (req.scope, req.caller) if req.caller else req.scope,
                        req.timeout,
                    )
            else:
                response = {"error": "unknown operation"}
            writer.write(
                msgspec.json.encode(
                    {"version": VERSION, "generation": self.generation, **response}
                )
                + b"\n"
            )
            await asyncio.wait_for(writer.drain(), 1)
        except (ValueError, ConnectionError, TimeoutError):
            pass
        finally:
            writer.close()
            self.clients.discard(asyncio.current_task())
            self.last = monotonic()

    async def serve(self, path):
        if path.is_socket():
            path.unlink()
        loop = asyncio.get_running_loop()
        loop.add_signal_handler(signal.SIGTERM, self.stop.set)
        async with await asyncio.start_unix_server(
            self.handle, path, limit=4096, backlog=256
        ) as listener:
            polls = self.sources.start() if self.sources else []
            task = asyncio.create_task(self.observe())
            shutdown = asyncio.create_task(self.stop.wait())
            await asyncio.wait([task, shutdown], return_when=asyncio.FIRST_COMPLETED)
            listener.close()
            self.stop.set()
            self.resolve(STOPPED)
            if self.clients:
                await asyncio.wait(list(self.clients), timeout=1.2)
            for poll in polls:
                poll.cancel()
            task.cancel()
            shutdown.cancel()
        path.unlink(missing_ok=True)


def run(root, decode, owner_fd=None, source_factory=None):
    # A spawned watcher inherits the launcher's exclusive lock across exec.
    # A foreground worker takes the same lock itself.
    lock_path = root / "owner.lock"
    with open(owner_fd if owner_fd is not None else lock_path, "a") as lock:
        if owner_fd is not None and not os.path.samestat(
            os.fstat(owner_fd), lock_path.stat()
        ):
            raise ValueError("wrong workspace lock")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with closing(Store(root, decode)) as store:
            store.db.execute("PRAGMA query_only=ON")
            # Never sleep on the event loop waiting for a writer.
            store.db.execute("PRAGMA busy_timeout=0")
            watcher = Watcher(store)
            if store.production:
                if source_factory is None:
                    raise ValueError("managed watcher needs a source registry")
                watcher.sources, release = source_factory(root, watcher.generation)

            async def serve():
                try:
                    await watcher.serve(Path(socket_path(root)))
                finally:
                    if store.production:
                        release()

            asyncio.run(serve())
