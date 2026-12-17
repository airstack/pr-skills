import click

from .done import done
from .guard import guard


@click.group()
def thread():
    """Check a landing guard or inspect graceful completion readiness.

    Example
      aos thread guard --help
    """


thread.add_command(guard)
thread.add_command(done)
