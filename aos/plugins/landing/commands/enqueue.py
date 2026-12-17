import click

from aos.core.cli_fields import NUMBER, observed
from aos.plugins.rounds.submission import submit


@click.command()
@observed
@click.option("--plan", required=True)
@click.option(
    "--primary-issue",
    type=NUMBER,
    required=True,
    help="Issue associated with this landing.",
)
@click.option(
    "--after",
    type=NUMBER,
    multiple=True,
    help="Require this PR to merge first. Repeat for dependencies.",
)
@click.pass_obj
def enqueue(workspace, primary_issue, issues, **options):
    """Verify fresh evidence and enqueue one approved PR for its supervisor.

    Example
      aos --as o o1 landing enqueue 7 --repo org/repo --head HEAD --plan ID --primary-issue 42
    """
    submit(
        workspace,
        "landing.enqueue",
        issue=primary_issue,
        issues=sorted({primary_issue, *issues}),
        **options,
    )
