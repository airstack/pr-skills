"""Schedule independent blocking sources. Only a current generation can commit."""

import asyncio
from time import monotonic


class Sources:
    def __init__(self, callbacks):
        self.callbacks = callbacks
        self.health = {name: {"state": "starting", "failures": 0} for name in callbacks}

    async def poll(self, name, seconds, callback):
        health = self.health[name]
        while True:
            start = monotonic()
            health.setdefault("started", start)
            try:
                result = await asyncio.to_thread(callback)
                if getattr(result, "outcome", None) == "conflict":
                    # A current local write won the race. Retry at normal cadence
                    # without claiming a fresh scan or amplifying forge traffic.
                    if health["state"] != "degraded":
                        health["state"] = "contended"
                    await asyncio.sleep(max(1, seconds - (monotonic() - start)))
                    continue
                if result.exit_code:
                    raise RuntimeError(result.code)
                data = getattr(result, "data", {}) if name == "pulls" else {}
                gaps = sorted(set(data.get("gaps", ())))
                incomplete = bool(data.get("incomplete") or gaps)
            except Exception as exc:  # noqa: BLE001 - isolate source failures from local waits
                # Never return forge output, repository content or private request values.
                health["failures"] += 1
                health.update(state="degraded", error=type(exc).__name__)
                delay = min(300, 5 * (2 ** min(6, health["failures"] - 1)))
            else:
                # A partial response proves liveness, but not complete coverage.
                # One absent PR must never slow down its healthy neighbors.
                health.update(
                    state="degraded" if incomplete else "ok",
                    failures=0,
                    last_pass=monotonic(),
                    gaps=gaps,
                    incomplete=incomplete,
                )
                if not incomplete:
                    health["last_ok"] = health["last_pass"]
                health.pop("error", None)
                delay = max(1, seconds - (monotonic() - start))
            await asyncio.sleep(delay)

    def start(self):
        return [
            asyncio.create_task(self.poll(name, seconds, fn))
            for name, (seconds, fn) in self.callbacks.items()
        ]

    def status(self):
        now = monotonic()
        report = {}
        for name, row in self.health.items():
            report[name] = {
                "state": row["state"],
                "failures": row["failures"],
                "last_ok_s": int(now - row["last_ok"]) if "last_ok" in row else None,
            }
            if row.get("incomplete"):
                gaps = row["gaps"]
                report[name].update(
                    incomplete=True, gaps=gaps[:32], gap_count=len(gaps)
                )
            if now - row.get("last_pass", row.get("started", now)) > max(
                30, 2 * self.callbacks[name][0]
            ):
                report[name]["state"] = "stalled"
        return report
