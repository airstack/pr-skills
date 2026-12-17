import click

from aos.core.context import argument, deliver


@click.command()
@click.argument("operation")
@click.argument("payload")
@click.option(
    "--round", "intent", help="Stable domain round for an intentional repeat."
)
@click.option(
    "--expect",
    default="{}",
    metavar="JSON",
    help="Required resource revisions, as a JSON object.",
)
@click.pass_obj
def call(workspace, operation, payload, intent, expect):
    """Run one local operation with a JSON payload or '-' for stdin.

    See aos schema OPERATION for required fields. Use --as before call for a
    bound seat. The default operator can bootstrap a director.

    \b
    Example
      aos call seat.bind '{"seat":"lead","execution":"e1","identity":"alex","role":"director"}'
    """
    body = argument(payload)
    revisions = argument(expect)
    with workspace.authority() as authority:
        deliver(authority.call(operation, body, round=intent, expect=revisions))
