import click

from aos.core.context import deliver


@click.command()
@click.argument("seat")
@click.pass_obj
def status(workspace, seat):
    """Inspect the execution and supervisor. Operators also see the private route.

    Example
      aos --operator seat status d
    """
    with workspace.authority(readonly=True) as authority:
        result = authority.call("seat.status", {"seat": seat})
        if workspace.managed and not workspace.receiver and not result.exit_code:
            # Never pair a replacement receiver's route with the previous execution.
            with authority.snapshot() as view:
                current = view.get("seat/" + seat)
                if (
                    current
                    and current["active"]
                    and current["execution"] == result.data["execution"]
                ):
                    result.data["route"] = current["route"]
        deliver(result)
