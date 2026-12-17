from aos.core.cli_fields import command

snapshot = command(
    "scheduler.snapshot",
    "Read the current observation generation and tracked PRs.",
    "scheduler snapshot",
)
