from pathlib import Path

import click

from ..reader import project, records


@click.command("import")
@click.argument("path", type=click.Path(exists=True, path_type=Path))
@click.pass_obj
def import_capture(workspace, path):
    """Import orders and review results from PATH into the workspace.

    Use a stopped recorder directory or JSONL file. Identical records
    create no extra deliveries. A conflict withdraws the pending delivery.

    \b
    Example
      aos --workspace trial --history import tests/fixtures/synthetic.jsonl
    """
    with workspace.session() as (store, result):
        result["changes"] = project(records(path), store)
