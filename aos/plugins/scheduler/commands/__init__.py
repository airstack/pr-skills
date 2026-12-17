import click

from .admit import admit
from .bind import bind
from .dispatch import dispatch
from .expand import expand
from .inspect_pr import inspect_pr
from .observe import observe
from .promote import promote
from .receive import receive
from .refer import refer
from .release import release
from .reserve import reserve
from .snapshot import snapshot
from .status import status
from .sync import sync


@click.group()
def scheduler():
    """Route fleet work, refresh GitHub observations and manage owner assignments.

    Example
      aos scheduler sync --repo example/project
    """


for subcommand in (
    sync,
    admit,
    refer,
    receive,
    reserve,
    dispatch,
    expand,
    promote,
    bind,
    release,
    status,
    snapshot,
    inspect_pr,
    observe,
):
    scheduler.add_command(subcommand)
