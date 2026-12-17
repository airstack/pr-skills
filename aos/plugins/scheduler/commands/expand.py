from aos.core.cli_fields import command

from ._fields import assignment, subjects

expand = command(
    "scheduler.expand",
    "Add issues to an assignment. Include an already open linked PR with --pr.",
    "--as d d1 scheduler expand o --request task7 --issue 43",
    *assignment(),
    *subjects(require_issue=True),
)
