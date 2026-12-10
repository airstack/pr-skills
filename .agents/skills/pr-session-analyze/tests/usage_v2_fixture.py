"""A small `test-broker-usage/2` reply (airstack/test-broker#60) for the usage tests (#110). Made-up names only.

Runs: a Boat run, an ssh run, a split run (Boat and ssh), a local run with a `whereReason`, an advised run, and one
run before the window. Providers carry machine day meters. `account`, `details` and `machine.id` hold values the
digest must never print (SECRETS).
"""

from __future__ import annotations

SECRETS = ("acct-x", "acct-y", "detail-z", "machine-q")


def meter(metric: str, unit: str, used: float, target: float | None = None, scope: str = "machine",
          size: str = "day", rolling: bool | None = False) -> dict:  # fmt: skip
    return {"metric": metric, "unit": unit, "scope": scope,
            "window": {"size": size, "rolling": rolling, "start": None, "end": None},
            "used": used, "left": None, "providerLimit": None,
            "policy": {"target": target, "cap": None, "overCap": None, "reserve": None, "enforced": False}
            if target is not None else None,
            "state": None, "source": "computed", "at": "2026-11-18T23:00:00Z"}  # fmt: skip


def run(startedAt: str, suite: str, where: str, *, shape: str = "part", providers=(), hosts=(), exitCode: int = 0,
        whereReason: str | None = None, whereMessage: str | None = None, worktree: str = "/w/a", **more) -> dict:  # fmt: skip
    return {"machine": "machine-q", "id": f"run-{startedAt[11:13]}", "repo": "me/r", "worktree": worktree,
            "branch": "b", "head": "abc", "tree": "def", "suite": suite, "shape": shape, "argsN": 0,
            "where": where, "whereReason": whereReason, "whereMessage": whereMessage,
            "startedAt": startedAt, "endedAt": None, "secs": 600, "exitCode": exitCode, "endedHow": "exit",
            "cpus": 4, "cpuMin": 10, "heavy": False, "checks": [], "advised": where == "advised", "confirm": None,
            "providers": [{"id": p, "shards": 1, "busyHours": b, "billedUnits": u} for p, b, u in providers],
            "shards": [{"name": f"s{i}", "code": 0, "provider": None, "host": h, "box": f"box-{i}", "size": None,
                        "units": None, "memMb": None, "secs": 60, "peakRamMb": None, "cpuMean": None, "cpuP95": None,
                        "how": None, "waitSecs": 0, "waitGaveUp": False, "log": None}
                       for i, h in enumerate(hosts)]} | more  # fmt: skip


def sample(wt: str = "/w/a") -> dict:
    return {
        "schema": "test-broker-usage/2",
        "generatedAt": "2026-11-18T23:00:00.000Z",
        "brokerVersion": None,
        "machine": {"id": "machine-q"},
        "dayBoundary": "UTC",
        "from": "2026-11-18",
        "to": "2026-11-18",
        "providers": [
            {"id": "boat", "kind": "boat", "account": "acct-x", "configured": True, "at": None,
             "billing": {"model": "plan", "unit": "planHour", "billsIdle": True, "period": None, "price": None},
             "funds": [], "hosts": [], "details": {"note": "detail-z"},
             "meters": [meter("billedUnits", "planHour", 3.2, target=4), meter("busyHours", "hour", 2.6),
                        meter("billedUnits", "planHour", 9, scope="account", size="period"),
                        meter("starts", "start", 80, scope="account")]},
            {"id": "provider-b", "kind": "ssh", "account": "acct-y", "configured": True, "at": None,
             "billing": {"model": "flat", "unit": None, "billsIdle": False, "period": None, "price": None},
             "funds": [], "hosts": [{"id": "host-1"}], "details": {},
             "meters": [meter("busyHours", "hour", 5.1)]},
            {"id": "provider-c", "kind": "ssh", "account": "acct-y", "configured": False, "at": None,
             "billing": {"model": "flat", "unit": None, "billsIdle": False, "period": None, "price": None},
             "funds": [], "hosts": [], "details": {}, "meters": []},
        ],
        "days": [], "suites": [], "checks": [], "pools": [],
        "runs": [
            run("2026-11-18T09:00:00Z", "unit", "remote", providers=[("boat", 0.5, 1.0)], exitCode=1,
                hosts=[None, None]),
            run("2026-11-18T10:00:00Z", "e2e", "remote", providers=[("provider-b", 0.25, None)],
                hosts=["host-1", "host-1"]),
            run("2026-11-18T11:00:00Z", "e2e", "remote", providers=[("boat", 0.5, 2.0), ("provider-b", 0.25, None)],
                hosts=[None, "host-1"]),
            run("2026-11-18T12:00:00Z", "unit", "local", shape="whole", exitCode=3, whereReason="remoteNotStarted",
                whereMessage="the remote box did\nnot start", worktree=wt,
                checks=[{"name": "sameTree", "mode": "log", "message": "same tree"},
                        {"name": "budget", "mode": "advise", "message": None}]),
            run("2026-11-18T13:00:00Z", "unit", "advised", whereReason="steered", whereMessage="ran on this tree"),
            run("2026-11-17T10:00:00Z", "old", "remote", shape="whole", providers=[("boat", 1, 1)]),
        ],
    }  # fmt: skip
