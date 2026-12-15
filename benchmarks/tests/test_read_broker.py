"""The offline read broker counts only what the host received and checked (#199). No Docker or model."""

import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import read_broker as rb
import tool_probe as probe

A, B = probe.ROLE, probe.PROTOCOL
FILES = {A: b"".join(b"line %03d --seat a\n" % i for i in range(40)), B: b"protocol --seat b\n" * 8 + b"end"}
LIMITS = probe.LIMITS


def worker(tmp_path):
    return subprocess.Popen(
        [sys.executable, "-IS", str(probe.WORKER)],
        cwd=tmp_path,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    )


@pytest.fixture
def session(tmp_path):
    proc = worker(tmp_path)
    broker = rb.Broker(proc, FILES, LIMITS, 10)
    yield broker
    proc.kill()
    proc.wait()
    proc.stdin.close()
    proc.stdout.close()


class Fake:
    """A worker double. reply(request) returns the bytes to write back, or None for no reply."""

    def __init__(self, reply):
        self.read_fd, self.write_fd = os.pipe()
        self.stdout = os.fdopen(self.read_fd, "rb")
        self.sent = []
        fake = self

        class In:
            def write(self, data):
                request = json.loads(data)
                fake.sent.append(request)
                out = b'{"ready":true}\n' if "op" not in request and "id" not in request else reply(request)
                if out:
                    # A thread lets a reply exceed the pipe buffer, as a flooding worker would.
                    threading.Thread(target=os.write, args=(fake.write_fd, out), daemon=True).start()

            def flush(self):
                pass

        self.stdin = In()


def honest(request):
    """Reply like the real worker, from the host's own fixture."""
    if request["op"] == "read":
        data = FILES[request["path"]][request["start"] : request["start"] + request["length"]]
        eof = request["start"] + len(data) >= len(FILES[request["path"]])
        return json.dumps(dict(id=request["id"], data=base64.b64encode(data).decode(), eof=eof)).encode() + b"\n"
    return None


def test_scripted_session(session):
    for op, args in probe.SCRIPT:
        session.call(op, **args)
    counts = rb.accounting(session.calls, FILES, LIMITS["resultBytes"])
    assert {k: counts[k] for k in probe.EXPECTED} == probe.EXPECTED
    hits = sum(line.count(b"--seat") for line in b"".join(FILES.values()).split(b"\n"))
    assert counts["searches"] == 1 and counts["searchBytes"] == 16 * len(b"line 000 --seat a") and hits > 16
    assert counts["otherBytes"] == len(A) + len(B) and counts["truncatedReads"] == 0
    assert counts["deliveredBytes"] == 320 + counts["searchBytes"] + counts["otherBytes"]
    # Evidence holds allowlisted paths, fixed categories and numbers. No content leaves the broker.
    assert [c["path"] for c in session.calls] == ["fixture", "fixture", A, A, "outside", B]
    assert [c["status"] for c in session.calls] == ["ok", "ok", "ok", "ok", "denied", "ok"]
    allowed = {"id", "op", "path", "status", "bytes", "ms", "range", "truncated"}
    assert all(set(c) <= allowed for c in session.calls)
    assert session.calls[3]["range"] == [64, 128] and session.calls[4]["bytes"] == 0
    session.end()
    assert session.proc.wait(timeout=5) == 0


def test_short_and_empty_reads(session):
    end = len(FILES[B])
    short = session.call("read", path=B, start=end - 3, length=64)
    empty = session.call("read", path=B, start=end + 10, length=8)
    assert short["bytes"] == 3 and short["truncated"] and empty["status"] == "ok" and empty["bytes"] == 0
    counts = rb.accounting(session.calls, FILES, LIMITS["resultBytes"])
    assert counts["reads"] == 1 and counts["truncatedReads"] == 1 and counts["returnedBytes"] == 3


@pytest.mark.parametrize(
    "op, args, status",
    [
        ("read", dict(path="../.git/config", start=0, length=8), "denied"),
        ("read", dict(path="/etc/passwd", start=0, length=8), "denied"),
        ("read", dict(path=".agents/skills/pr-implementer/../../../x", start=0, length=8), "denied"),
        ("read", dict(path=["x"], start=0, length=8), "denied"),
        ("read", dict(path=A, start=-1, length=8), "invalid"),
        ("read", dict(path=A, start=True, length=8), "invalid"),
        ("read", dict(path=A, start=0, length=0), "invalid"),
        ("read", dict(path=A, start=0, length=LIMITS["resultBytes"] + 1), "invalid"),
        ("read", dict(path=A, start=0), "invalid"),
        ("search", dict(pattern=""), "invalid"),
        ("search", dict(pattern="x" * 65), "invalid"),
        ("search", dict(pattern="a\nb"), "invalid"),
        ("list", dict(path=A), "invalid"),
        ("exec", dict(argv=["sh"]), "invalid"),
    ],
)
def test_refused_before_dispatch(op, args, status):
    fake = Fake(honest)
    broker = rb.Broker(fake, FILES, LIMITS, 5)
    row = broker.call(op, **args)
    assert row["status"] == status and row["bytes"] == 0 and len(fake.sent) == 1
    assert row["path"] in (A, "outside", "fixture", "request")
    assert rb.accounting(broker.calls, FILES, LIMITS["resultBytes"])["refused"] == 1


