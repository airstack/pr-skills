"""Trusted host side of the offline read broker (#199).

The broker accepts a small typed request, checks it before dispatch and sends it to the
worker in the sample container over bounded stdio. It records each call before dispatch and
pairs the reply by ID. It checks every reply against its own copy of the fixture and counts
the bytes it would deliver. The container's own claims are never counted.
Evidence keeps allowlisted relative paths, fixed categories and numbers only.
"""

import base64
import binascii
import json
import os
import select
import subprocess
import time

from planning import require

PATTERN = 64
HITS = 16
SNIPPET = 160
ERRORS = {"request", "path", "file"}


class Stop(Exception):
    """The sample ends. kind is limit or instrument. reason is a fixed word."""

    def __init__(self, kind, reason):
        super().__init__(f"{kind}: {reason}")
        self.kind, self.reason = kind, reason


class Lines:
    """Move whole frames over the worker's pipes with a size cap and one absolute deadline."""

    def __init__(self, proc, deadline, clock=time.monotonic):
        self.out, self.fd, self.deadline, self.clock, self.buffer = (
            proc.stdin.fileno(),
            proc.stdout.fileno(),
            deadline,
            clock,
            b"",
        )
        os.set_blocking(self.out, False)

    def left(self):
        left = self.deadline - self.clock()
        if left <= 0:
            raise Stop("limit", "seconds")
        return left

    def write(self, data):
        """Write all of data before the deadline. A worker that stops reading cannot block the host."""
        view = memoryview(data)
        while view:
            if not select.select([], [self.out], [], self.left())[1]:
                raise Stop("limit", "seconds")
            try:
                view = view[os.write(self.out, view) :]
            except BlockingIOError:
                continue
            except OSError:
                raise Stop("instrument", "closed") from None

    def pending(self):
        """Take any output that is already waiting. The session is serialized, so there must be none."""
        while select.select([self.fd], [], [], 0)[0]:
            chunk = os.read(self.fd, 65536)
            if not chunk:
                break
            self.buffer += chunk
            if len(self.buffer) > 65536:
                break
        if self.buffer:
            raise Stop("instrument", "trailing")

    def read(self, limit):
        while b"\n" not in self.buffer:
            if len(self.buffer) > limit:
                raise Stop("instrument", "flood")
            if not select.select([self.fd], [], [], self.left())[0]:
                raise Stop("limit", "seconds")
            chunk = os.read(self.fd, 65536)
            if not chunk:
                raise Stop("instrument", "closed")
            self.buffer += chunk
        line, _, self.buffer = self.buffer.partition(b"\n")
        if len(line) > limit:
            raise Stop("instrument", "flood")
        if self.buffer:
            raise Stop("instrument", "trailing")
        return line

    def drain(self):
        """Read to end of file before the deadline. Any byte after the last reply is a trailing frame."""
        while True:
            if not select.select([self.fd], [], [], self.left())[0]:
                raise Stop("limit", "seconds")
            if not os.read(self.fd, 65536):
                return
            raise Stop("instrument", "trailing")


def decode(text):
    try:
        return base64.b64decode(text, validate=True) if type(text) is str else None
    except (binascii.Error, ValueError):
        return None


class Channel:
    """One serialized JSON-lines session with a worker under one absolute deadline.

    The read broker and the assigned-seat broker share it. Each frame is one JSON object.
    """

    def __init__(self, proc, seconds, clock=time.monotonic):
        self.proc, self.clock = proc, clock
        self.lines = Lines(proc, clock() + seconds, clock)

    def until(self, deadline):
        """Move the session's absolute deadline. Every later write and read stops there."""
        self.lines.deadline = deadline

    def send(self, value):
        self.lines.pending()
        self.lines.write(json.dumps(value).encode() + b"\n")

    def reply(self, cap):
        try:
            value = json.loads(self.lines.read(cap))
        except ValueError:
            raise Stop("instrument", "reply") from None
        if type(value) is not dict:
            raise Stop("instrument", "reply")
        return value

    def end(self):
        """Ask the worker to stop, close its input and require a clean exit within the same deadline."""
        self.send({"op": "end"})
        # The host never buffers worker input, so this close has nothing to flush and cannot block.
        self.proc.stdin.close()
        self.lines.drain()
        try:
            code = self.proc.wait(timeout=self.lines.left())
        except subprocess.TimeoutExpired:
            raise Stop("limit", "seconds") from None
        if code:
            raise Stop("instrument", "exit")


