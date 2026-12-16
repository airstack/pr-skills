"""Small native checks for each OS. Use a new interpreter for lock competition."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

S = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(S))
import aos_seatrec as seats  # noqa: E402
import aos_state as state  # noqa: E402


def contender(path):
    code = """import sys, aos_seatrec
with open(sys.argv[1], 'a+b') as f:
    sys.exit(0 if aos_seatrec.acquire(f.fileno(), 0.05) else 1)
"""
    return subprocess.run([sys.executable, "-c", code, str(path)], cwd=S, timeout=10).returncode


def test_exclusion_and_close(tmp_path):
    lock = tmp_path / "lock"
    lock.write_bytes(b"existing contents")
    with lock.open("a+b") as f:
        assert seats.acquire(f.fileno())
        assert contender(lock) == 1
    assert contender(lock) == 0
    assert lock.read_bytes() == b"existing contents"


def test_board_releases_on_error(tmp_path):
    (tmp_path / "board").mkdir()
    path = tmp_path / "board/lock"
    with pytest.raises(RuntimeError), state.board_lock(tmp_path):
        assert contender(path) == 1
        raise RuntimeError
    assert contender(path) == 0


def test_timeout_and_indefinite_wait(monkeypatch):
    results = iter([False, False, True])
    monkeypatch.setattr(seats, "_try_lock", lambda _: next(results))
    assert not seats.acquire(-1)
    assert seats.acquire(-1, None)


def test_identity_and_unavailable_reader(monkeypatch):
    monkeypatch.setattr(os, "kill", lambda *_: pytest.fail("PID probe sent a signal"))
    rec = dict(pid=os.getpid(), pidStart=1, updated=seats.now_iso())
    if sys.platform.startswith("linux"):
        assert seats.state(rec) == "gone"
        assert seats.harness_process(os.getpid())[0] == os.getpid()
    else:
        assert seats.state(rec) == "unverified"
        assert seats.harness_process(os.getpid()) is None