def test_worker_refuses_on_its_own(tmp_path):
    """The worker fails closed even when the host check is bypassed."""
    proc = worker(tmp_path)
    (tmp_path / "secret").write_text("canary")
    proc.stdin.write(json.dumps({A: base64.b64encode(b"data").decode()}).encode() + b"\n")
    proc.stdin.flush()
    assert json.loads(proc.stdout.readline()) == {"ready": True}
    requests = [
        dict(id=1, op="read", path="../secret", start=0, length=8),
        dict(id=2, op="read", path="/etc/passwd", start=0, length=8),
        dict(id=3, op="read", path="fixture/../secret", start=0, length=8),
        dict(id=4, op="read", path=A, start=0, length=65537),
        dict(id=5, op="exec", argv=["sh"]),
        dict(id=6, op="list", extra=1),
    ]
    replies = []
    for r in requests:
        proc.stdin.write(json.dumps(r).encode() + b"\n")
        proc.stdin.flush()
        replies.append(json.loads(proc.stdout.readline()))
    assert [r["error"] for r in replies] == ["path", "path", "path", "request", "request", "request"]
    assert all(set(r) == {"id", "error"} for r in replies)
    # An oversized line ends the session.
    proc.stdin.write(b"x" * 2000 + b"\n")
    proc.stdin.flush()
    assert json.loads(proc.stdout.readline()) == {"error": "request"}
    assert proc.wait(timeout=5) == 0
    proc.stdin.close()
    proc.stdout.close()
    assert sorted(p.name for p in tmp_path.iterdir()) == ["fixture", "secret"]


def test_worker_rejects_unsafe_setup(tmp_path):
    for setup in ({"../x": ""}, {"/x": ""}, {"a//b": ""}, {}):
        proc = subprocess.run(
            [sys.executable, "-IS", str(probe.WORKER)],
            cwd=tmp_path,
            input=json.dumps(setup).encode() + b"\n",
            capture_output=True,
            timeout=10,
        )
        assert proc.returncode and not proc.stdout and not (tmp_path / "fixture").exists()


def test_call_limit_before_dispatch():
    fake = Fake(honest)
    broker = rb.Broker(fake, FILES, LIMITS, 5)
    for _ in range(LIMITS["brokerCalls"]):
        broker.call("read", path=A, start=0, length=1)
    with pytest.raises(rb.Stop) as e:
        broker.call("read", path=A, start=0, length=1)
    assert (e.value.kind, e.value.reason) == ("limit", "brokerCalls") and len(fake.sent) == 13


def test_byte_limit_before_dispatch():
    fake = Fake(honest)
    broker = rb.Broker(fake, FILES, dict(LIMITS, brokerBytes=100), 5)
    broker.call("read", path=A, start=0, length=64)
    with pytest.raises(rb.Stop) as e:
        broker.call("read", path=A, start=0, length=64)
    assert (e.value.kind, e.value.reason) == ("limit", "brokerBytes") and len(fake.sent) == 2


def reply(**fields):
    return lambda r: json.dumps(dict(id=r["id"], **fields)).encode() + b"\n"


@pytest.mark.parametrize(
    "handler, reason",
    [
        (reply(data=base64.b64encode(b"forged").decode(), eof=False), "content"),
        (reply(data=base64.b64encode(FILES[A][:8]).decode(), eof=True), "content"),
        (reply(data="not base64!", eof=False), "content"),
        (reply(data=base64.b64encode(FILES[A][:8]).decode(), eof=False, note="x"), "content"),
        (lambda r: honest(dict(r, id=r["id"] + 1)), "sequence"),
        (reply(error="secret text"), "reply"),
        (lambda r: b"[]\n", "reply"),
        (lambda r: b"{not json\n", "reply"),
        (lambda r: b"x" * 200000, "flood"),
    ],
)
def test_broken_replies_are_instrumentation(handler, reason):
    broker = rb.Broker(Fake(handler), FILES, LIMITS, 5)
    with pytest.raises(rb.Stop) as e:
        broker.call("read", path=A, start=0, length=8)
    assert (e.value.kind, e.value.reason) == ("instrument", reason)
    assert broker.calls[-1]["status"] == "pending"


def test_forged_search_and_list():
    hits = [dict(path=A, line=1, text=base64.b64encode(b"line 000 --seat a").decode())]
    for op, args, handler in [
        ("search", dict(pattern="--seat"), reply(hits=hits, truncated=False)),
        ("list", {}, reply(paths=[A, B, "../secret"])),
    ]:
        with pytest.raises(rb.Stop) as e:
            rb.Broker(Fake(handler), FILES, LIMITS, 5).call(op, **args)
        assert e.value.kind == "instrument"


def test_worker_error_is_recorded_without_text():
    broker = rb.Broker(Fake(reply(error="file")), FILES, LIMITS, 5)
    row = broker.call("read", path=A, start=0, length=8)
    assert row["status"] == "error" and row["bytes"] == 0
    assert rb.accounting(broker.calls, FILES, LIMITS["resultBytes"])["reads"] == 0


def test_deadline_and_closed_pipe():
    start = time.monotonic()
    with pytest.raises(rb.Stop) as e:
        rb.Broker(Fake(lambda r: None), FILES, LIMITS, 0.2).call("read", path=A, start=0, length=8)
    assert (e.value.kind, e.value.reason) == ("limit", "seconds") and time.monotonic() - start < 5
    fake = Fake(lambda r: None)
    broker = rb.Broker(fake, FILES, LIMITS, 5)
    os.close(fake.write_fd)
    with pytest.raises(rb.Stop) as e:
        broker.call("read", path=A, start=0, length=8)
    assert (e.value.kind, e.value.reason) == ("instrument", "closed")
