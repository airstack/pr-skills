import click
import msgspec

from aos.core.api import Refused
from aos.core.context import deliver

from ..t3 import basis, top


@click.command()
@click.argument("pr", type=click.IntRange(1))
@click.option("--merger", required=True)
@click.pass_obj
def guard(workspace, pr, merger):
    """Check T3 auto-settle for a delegated merger before it acts.

    Example
      aos --as lead d1 thread guard 7 --merger m
    """
    if not workspace.receiver:
        raise click.UsageError("a bound supervisor is required")
    with workspace.authority() as authority:

        def seat(name):
            raw = authority.state.read("seat/" + name)[1]
            if not raw:
                raise Refused("thread.unknown_seat")
            return msgspec.json.decode(raw)

        root = seat(authority.caller.seat)
        child = seat(merger)
        if (
            child["parent"] != root["seat"]
            or root["execution"] != authority.caller.execution
        ):
            raise Refused("thread.not_supervisor")
        supervisor = top(root["route"].removeprefix("t3:"))
        receiver = top(child["route"].removeprefix("t3:"))
        if receiver["threadId"] != supervisor["threadId"]:
            raise Refused("thread.not_delegated")
        deliver(
            authority.provider_call(
                "thread.clearance",
                {
                    "root": root["seat"],
                    "merger": merger,
                    "pr": pr,
                    "root_execution": root["execution"],
                    "merger_execution": child["execution"],
                    "basis": basis(supervisor),
                },
            )
        )
