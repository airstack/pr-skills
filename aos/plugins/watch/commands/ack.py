from uuid import UUID

import click

from aos.core.context import deliver, emit


@click.command()
@click.argument("scope_or_id")
@click.argument("id", type=click.UUID, required=False)
@click.option(
    "--also",
    type=click.UUID,
    multiple=True,
    help="Another checked notification in this batch.",
)
@click.pass_obj
def ack(workspace, scope_or_id, id, also):
    """Acknowledge a delivery by ID, optionally preceded by its scope.

    Copy delivery.id from wait. A repeated ID or a different scope returns
    unchanged. This clears only the notification.

    \b
    Example
      aos ack pr/7 94ff0120-a973-47f9-98b1-33187a189b84
    """
    scope = scope_or_id
    if id is None:
        try:
            id = UUID(scope_or_id)
        except ValueError as exc:
            raise click.BadParameter("expected a delivery ID") from exc
        scope = None
    with workspace.authority() as authority:
        if len(also) > 15:
            raise click.UsageError("At most 16 notifications per batch.")
        outcomes = []
        for token in (id, *also):
            result = authority.call("watch.ack", {"scope": scope, "delivery": token})
            if result.exit_code:
                deliver(result)
            outcomes.append(result.data)
        store = authority.store
        emit(
            dict(
                ({"results": outcomes} if also else result.data),
                pending=store.counts(),
                history_drops=store.history.dropped,
            )
        )
