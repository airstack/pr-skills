from aos.core.cli_fields import command

current = command(
    "protocol.current",
    "Show the protocol generation and digest read by this execution.",
    "--as o o1 protocol current",
)
