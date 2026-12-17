import click

from ._edit import options, run


@click.command()
@options()
@click.option(
    "--file",
    required=True,
    type=click.File("r", encoding="utf-8"),
    help="Replacement plan as Markdown.",
)
@click.pass_obj
def plan(workspace, **kwargs):
    """Replace the Plan section and mark the director present.

    Example
      aos board plan 42 --expect VERSION --intent plan-1 --file plan.md --publish
    """
    run(workspace, "plan", **kwargs)
