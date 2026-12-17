import click

from aos.core.context import emit


@click.command()
@click.option(
    "--log",
    required=True,
    type=click.File("rb"),
    help="One complete gate log. Pass - for stdin.",
)
@click.option(
    "--entry",
    required=True,
    multiple=True,
    metavar="FILE::TEST::TEXT",
    help="Exact test and at least ten characters of failure text. Repeat per failure.",
)
def known_red(log, entry):
    """Check whether every failed test is known. This never permits a red merge.

    Example
      aos pr known-red --log gate.log --entry 'tests/test_a.py::test_ab::expected 10 items'
    """
    from ..known_red import LIMIT, inspect

    try:
        answer = inspect(log.read(LIMIT + 1), entry)
    except (ValueError, OSError) as exc:
        raise click.UsageError(str(exc)) from exc
    emit(answer)
    if not answer["ok"]:
        raise click.exceptions.Exit(1)
