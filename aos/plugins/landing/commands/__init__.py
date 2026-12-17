import click

from .advance import advance
from .begin import begin
from .claim import claim
from .enqueue import enqueue
from .gates import gates
from .incident import incident
from .merge import merge
from .ready import ready
from .reconcile import reconcile
from .release import release
from .renew import renew
from .run import run
from .select import select
from .status import status
from .withdraw import withdraw


@click.group()
def landing():
    """Verify a landing grant and reconcile it against GitHub.

    Example
      aos landing enqueue --help
    """


for command in (
    enqueue,
    gates,
    ready,
    select,
    incident,
    claim,
    renew,
    run,
    advance,
    begin,
    merge,
    reconcile,
    release,
    status,
    withdraw,
):
    landing.add_command(command)
