import click

from aos.core.context import emit


@click.command("list")
@click.pass_obj
def list_ops(workspace):
    """List public operations by name. Use aos api schema NAME for arguments.

    Example
      aos api list
    """
    config = workspace.root / "plugins.json"
    registry = workspace.registry(config.read_bytes() if config.exists() else None)
    emit(
        {
            "operations": sorted(
                name for name, op in registry.operations.items() if not op.internal
            )
        }
    )
