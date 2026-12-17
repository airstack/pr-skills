"""Retire only explicitly identified, stopped receivers in dependency order."""

from graphlib import CycleError, TopologicalSorter

import click
import msgspec

from aos.core.api import Refused
from aos.core.context import emit
from aos.core.invocation import active

from .. import Retire, retire


@click.command("retire-batch")
@click.option(
    "--pair",
    multiple=True,
    nargs=2,
    required=True,
    metavar="SEAT EXECUTION",
    help="Repeat for each verified receiver. No implicit descendants.",
)
@click.option(
    "--evidence",
    required=True,
    help="Shutdown proof reference covering every listed execution.",
)
@click.option(
    "--confirm-shutdown",
    is_flag=True,
    help="Retire the listed receivers after checking their shutdown.",
)
@click.pass_context
def retire_batch(ctx, pair, evidence, confirm_shutdown):
    """Preview retirement from leaves up. Only the operator may apply it.

    Each seat commits independently. Reconcile blocked rows and retry the
    same pairs after verifying shutdown. This never stops a process.

    \b
    Example
      aos --operator seat retire-batch --pair owner o1 --pair reviewer r1 --evidence stopped-17
    """
    ws = ctx.obj
    if not ws.managed or ws.receiver or not ctx.find_root().params["operator"]:
        raise click.UsageError("Run as an unbound operator in an enrolled checkout.")
    if len(dict(pair)) != len(pair):
        raise click.UsageError("Provide exactly one execution per seat.")
    try:
        targets = {
            seat: msgspec.convert(
                {"seat": seat, "execution": execution, "evidence": evidence}, Retire
            )
            for seat, execution in pair
        }
    except msgspec.ValidationError as exc:
        raise click.UsageError(
            "Invalid seat, execution or evidence reference."
        ) from exc

    # Simulate the existing planner on one disposable read snapshot. Successful
    # child retirements remove dependencies only in this in-memory proposal.
    rows = []
    with ws.authority(readonly=True) as auth, auth.snapshot() as view:
        deps = {
            seat: [
                child
                for child in view.get("children/" + seat) or ()
                if child in targets
            ]
            for seat in targets
        }
        try:
            order = list(TopologicalSorter(deps).static_order())
        except CycleError as exc:
            raise Refused("seat.cyclic_dependencies") from exc
        for seat in order:
            request = targets[seat]
            try:
                retire(view, request)
                code = "eligible"
            except Refused as exc:
                code = str(exc)
            rows.append({"seat": seat, "execution": request.execution, "code": code})

    frame = active.get()
    apply = (
        confirm_shutdown
        and not ctx.find_root().params["dry_run"]
        and not (frame and frame.dry_run)
    )
    status = 0
    if apply:
        with ws.authority() as auth:
            for row in rows:
                if row["code"] != "eligible":
                    continue
                result = auth.call(
                    "seat.retire", msgspec.to_builtins(targets[row["seat"]])
                )
                row["code"] = result.code if result.exit_code else "retired"
                status = max(status, result.exit_code)
        if any(row["code"] not in {"retired", "seat_already_retired"} for row in rows):
            status = max(1, status)
    emit({"action": "apply" if apply else "preview", "seats": rows})
    if status:
        ctx.exit(status)


retire_batch.aos_dry_run = True
