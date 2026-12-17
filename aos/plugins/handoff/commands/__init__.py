import click

from .abort import abort
from .attest import attest
from .begin import begin
from .bind import bind
from .complete import complete
from .disable import disable
from .inventory import inventory


@click.group()
def handoff():
    """Replace one execution without draining unrelated seats.

    Example
      aos handoff begin --help
    """


for subcommand in (
    begin,
    inventory,
    disable,
    bind,
    attest,
    complete,
    abort,
):
    handoff.add_command(subcommand)
