import click

from .enroll import enroll


@click.group()
def host():
    """Manage this machine's local identity.

    Example
      aos host enroll
    """


host.add_command(enroll)
