import click

from aos.core.cli_fields import command

select = command(
    "landing.select",
    "Offer the first eligible PR to its root for five minutes. Reselect after expiry.",
    "landing select --limit 4",
    click.option("--limit", type=click.IntRange(1, 32), default=1, show_default=True),
)
