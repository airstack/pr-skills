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
    """Read whole lines from a pipe with a size cap and an absolute deadline."""

    def __init__(self, stream, deadline, clock=time.monotonic):
        self.fd, self.deadline, self.clock, self.buffer = stream.fileno(), deadline, clock, b""

    def read(self, limit):
        while b"\n" not in self.buffer:
            if len(self.buffer) > limit:
                raise Stop("instrument", "flood")
            left = self.deadline - self.clock()
            if left <= 0 or not select.select([self.fd], [], [], left)[0]:
                raise Stop("limit", "seconds")
            chunk = os.read(self.fd, 65536)
            if not chunk:
                raise Stop("instrument", "closed")
            self.buffer += chunk
        line, _, self.buffer = self.buffer.partition(b"\n")
        if len(line) > limit:
            raise Stop("instrument", "flood")
        return line


def decode(text):
    try:
        return base64.b64decode(text, validate=True) if type(text) is str else None
    except (binascii.Error, ValueError):
        return None


class Broker:
    """One serialized broker session for one sample."""

    def __init__(self, proc, files, limits, seconds, clock=time.monotonic):
        require(files and all(type(v) is bytes for v in files.values()), "fixture required")
        self.proc, self.files, self.limits, self.clock = proc, dict(files), limits, clock
        self.lines = Lines(proc.stdout, clock() + seconds, clock)
        self.calls, self.delivered = [], 0
        # The reply cap covers base64 growth and JSON framing for one full result.
        self.cap = limits["resultBytes"] * 4 // 3 + HITS * 512 + 1024
        setup = {p: base64.b64encode(t).decode() for p, t in self.files.items()}
        self.send(setup)
        if self.reply() != {"ready": True}:
            raise Stop("instrument", "setup")

    def send(self, value):
        try:
            self.proc.stdin.write(json.dumps(value).encode() + b"\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError):
            raise Stop("instrument", "closed") from None

    def reply(self):
        try:
            value = json.loads(self.lines.read(self.cap))
        except ValueError:
            raise Stop("instrument", "reply") from None
        if type(value) is not dict:
            raise Stop("instrument", "reply")
        return value

    def end(self):
        self.send({"op": "end"})

    def check(self, op, args):
        """Return the normalized path or category, or a refusal reason. Nothing here dispatches."""
        if op == "list" and args == {}:
            return "fixture", None
        if op == "read" and set(args) == {"path", "start", "length"}:
            path, start, length = args["path"], args["start"], args["length"]
            if type(path) is not str or path not in self.files:
                return "outside", "denied"
            if type(start) is not int or type(length) is not int or start < 0:
                return path, "invalid"
            if not 0 < length <= self.limits["resultBytes"]:
                return path, "invalid"
            if self.delivered + length > self.limits["brokerBytes"]:
                raise Stop("limit", "brokerBytes")
            return path, None
        if op == "search" and set(args) == {"pattern"}:
            p = args["pattern"]
            ok = type(p) is str and 0 < len(p) <= PATTERN and p.isascii() and p.isprintable()
            return "fixture", None if ok else "invalid"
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
        reply = self.reply()
        row["ms"] = int((self.clock() - started) * 1000)
        if reply.get("id") != row["id"]:
            raise Stop("instrument", "sequence")
        if set(reply) == {"id", "error"}:
            if reply["error"] not in ERRORS:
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
