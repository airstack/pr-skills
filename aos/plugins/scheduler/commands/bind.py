from aos.core.cli_fields import command, number, required

from ._fields import assignment, subjects

bind = command(
    "scheduler.bind",
    "Attach an observed PR and its branch to your assignment.",
    "--as o o1 scheduler bind o --request task7 --pr 7 --branch feature --issue 42",
    *assignment(),
    number("pr", "Current pull request.", required=True),
    required("branch", "Expected PR branch."),
    *subjects(include_pr=False),
)
