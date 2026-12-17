import click

from aos.core.context import emit
from aos.core.contracts import schemas


@click.command()
@click.argument("operation", required=False)
@click.pass_obj
def schema(workspace, operation):
    """Print the bundled registry or a single operation's JSON schema.

    Includes payloads, results, roles, events, hooks and provider bindings. Reads no fleet state.

    \b
    Example
      aos schema landing.claim
    """
    config = workspace.root / "plugins.json"
    registry = workspace.registry(config.read_bytes() if config.exists() else None)
    schema = registry.describe()
    if operation:
        if operation not in schema["operations"]:
            raise click.BadParameter("unknown operation")
        emit(schema["operations"][operation])
    else:
        emit(
            {
                **schema,
                "pin": registry.pin,
                "contracts": schemas(),
            }
        )
