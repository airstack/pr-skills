import sqlite3
from contextlib import contextmanager

import click

from aos.core.context import emit
from aos.core.history import History, StaleCursor


@contextmanager
def history(workspace):
    """Open the workspace history directly, even without --history."""
    if workspace.receiver:
        raise click.ClickException("operator required for diagnostic history")
    try:
        result = {}
        yield History(workspace.root / "events.sqlite"), result
        emit(result)
    except StaleCursor as exc:
        raise click.ClickException(f"{exc}. Read again without --after.") from exc
    except (sqlite3.Error, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