class Content:
    """Check typed list, read and search requests against the host's own copy of the files.

    The read broker and the assigned-seat broker share it. self.files maps each allowlisted
    relative path to its exact bytes. self.limits and self.delivered set the byte budget.
    """

    def budget(self, size):
        """Stop before dispatch when the exact host-side result would exceed a byte limit."""
        if size > self.limits["resultBytes"]:
            raise Stop("limit", "resultBytes")
        if self.delivered + size > self.limits["brokerBytes"]:
            raise Stop("limit", "brokerBytes")

    def check(self, op, args):
        """Return the normalized path or category, or a refusal reason. Nothing here dispatches."""
        if op == "list" and args == {}:
            self.budget(sum(len(p.encode()) for p in self.files))
            return "fixture", None
        if op == "read" and type(args) is dict and set(args) == {"path", "start", "length"}:
            path, start, length = args["path"], args["start"], args["length"]
            if type(path) is not str or path not in self.files:
                return "outside", "denied"
            if type(start) is not int or type(length) is not int or start < 0:
                return path, "invalid"
            if not 0 < length <= self.limits["resultBytes"]:
                return path, "invalid"
            self.budget(min(length, max(0, len(self.files[path]) - start)))
            return path, None
        if op == "search" and type(args) is dict and set(args) == {"pattern"}:
            p = args["pattern"]
            if not (type(p) is str and 0 < len(p) <= PATTERN and p.isascii() and p.isprintable()):
                return "fixture", "invalid"
            self.budget(sum(len(t) for _, _, t in self.expected_hits(p)[0]))
            return "fixture", None
        return "request", "invalid"

    def expected_hits(self, pattern):
        hits, truncated = [], False
        for path in sorted(self.files):
            for number, line in enumerate(self.files[path].split(b"\n"), 1):
                if pattern.encode() in line:
                    if len(hits) == HITS:
                        return hits, True
                    hits.append((path, number, line[:SNIPPET]))
        return hits, truncated

    def verify(self, op, args, reply):
        """Return (bytes delivered, range or None). Any mismatch with the fixture is instrumentation."""
        if op == "list":
            if set(reply) != {"id", "paths"} or reply["paths"] != sorted(self.files):
                raise Stop("instrument", "reply")
            return sum(len(p.encode()) for p in reply["paths"]), None
        if op == "read":
            data = decode(reply.get("data"))
            source = self.files[args["path"]]
            want = source[args["start"] : args["start"] + args["length"]]
            eof = args["start"] + len(want) >= len(source)
            if set(reply) != {"id", "data", "eof"} or data != want or reply["eof"] is not eof:
                raise Stop("instrument", "content")
            return len(data), [args["start"], len(data)]
        hits = reply.get("hits")
        if set(reply) != {"id", "hits", "truncated"} or type(hits) is not list:
            raise Stop("instrument", "reply")
        got = []
        for h in hits:
            if type(h) is not dict or set(h) != {"path", "line", "text"} or type(h["line"]) is not int:
                raise Stop("instrument", "reply")
            got.append((h["path"], h["line"], decode(h["text"])))
        want, truncated = self.expected_hits(args["pattern"])
        if got != want or reply["truncated"] is not truncated:
            raise Stop("instrument", "content")
        return sum(len(t) for _, _, t in got), None


class Broker(Content, Channel):
    """One serialized broker session for one sample."""

    def __init__(self, proc, files, limits, seconds, clock=time.monotonic):
        require(files and all(type(v) is bytes for v in files.values()), "fixture required")
        super().__init__(proc, seconds, clock)
        self.files, self.limits = dict(files), limits
        self.calls, self.delivered = [], 0
        # The reply cap covers base64 growth and JSON framing for one full result.
        self.cap = limits["resultBytes"] * 4 // 3 + HITS * 512 + 1024
        setup = {p: base64.b64encode(t).decode() for p, t in self.files.items()}
        self.send(setup)
        ready = self.reply(self.cap)
        if set(ready) != {"ready"} or ready["ready"] is not True:
            raise Stop("instrument", "setup")

    def call(self, op, **args):
        """Run one typed request. Return the evidence row. Raise Stop on a limit or broken trace."""
        if len(self.calls) >= self.limits["brokerCalls"]:
            raise Stop("limit", "brokerCalls")
        target, refused = self.check(op, args)
        row = dict(id=len(self.calls) + 1, op=op if op in ("list", "read", "search") else "other", path=target)
        row.update(status="pending", bytes=0, ms=0)
        self.calls.append(row)
        if refused:
            row["status"] = refused
            return row
        started = self.clock()
        self.send(dict(id=row["id"], op=op, **args))
        reply = self.reply(self.cap)
        row["ms"] = int((self.clock() - started) * 1000)
        if type(reply.get("id")) is not int or reply["id"] != row["id"]:
            raise Stop("instrument", "sequence")
        if set(reply) == {"id", "error"}:
            if type(reply["error"]) is not str or reply["error"] not in ERRORS:
                raise Stop("instrument", "reply")
            row["status"] = "error"
            return row
        size, span = self.verify(op, args, reply)
        if size > self.limits["resultBytes"]:
            raise Stop("limit", "resultBytes")
        if self.delivered + size > self.limits["brokerBytes"]:
            raise Stop("limit", "brokerBytes")
        self.delivered += size
        row.update(status="ok", bytes=size)
        if span:
            row.update(range=span, truncated=span[1] < args["length"])
        return row


def read_counts(reads, paths, limit):
    """Count each returned byte beyond the first delivery at that file offset."""
    ranges = {}
    total = 0
    for name, start, size in reads:
        require(
            name in paths and type(start) is int and start >= 0 and type(size) is int and 0 < size <= limit,
            "invalid read",
        )
        ranges.setdefault(name, []).append((start, start + size))
        total += size
    distinct = 0
    for spans in ranges.values():
        end = 0
        for left, right in sorted(spans):
            distinct += max(0, right - max(left, end))
            end = max(end, right)
    return dict(
        reads=len(reads),
        files=len(ranges),
        repeatedReads=len(reads) - len(ranges),
        returnedBytes=total,
        overlapBytes=total - distinct,
    )


def accounting(calls, paths, limit):
    """Summarize host evidence. Only successful reads with content count as explicit reads."""
    reads = [c for c in calls if c["op"] == "read" and c["status"] == "ok" and c["bytes"]]
    return dict(
        brokerCalls=len(calls),
        refused=sum(c["status"] in ("denied", "invalid") for c in calls),
        errors=sum(c["status"] == "error" for c in calls),
        **read_counts([(c["path"], *c["range"]) for c in reads], paths, limit),
        truncatedReads=sum(c["truncated"] for c in reads),
        searches=sum(c["op"] == "search" and c["status"] == "ok" for c in calls),
        searchBytes=sum(c["bytes"] for c in calls if c["op"] == "search"),
        otherBytes=sum(c["bytes"] for c in calls if c["op"] == "list"),
        deliveredBytes=sum(c["bytes"] for c in calls),
    )
