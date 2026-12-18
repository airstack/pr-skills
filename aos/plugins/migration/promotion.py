"""Publish paused state only after verifying the staged fence and successor plan."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory

import msgspec

from aos.bundle import registry
from aos.core import enrollment
from aos.core.api import Name, Wire
from aos.core.location import location
from aos.core.preflight import migration_source
from aos.core.registry import digest
from aos.plugins import decode, inbox, seats
from aos.plugins.runtime.inspection import check_package

from .fence import locked, replace
from .restart import active_ids, fence_history
from .restore import populate
from .snapshot import load, report, require


class Successor(Wire):
    previous: Name
    execution: Name
    identity: Name
    route: seats.Route
    shutdown: Name
    routing_verified: bool


def verify_files(directory, executions):
    allowed = {"fleet.json", "fleet.lock", "inbox.sqlite3", "fleet", "fleet/seats"}
    hints = {"fleet/seats/" + key + ".pending" for key in executions}
    for path in directory.rglob("*"):
        name = path.relative_to(directory).as_posix()
        require(
            not path.is_symlink()
            and (
                name in allowed
                or (name == "board" and path.is_dir())
                or (
                    name == "board/lock" and path.is_file() and path.stat().st_size == 0
                )
                or (
                    name == ".gitignore"
                    and path.is_file()
                    and path.read_bytes() == b"*\n"
                )
                or (name in hints and path.is_file() and path.stat().st_size == 0)
            ),
            "unresolved_external_store",
        )


def validate(fence, snapshot):
    # Only a validated queue can add assigned owners to the supervisor tree.
    data = snapshot.fleet
    allowed = {
        "aliases",
        "epoch",
        "effects",
        "decisions",
        "fleet",
        "history",
        "inbox",
        "machine",
        "migrations",
        "primary",
        "repository",
        "requests",
        "roots",
        "schema",
        "seats",
    }
    plan = report(snapshot)
    allowed.update({"reviews", "classifications"})
    if plan["recheck_queued"]:
        allowed.update({"landing", "assignments"})
    else:
        landing = data.get("landing", {})
        require(
            not landing
            or (
                set(landing) <= {"queue", "revision", "skipped"}
                and landing.get("queue") == []
                and landing.get("skipped", []) == []
                and type(landing.get("revision", 0)) is int
                and landing.get("revision", 0) >= 0
            ),
            "unsupported_state",
        )
        allowed.add("landing")
        for name in ("assignments", "referrals", "handoffs"):
            if data.get(name) == {}:
                allowed.add(name)
    require(
        not plan["blockers"] and snapshot.digest == fence.digest,
        "snapshot_changed",
    )
    require(
        set(data) <= allowed
        and not any(data.get(k) for k in ("aliases", "history", "migrations")),
        "unsupported_state",
    )
    require(
        len(data["roots"]) == 1
        and next(iter(data["roots"].values()))
        == {"issues": [], "kind": "director", "prs": []},
        "unsupported_root",
    )
    ids = set()
    for row in data["seats"].values():
        runs = row["executions"]
        ids.update(run["id"] for run in runs)
        if row["status"] == "completed":
            require(all(run.get("ended") for run in runs), "execution_mismatch")
            continue
        owner = row["id"] in data.get("assignments", {})
        require(
            (
                row["skill"] == "pr-owner"
                if owner
                else row["skill"] in ("pr-director", "pr-coordinator")
            )
            and row["status"] == "active"
            and (owner or not (row["prs"] or row["issues"]))
            and runs
            and all(run.get("ended") for run in runs[:-1])
            and runs[-1].get("thread")
            and not runs[-1].get("subagent"),
            "unsupported_receiver",
        )

    require(
        any(
            row["scope"] == "fleet"
            and row["target"] == "*"
            and row["slot"] == "pause"
            and row["op"] == "control"
            for row in snapshot.mail
        ),
        "pause_required",
    )
    for directory in (fence.source, fence.backup):
        verify_files(directory, ids)


def renew(ctx, bound, successors, snapshot):
    require(set(bound) == set(successors), "successors_incomplete")
    # Fence the original T3 addresses as well as opaque rehearsal aliases.
    for sid, actor in bound.items():
        new = successors[sid]
        require(
            new.previous == actor.execution
            and new.routing_verified
            and new.route.startswith("t3:")
            and len(new.route) > 3,
            "receiver_proof",
        )
        old = ctx.get("seat/" + sid)
        seats.fence(ctx, old, new.shutdown)
    fence_history(ctx, snapshot)
    for sid, new in successors.items():
        seats.register(ctx, sid, new.execution, new.route)
        key = "seat/" + sid
        ctx.put(
            key,
            {
                **ctx.get(key),
                "identity": new.identity,
                "execution": new.execution,
                "route": new.route,
                "routing_verified": True,
            },
        )
        inbox.refresh(ctx, sid)


def promote(
    fence,
    *,
    checkout,
    repository,
    node,
    lookup,
    successors,
    recheck_queued=False,
):
    """Rebuild from the verified copy. Never accept an editable detached database."""
    destination = fence.authority
    selected = registry()
    require(selected.writer == "aos.1-" + fence.pin, "writer_pin")
    require(
        node and location(checkout) == destination,
        "repository_mismatch",
    )
    require(
        not enrollment.host_path().resolve().is_relative_to(destination.parent),
        "invalid_host_path",
    )
    require(migration_source(destination.parent) == fence.source, "ambiguous_store")
    snapshot = load(fence.backup)
    require(snapshot.fleet["repository"] == repository, "repository_mismatch")
    validate(fence, snapshot)
    require(
        not report(snapshot)["recheck_queued"] or recheck_queued is True,
        "recheck_ack_required",
    )
    require(check_package(checkout, selected.writer) == "ok", "package_mismatch")
    receivers = msgspec.convert(successors, dict[Name, Successor])
    require(set(receivers) == active_ids(snapshot.fleet), "successors_incomplete")
    seal = "sealed-" + digest(
        [repository, node, selected.pin, enrollment.host(), receivers]
    )
    with locked(fence.source):
        phase = (
            "staged" if fence.check().read_bytes() == fence.marker("staged") else seal
        )
        fence.verify(phase)

    def fill(sdk):
        populate(
            sdk,
            snapshot,
            rebind=lambda ctx, bound: renew(ctx, bound, receivers, snapshot),
        )

    with TemporaryDirectory(dir=destination.parent, prefix=".aos-stage-") as tmp:
        stage = Path(tmp) / "aos"
        meta = enrollment.stage(
            stage, destination, repository, node, selected, decode, populate=fill
        )
        # The only remote read happens after all local checks, outside either lock.
        require(lookup(repository) == node, "repository_mismatch")
        with locked(fence.source):
            current, _ = fence.verify(phase)
            validate(fence, snapshot)
            require(
                migration_source(destination.parent) == fence.source, "ambiguous_store"
            )
            # The sealed marker binds the exact receiver plan. A retry after an
            # interrupted rename may republish only this plan.
            if phase == "staged":
                replace(current, fence.marker(seal))
            stage.rename(destination)
            fd = os.open(destination.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        return meta
