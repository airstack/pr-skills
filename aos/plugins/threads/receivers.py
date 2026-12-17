"""Read live harness metadata separately from durable seat registration."""

import re
from concurrent.futures import ThreadPoolExecutor
from time import monotonic

from aos.core.api import Refused

from . import t3


def observe(route, deadline):
    unknown = {"status": "unknown"}
    harness, _, thread = route.partition(":")
    remaining = deadline - monotonic()
    if harness != "t3" or not thread or remaining <= 0:
        return unknown
    try:
        row = t3.show(thread, timeout=remaining)
    except Refused:
        return unknown
    status = row.get("status")
    info = {
        "harness": "t3",
        "status": status
        if status
        in (
            "idle",
            "preparing",
            "queued",
            "starting",
            "running",
            "waiting",
            "completed",
            "interrupted",
            "failed",
            "cancelled",
            "rolled_back",
        )
        else "unknown",
    }
    if type(row.get("settled")) is bool:
        info["settled"] = row["settled"]
    link = row.get("link")
    if (
        isinstance(link, str)
        and re.fullmatch(
            r"https://app\.t3\.codes/threads/[a-zA-Z0-9_-]+/[a-zA-Z0-9_-]+", link
        )
        and link.rsplit("/", 1)[1] == thread
    ):
        info["link"] = link
    return info


def binding(view, row):
    seat = view.get("seat/" + row["seat"])
    if seat and seat["active"] and seat["execution"] == row["execution"]:
        return seat["route"]
    return None


def receivers(auth, rows=None):
    """Probe roots or an authorized page. Never hold a read snapshot over I/O."""
    with auth.snapshot() as view:
        if rows is None:
            rows = [
                {k: seat[k] for k in ("seat", "role", "execution")}
                for sid in view.get("fleet/roots") or ()
                if (view.actor.role == "operator" or sid == view.actor.seat)
                and (seat := view.get("seat/" + sid))
            ]
        routes = [binding(view, row) for row in rows]
    deadline = monotonic() + 5
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [
            pool.submit(observe, route, deadline) if route else None for route in routes
        ]
    result = []
    with auth.snapshot() as view:
        for row, route, job in zip(rows, routes, jobs):
            info = (
                job.result()
                if job and binding(view, row) == route
                else {"status": "unknown"}
            )
            result.append({"seat": row["seat"], "role": row["role"], "receiver": info})
    return result
