import click

from ._feedback import NUMBER, feedback

hold_clear = feedback(
    "hold-clear",
    "Clear your own verified hold at the final head.",
    "i i1 tag hold-clear 7 --hold 123",
    click.option(
        "--hold",
        "ids",
        type=NUMBER,
        multiple=True,
        required=True,
        help="Exactly one of your hold comment IDs.",
    ),
)
