import click

from .finding import finding
from .finding_ack import finding_ack
from .hold import hold
from .hold_clear import hold_clear
from .reopen import reopen
from .review_release import review_release
from .signoff import signoff
from .verdict import verdict


@click.group()
def tag():
    """Publish verified public actions.

    Example
      aos tag signoff --help
    """


for cmd in (
    signoff,
    verdict,
    finding,
    finding_ack,
    hold,
    hold_clear,
    review_release,
    reopen,
):
    tag.add_command(cmd)
