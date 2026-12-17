from aos.core.cli_fields import command

from ._fields import fields

hold = command(
    "control.hold",
    "Hold one scope with TOKEN. Omit a scope for the whole fleet.",
    "control hold maintenance --pr 7 --action merge",
    *fields(),
)
