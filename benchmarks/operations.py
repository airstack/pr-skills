"""Measure an open SDK, isolated workspaces, full durability and real transactions."""

import json
import tempfile
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter_ns

from aos.core.api import Caller
from aos.plugins.capture.metrics import distribution
from aos.sdk import connect


def measure(samples, call):
    times = []
    for index in range(samples):
        start = perf_counter_ns()
        result = call(index)
        times.append((perf_counter_ns() - start) // 1000)
        if result.exit_code:
            raise RuntimeError(result.code)
    return distribution(times)


def run(history):
    with ExitStack() as stack:
        root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        operator = stack.enter_context(connect(root))
        bind = operator.call(
            "seat.bind",
            {"seat": "d", "execution": "run", "role": "director", "identity": "demo"},
        )
        if bind.exit_code:
            raise RuntimeError(bind.code)
        sdk = stack.enter_context(connect(root, Caller("d", "run"), history=history))

        def complete(n):
            return sdk.call(
                "protocol.complete", {"generation": n, "digest": f"{n:040x}"}
            )

        writes = measure(250, lambda i: complete(i + 1))
        before = sdk.store.db.total_changes
        retries = measure(250, lambda _: complete(250))
        reads = measure(250, lambda _: sdk.call("protocol.current", {}))
        after = sdk.store.db.total_changes
        return {
            "history": history,
            "writes_us": writes,
            "retries_us": retries,
            "reads_us": reads,
            "repeat_state_changes": after - before,
            "diagnostic_drops": sdk.store.history.dropped,
            "open_bytes": {p.name: p.stat().st_size for p in root.iterdir()},
        }


if __name__ == "__main__":
    for enabled in (False, True):
        print(json.dumps(run(enabled)))
