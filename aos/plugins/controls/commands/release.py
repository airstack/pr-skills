from aos.core.cli_fields import command

from ._fields import fields

release = command(
    "control.release",
    "Release the matching hold with its original TOKEN. Omit a scope for the whole fleet.",
    "control release maintenance --pr 7 --action merge",
    *fields(),
)
