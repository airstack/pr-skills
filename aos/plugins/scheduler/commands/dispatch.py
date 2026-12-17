from aos.core.cli_fields import command

from ._fields import assignment

dispatch = command(
    "scheduler.dispatch",
    "Activate the reserved assignment and notify OWNER.",
    "--as d d1 scheduler dispatch o --request task7",
    *assignment(),
)
