import click

from .attest import attest
from .classification import classification
from .classify import classify
from .plan import plan
from .status import status
from .verify import verify


@click.group()
def review():
    """Classify an observed head and collect independent reads.

    Example
      aos review classify --help
    """


for command in (classify, plan, attest, verify, classification, status):
    review.add_command(command)
