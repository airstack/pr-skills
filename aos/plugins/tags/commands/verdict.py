import click

from ._feedback import NUMBER, feedback, finding_ids

verdict = feedback(
    "verdict",
    "Publish the owner's aggregated verdict for a completed plan. Supply one sentence.",
    "o o1 tag verdict 7 --plan ID --verdict approved --issue 42",
    click.option("--plan", required=True, help="Completed review plan ID."),
    click.option(
        "--verdict",
        required=True,
        type=click.Choice(["approved", "nonblocking", "blocked"]),
    ),
    click.option(
        "--issue",
        "issues",
        multiple=True,
        type=NUMBER,
        help="Repeat for each assigned issue.",
    ),
    finding_ids(False),
)
