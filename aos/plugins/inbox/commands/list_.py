import click

from aos.core.cli_fields import command

list_ = command(
    "inbox.list",
    "Page through private mail headers for the current execution.",
    "--as o o1 inbox list --limit 10",
    click.option("--after", help="Resume from this message cursor."),
    click.option(
        "--limit",
        type=click.IntRange(1, 50),
        default=20,
        show_default=True,
        help="Maximum headers per page.",
    ),
    click.option(
        "--include-acked", is_flag=True, help="Include acknowledged messages."
    ),
)
