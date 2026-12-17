"""Compare paired 100-seat fleets with and without 10,000 compacted seats."""

import json
import tempfile
from contextlib import ExitStack
from pathlib import Path
from time import perf_counter_ns

from aos.core.api import Caller
from aos.plugins.capture.metrics import distribution
from aos.sdk import connect
from benchmarks.retention import BATCH, call, size


def bind(director, name):
    call(
        director,
        "seat.bind",
        role="owner",
        seat=name,
        identity=name,
        parent="d",
        execution="run-" + name,
        route="local/" + name,
        model="example",
        effort="high",
    )


def populate(op, director):
    for base in range(0, 10000, BATCH):
        seats = [f"past-{n}" for n in range(base, base + BATCH)]
        for sid in seats:
            bind(director, sid)
            call(director, "seat.retire", seat=sid, execution="run-" + sid)
        plan = call(op, "retention.preview", seats=seats)
        call(op, "retention.apply", seats=seats, digest=plan["digest"])


def run():
    with ExitStack() as stack:
        fleets = []
        for retired in (0, 10000):
            root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
            op = stack.enter_context(connect(root))
            call(
                op,
                "seat.bind",
                role="director",
                identity="d",
                seat="d",
                execution="run",
            )
            director = stack.enter_context(connect(root, Caller("d", "run")))
            for n in range(99):
                bind(director, f"active-{n}")
            if retired:
                populate(op, director)
            fleets.append(
                (root, director, {"retired": retired, "write_us": [], "status_us": []})
            )
        for n in range(1, 1101):
            for _, director, data in fleets[:: (-1 if n % 2 else 1)]:
                start = perf_counter_ns()
                call(director, "protocol.complete", generation=n, digest=f"{n:040x}")
                mid = perf_counter_ns()
                status = call(director, "project.status")
                end = perf_counter_ns()
                if sum(status["seats"].values()) != 100:
                    raise RuntimeError("unexpected active seat count")
                if n > 100:
                    data["write_us"].append((mid - start) // 1000)
                    data["status_us"].append((end - mid) // 1000)
        return [
            {
                "retired": d["retired"],
                "write_us": distribution(d["write_us"]),
                "status_us": distribution(d["status_us"]),
                "state": size(root, sdk.store.db),
            }
            for root, sdk, d in fleets
        ]


if __name__ == "__main__":
    print(json.dumps(run()))
