"""Remove a stale watcher registration without dropping delivery obligations."""

import fcntl

import click

from aos.core.api import Refused, encode
from aos.core.context import deliver, emit
from aos.core.invocation import active

KEY = "service/watcher"


@click.command()
@click.option("--generation", help="Exact generation from the preceding inspection.")
@click.option(
    "--revision", type=click.IntRange(min=1), help="Observed registration revision."
)
@click.option(
    "--force",
    is_flag=True,
    help="Forget this registration only if the service lock is free.",
)
@click.pass_obj
def repair(workspace, generation, revision, force):
    """Inspect a stale watcher marker. Never stop a process or acknowledge work.

    Example
      aos --operator service watcher repair
    """
    if workspace.receiver:
        raise click.UsageError("watcher repair requires the operator")
    if force and (not generation or not revision):
        raise click.UsageError(
            "inspect first, then supply --generation and --revision with --force"
        )
    with workspace.authority(readonly=True) as authority, authority.snapshot() as ctx:
        row = ctx.get(KEY)
        if not row:
            if force:
                raise Refused("watcher.registration_changed")
            emit({"registered": False})
            return
        observed = row["generation"]
        rev = ctx.revision(KEY)
    if (generation is not None and observed != generation) or (
        revision is not None and rev != revision
    ):
        raise Refused("watcher.registration_changed")
    if not force or (active.get() and active.get().dry_run):
        emit(
            {
                "registered": True,
                "generation": observed,
                "revision": rev,
                "warning": "Check the watcher first. Repair forgets its registration and preserves pending work.",
                "next": f"aos --operator service watcher repair --generation {observed} --revision {rev} --force",
            }
        )
        return
    with (workspace.root / "owner.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Refused("watcher.still_running") from exc
        with workspace.authority() as authority:
            request = authority.envelope(
                "watch.stop", {"generation": observed}, expect={KEY: rev}
            )
            deliver(authority.dispatch(encode(request), provider=True))


repair.aos_dry_run = True
