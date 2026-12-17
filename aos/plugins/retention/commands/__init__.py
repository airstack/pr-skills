import click

from .apply import apply
from .preview import preview


@click.group()
def retention():
    """Preview and apply bounded cleanup of terminal state.

    Example
      aos retention preview --help
    """


for subcommand in (
    preview,
    apply,
):
    retention.add_command(subcommand)
