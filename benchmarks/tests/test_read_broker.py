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
        bufsize=0,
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
    """A worker double on real pipes. reply(request) returns the bytes to write back, or None.

    With stall set, nothing ever reads the host's writes, as a hung worker would behave.
    """

    def __init__(self, reply, stall=False, ready=b'{"ready":true}\n'):
        read_in, write_in = os.pipe()
        self.read_fd, self.write_fd = os.pipe()
        self.stdin = os.fdopen(write_in, "wb", buffering=0)
        self.stdout = os.fdopen(self.read_fd, "rb", buffering=0)
        self.sent, self.code = [], 0
        if not stall:
            threading.Thread(target=self.serve, args=(os.fdopen(read_in, "rb"), reply, ready), daemon=True).start()

    def serve(self, requests, reply, ready):
        for line in requests:
            request = json.loads(line)
            self.sent.append(request)
            out = ready if "op" not in request and "id" not in request else reply(request)
            if out:
                # A thread lets a reply exceed the pipe buffer, as a flooding worker would.
                threading.Thread(target=os.write, args=(self.write_fd, out), daemon=True).start()
        os.close(self.write_fd)

    def wait(self, timeout=None):
        return self.code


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
    session.limits = dict(LIMITS, brokerBytes=3)  # Only bytes available before EOF count.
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


def test_stalled_large_setup_hits_the_deadline():
    """A worker that never reads its setup cannot block the host past the session deadline."""
    big = {A: b"x" * (1 << 20)}
    start = time.monotonic()
    with pytest.raises(rb.Stop) as e:
        rb.Broker(Fake(None, stall=True), big, LIMITS, 0.3)
    assert (e.value.kind, e.value.reason) == ("limit", "seconds") and time.monotonic() - start < 5


def test_large_setup_reaches_a_real_worker(tmp_path):
    big = {A: b"y" * 300000 + b"\n", B: FILES[B]}
    proc = worker(tmp_path)
    try:
        broker = rb.Broker(proc, big, LIMITS, 10)
        assert broker.call("read", path=A, start=299990, length=64)["bytes"] == 11
        broker.end()
        assert proc.returncode == 0
    finally:
        proc.kill()
        proc.wait()


@pytest.mark.parametrize("ready", [b'{"ready":1}\n', b'{"ready":"true"}\n', b'{"ready":true,"x":1}\n', b"[]\n"])
def test_invalid_ready_is_instrumentation(ready):
    with pytest.raises(rb.Stop) as e:
        rb.Broker(Fake(honest, ready=ready), FILES, LIMITS, 5)
    assert (e.value.kind, e.value.reason) == ("instrument", "setup" if ready != b"[]\n" else "reply")


@pytest.mark.parametrize(
    "handler, reason",
    [
        (lambda r: honest(dict(r, id=True)), "sequence"),
        (lambda r: honest(dict(r, id=1.0)), "sequence"),
        (lambda r: honest(dict(r, id=None)), "sequence"),
        (reply(error=["file"]), "reply"),
        (reply(error=1), "reply"),
        (reply(error={"file": 1}), "reply"),
        (lambda r: honest(r) + honest(r), "trailing"),
    ],
)
def test_bad_ids_errors_and_extra_frames(handler, reason):
    broker = rb.Broker(Fake(handler), FILES, LIMITS, 5)
    with pytest.raises(rb.Stop) as e:
        broker.call("read", path=A, start=0, length=8)
    assert (e.value.kind, e.value.reason) == ("instrument", reason)


def test_ready_with_extra_frame_is_instrumentation():
    with pytest.raises(rb.Stop) as e:
        rb.Broker(Fake(honest, ready=b'{"ready":true}\n{"ready":true}\n'), FILES, LIMITS, 5)
    assert (e.value.kind, e.value.reason) == ("instrument", "trailing")


