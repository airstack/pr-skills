"""Exercise bounded retirement with temporary SDK state and no external services."""

import json
import tempfile
from pathlib import Path
from time import perf_counter_ns

from aos.core.api import Caller
from aos.plugins.capture.metrics import distribution
from aos.sdk import connect

SEATS = 128
BATCH = 8


def call(actor, operation, **payload):
    result = actor.call(operation, payload)
    if result.exit_code:
        raise RuntimeError(result.code)
    return result.data


def seed(root, op):
    call(op, "seat.bind", role="director", identity="d", seat="d", execution="run")
    with connect(root, Caller("d", "run")) as director:
        for n in range(SEATS):
            sid = f"o-{n}"
            execution = f"run-{sid}"
            call(
                director,
                "seat.bind",
                role="owner",
                seat=sid,
                identity=sid,
                parent="d",
                execution=execution,
                route=f"local/{sid}/" + "x" * 128,
                model="example",
                effort="high",
            )
            with connect(root, Caller(sid, execution)) as actor:
                call(actor, "protocol.complete", generation=1, digest="a" * 40)
            call(director, "seat.retire", seat=sid, execution=execution)


def size(root, db):
    def scalar(sql):
        return db.execute(sql).fetchone()[0]

    return {
        "resource_bytes": scalar("SELECT sum(length(body)) FROM resource"),
        "receipt_bytes": scalar(
            "SELECT sum(length(key)+coalesce(length(refs)+length(result),0)) FROM receipt"
        ),
        "allocated_bytes": scalar("PRAGMA page_count") * scalar("PRAGMA page_size"),
        "free_pages": scalar("PRAGMA freelist_count"),
        "open_bytes": sum(p.stat().st_size for p in root.glob("state.sqlite*")),
    }


def run():
    with tempfile.TemporaryDirectory() as tmp, connect(Path(tmp)) as op:
        root = Path(tmp)
        seed(root, op)
        before = size(root, op.store.db)
        preview, apply = [], []
        saved = 0
        for n in range(0, SEATS, BATCH):
            seats = [f"o-{idx}" for idx in range(n, n + BATCH)]
            start = perf_counter_ns()
            plan = call(op, "retention.preview", seats=seats)
            mid = perf_counter_ns()
            actual = call(op, "retention.apply", seats=seats, digest=plan["digest"])
            end = perf_counter_ns()
            if actual != plan:
                raise RuntimeError("preview mismatch")
            preview.append((mid - start) // 1000)
            apply.append((end - mid) // 1000)
            saved += actual["before_bytes"] - actual["after_bytes"]
        after = size(root, op.store.db)
        if saved != before["resource_bytes"] - after["resource_bytes"]:
            raise RuntimeError("retention accounting mismatch")
        return {
            "seats": SEATS,
            "batch": BATCH,
            "before": before,
            "after": after,
            "preview_us": distribution(preview),
            "apply_us": distribution(apply),
        }


if __name__ == "__main__":
    print(json.dumps(run()))
