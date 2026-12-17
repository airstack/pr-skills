import click

from aos.core.api import Refused
from aos.core.context import deliver, emit
from aos.plugins.reports import require_completion


@click.command()
@click.argument("status", required=False)
@click.pass_obj
def done(workspace, status):
    """Check report and lifecycle readiness for a supervisor. Leave the seat active.

    STATUS is an optional handoff note accepted for compatibility and never stored.

    Example
      aos --as d d1 thread done
    """
    if status and (len(status) > 500 or not status.isprintable()):
        raise click.UsageError("use a short one-line status")
    try:
        report = require_completion(workspace)
    except Refused as exc:
        result = {"ready": False, "code": str(exc)}
        if str(exc) in ("reports.missing", "reports.unfinished"):
            result["next"] = (
                "aos reports new"
                if str(exc) == "reports.missing"
                else "aos reports has"
            )
        emit(result)
        raise click.exceptions.Exit(1) from exc
    with workspace.authority(readonly=True) as authority:
        deliver(
            authority.provider_call(
                "thread.ready",
                {"execution": workspace.receiver.execution, "report": report},
            )
        )
