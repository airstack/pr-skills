"""The hub holds a job only while its local caller is waiting."""

import threading
import time

from aos.host.projects import save
from . import read

OPS = ("thread_status", "thread_list", "thread_send")


class Jobs:
    def __init__(self):
        self.changed = threading.Condition()
        self.pending = {}
        self.latest = {}

    def submit(self, machine, job):
        if job["op"] not in OPS:
            raise ValueError
        end = time.monotonic() + job["timeout"]
        with self.changed:
            ident = job["id"]
            if ident in self.pending:
                return 409, dict(error="uncertain")
            item = self.pending[ident] = dict(job=job, machine=machine["id"], generation=machine["generation"],
                                               end=end, sent=False, answer=None)
            self.changed.notify_all()
            try:
                self.changed.wait_for(lambda: item["answer"], max(0, end-time.monotonic()))
                if item["answer"]:
                    return item["answer"]
                if item["sent"] and job["op"] == "thread_send":
                    return 409, dict(error="uncertain")
                return 503, dict(error="unreachable")
            finally:
                del self.pending[ident]

    def receive(self, machine, results, sequence=None):
        with self.changed:
            if sequence is not None:
                self.latest[machine["id"]] = machine["generation"], sequence
                self.changed.notify_all()
            for result in results:
                item = self.pending.get(result["id"])
                if item and item["sent"] and item["machine"] == machine["id"] and item["generation"] == machine["generation"]:
                    item["answer"] = result["status"], result["body"]
                    self.changed.notify_all()

    def poll(self, machine, sequence, stopping):
        end = time.monotonic() + 10
        with self.changed:
            while not stopping.is_set() and time.monotonic() < end:
                if self.latest[machine["id"]] != (machine["generation"], sequence):
                    return
                for item in self.pending.values():
                    left = item["end"] - time.monotonic()
                    if (item["machine"] == machine["id"] and not item["sent"] and left > 0
                            and item["generation"] == machine["generation"]):
                        item["sent"] = True
                        return item["job"] | dict(generation=machine["generation"], timeout=left)
                self.changed.wait(max(0, end-time.monotonic()))


class Runner:
    def __init__(self, root, transport=None):
        self.path = root / "sends.json"
        self.sends = read(self.path, {})
        self.transport = transport
        self.lock = threading.Lock()

    def reserve(self, ident, execution):
        if ident in self.sends:
            return False
        archive = self.path.with_suffix(".bits")
        if archive.exists() or len(self.sends) >= 4096:
            # Retire in batches. False positives mean uncertain, never another send.
            import hashlib
            import mmap
            import os
            from aos.core.content import sync_dir

            def bits(value):
                digest = hashlib.sha256(value.encode()).digest()
                for p in range(0, 32, 4):
                    yield divmod(int.from_bytes(digest[p:p+4]) % (8*size), 8)

            size = 4 << 20
            fd = os.open(archive, os.O_RDWR | os.O_CREAT, 0o600)
            with os.fdopen(fd, "r+b") as file:
                file.truncate(size)
                with mmap.mmap(fd, size) as data:
                    if all(data[i] & 1 << bit for i, bit in bits(ident)):
                        return False
                    if len(self.sends) >= 4096:
                        for value in self.sends:
                            for i, bit in bits(value):
                                data[i] |= 1 << bit
                        data.flush()
                        os.fsync(fd)
                        sync_dir(archive.parent)
                        self.sends.clear()
        self.sends[ident] = execution
        save(self.path, self.sends)
        return True

    def run(self, job, generation, remaining):
        from aos.integrations.t3.transport import T3Error, ThreadNotFound

        if job["generation"] != generation or job["op"] not in OPS or remaining <= 0:
            return 503, dict(error="unreachable")
        end = time.monotonic() + remaining
        sending = job["op"] == "thread_send"
        if not self.transport:
            from aos.integrations.t3.threads import make_threads
            self.transport = make_threads({}).transport
        try:
            transport = self.transport
            args = job["args"]
            if isinstance(args, dict):
                args = ([args["project"]] if job["op"] == "thread_list" else
                        [args["thread"], args["text"]] if sending else [args["thread"]])
            if sending:
                with self.lock:
                    if not self.reserve(job["id"], job["execution"]):
                        return 409, dict(error="uncertain")
                if hasattr(transport, "for_wake"):
                    transport = transport.for_wake(end)
            left = end-time.monotonic()
            if left <= 0:
                return 503, dict(error="unreachable")
            return 200, dict(result=getattr(transport, job["op"])(*args, left))
        except ThreadNotFound:
            return 404, dict(error="thread_not_found")
        except T3Error as exc:
            return 502, dict(error=str(exc))
        except Exception as exc:
            return (409, dict(error="uncertain")) if sending else (502, dict(error=str(exc)))
