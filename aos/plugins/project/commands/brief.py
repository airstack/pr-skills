from pathlib import Path

import click

from aos.plugins.issues.brief import brief as prepare
from aos.plugins.workspace.local import Local

from ._common import NUMBER, observed


@click.command()
@click.argument("pr", type=NUMBER)
@observed
def brief(ws, forge, pr):
    """Write a checked PR brief and complete file list in private scratch space.

    Example
      aos pr brief 7 --repo org/repo
    """
    folder = Path(Local(ws).scratch(pr=pr)["path"])
    return prepare(folder, forge, "pr", pr)
