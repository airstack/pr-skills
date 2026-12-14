"""One private ledger per plan. Used by the Codex smoke runner and synthetic tests."""

import fcntl
import json
import os
from contextlib import contextmanager

from planning import load, read, require


@contextmanager
def exclusive(directory):
    with (directory / "lock").open("a") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def record(path, state):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w") as out:
        json.dump(state, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def dispatch(directory, names, verify, invoke, *, resume=False):
    """verify is a trusted host callback. Reserve before invoking, even on cancellation."""
    with exclusive(directory):
        data = load(directory)
        require(names and set(names) <= data["profiles"].keys(), "invalid slice")
        path = directory / "ledger.json"
        state = read(path) if path.exists() else {"spent": {}, "blocked": []}
        samples = [(str(i), s) for i, s in enumerate(data["samples"]) if s["profile"] in names]
        started = any(i in state["spent"] for i, _ in samples)
        require(started == resume, "wrong resume mode")
        for i, s in samples:
            provider = data["profiles"][s["profile"]]["provider"]
            if i in state["spent"] or provider in state["blocked"]:
                continue
            require(verify(directory.name, tuple(names), data["limits"]), "missing, cancelled or expired approval")
            state["spent"][i] = "uncertain"
            record(path, state)
            outcome = invoke(s)
            require(outcome in ("complete", "crash", "quota", "mismatch", "error"), "unknown outcome")
            state["spent"][i] = outcome
            if outcome in ("quota", "mismatch", "error"):
                state["blocked"].append(provider)
            record(path, state)
        return state
