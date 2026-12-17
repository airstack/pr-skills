import click

from aos.core.cli_fields import NUMBER, required


def subjects(*, include_pr=True, require_issue=False):
    fields = [
        click.option(
            "--issue",
            "issues",
            multiple=True,
            required=require_issue,
            type=NUMBER,
            help="Repeat for each linked issue.",
        )
    ]
    if include_pr:
        fields.append(
            click.option(
                "--pr",
                "prs",
                multiple=True,
                type=NUMBER,
                help="Repeat for each pull request.",
            )
        )
    return fields


def assignment():
    return [
        click.argument("owner"),
        required("request", "Stable assignment request ID."),
    ]
