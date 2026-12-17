import click

from aos.core.cli_fields import command


def order(params):
    if params.pop("chronological"):
        params["order"] = "chronological"


list_ = command(
    "inbox.list",
    "Page through private mail headers for the current execution.",
    "inbox list --limit 10",
    click.option("--after", help="Resume with the cursor from a previous page."),
    click.option(
        "--priority",
        type=click.Choice(["urgent", "normal", "low"]),
        help="Only include this priority.",
    ),
    click.option(
        "--order",
        type=click.Choice(["priority", "chronological"]),
        default="priority",
        help="Order by priority or oldest first.",
    ),
    click.option(
        "--chronological", is_flag=True, help="Shortcut for --order chronological."
    ),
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
    click.option(
        "--pending-only", is_flag=True, help="Show unread receipts for this execution."
    ),
    prepare=order,
)