def test_late_frame_is_caught_before_the_next_dispatch():
    fake = None

    def late(request):
        threading.Timer(0.05, os.write, args=(fake.write_fd, b'{"id":2,"error":"file"}\n')).start()
        return honest(request)

    fake = Fake(late)
    broker = rb.Broker(fake, FILES, LIMITS, 5)
    broker.call("read", path=A, start=0, length=8)
    time.sleep(0.3)
    with pytest.raises(rb.Stop) as e:
        broker.call("read", path=A, start=0, length=8)
    assert (e.value.kind, e.value.reason) == ("instrument", "trailing") and len(fake.sent) == 2


def test_shutdown_rejects_output_after_end():
    fake = Fake(lambda r: b'{"id":2}\n' if r == {"op": "end"} else honest(r))
    broker = rb.Broker(fake, FILES, LIMITS, 5)
    with pytest.raises(rb.Stop) as e:
        broker.end()
    assert (e.value.kind, e.value.reason) == ("instrument", "trailing")


def test_shutdown_keeps_the_deadline():
    """A worker that keeps its output open or never exits stops the sample at the session deadline."""

    class Hung(Fake):
        def wait(self, timeout=None):
            time.sleep(timeout)
            raise subprocess.TimeoutExpired("worker", timeout)

    fake = Hung(honest)
    broker = rb.Broker(fake, FILES, LIMITS, 0.5)
    start = time.monotonic()
    with pytest.raises(rb.Stop) as e:
        broker.end()
    assert (e.value.kind, e.value.reason) == ("limit", "seconds") and time.monotonic() - start < 5
    assert fake.stdin.closed
    fake = Fake(honest)
    fake.code = 3
    with pytest.raises(rb.Stop) as e:
        rb.Broker(fake, FILES, LIMITS, 5).end()
    assert (e.value.kind, e.value.reason) == ("instrument", "exit")


def test_open_output_after_end_hits_the_deadline():
    fake = Fake(honest)
    held = os.dup(fake.write_fd)  # The worker side never closes its output.
    try:
        broker = rb.Broker(fake, FILES, LIMITS, 0.5)
        with pytest.raises(rb.Stop) as e:
            broker.end()
        assert (e.value.kind, e.value.reason) == ("limit", "seconds")
    finally:
        os.close(held)


@pytest.mark.parametrize(
    "op, args, limits, reason",
    [
        ("search", dict(pattern="--seat"), dict(resultBytes=16 * 17 - 1), "resultBytes"),
        ("search", dict(pattern="--seat"), dict(brokerBytes=16 * 17 - 1), "brokerBytes"),
        ("list", {}, dict(resultBytes=len(A) + len(B) - 1), "resultBytes"),
        ("list", {}, dict(brokerBytes=len(A) + len(B) - 1), "brokerBytes"),
    ],
)
def test_search_and_list_budgets_before_dispatch(op, args, limits, reason):
    fake = Fake(honest)
    broker = rb.Broker(fake, FILES, dict(LIMITS, **limits), 5)
    with pytest.raises(rb.Stop) as e:
        broker.call(op, **args)
    assert (e.value.kind, e.value.reason) == ("limit", reason) and len(fake.sent) == 1 and broker.calls == []


def test_exact_search_and_list_budgets_fit(tmp_path):
    exact = dict(LIMITS, resultBytes=16 * 17, brokerBytes=16 * 17 + len(A) + len(B))
    proc = worker(tmp_path)
    try:
        broker = rb.Broker(proc, FILES, exact, 10)
        assert broker.call("search", pattern="--seat")["bytes"] == 16 * 17
        assert broker.call("list")["bytes"] == len(A) + len(B)
        with pytest.raises(rb.Stop) as e:
            broker.call("list")
        assert e.value.reason == "brokerBytes"
    finally:
        proc.kill()
        proc.wait()


def test_fixture_blobs_keep_exact_bytes():
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=probe.ROOT, text=True).strip()
    data = probe.blob(sha, "pr-skills.json")
    assert data == subprocess.check_output(["git", "cat-file", "blob", f"{sha}:pr-skills.json"], cwd=probe.ROOT)
    assert data.endswith(b"\n")
