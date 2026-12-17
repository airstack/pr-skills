import click

from .abandon import abandon
from .close import close
from .directive import directive
from .heartbeat import heartbeat
from .inbox import inbox
from .pending import pending
from .plan import plan
from .read import read
from .reconcile import reconcile
from .report import report
from .rotate import rotate
from .show import show


@click.group()
def board():
    """Verify the GitHub coordination board and publish lane orders.

    Example
      aos board show
    """


board.add_command(abandon)
board.add_command(reconcile)
board.add_command(pending)
board.add_command(directive)
board.add_command(show)
board.add_command(heartbeat)
board.add_command(plan)
board.add_command(close)
board.add_command(inbox)
board.add_command(read)
board.add_command(rotate)
board.add_command(report)
