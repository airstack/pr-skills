import click

from aos.core.cli_fields import command, required


def body(params):
    source = params.pop("body_file")
    if source:
        raw = source.read(16385)
        try:
            text = raw.decode()
        except UnicodeDecodeError as exc:
            raise click.UsageError("Use a UTF-8 message body.") from exc
        if not 0 < len(raw) <= 16384:
            raise click.UsageError(
                "Provide a nonempty message of at most 16384 UTF-8 bytes."
            )
        params["body"] = text


send = command(
    "inbox.send",
    "Send MESSAGE to a seat, lane, PR, issue or fleet. Use a key for a persistent instruction.",
    "inbox send note7 --target lane/platform --subject followup --body-file -",
    click.argument("message"),
    required(
        "target", "Audience such as seat/o, lane/platform, pr/7, issue/42 or fleet."
    ),
    required("subject", "Short subject ID."),
    click.option(
        "--priority",
        type=click.Choice(["urgent", "normal", "low"]),
        default="normal",
        show_default=True,
        help="Delivery priority.",
    ),
    click.option(
        "--body-file", type=click.File("rb"), help="UTF-8 message file or - for stdin."
    ),
    click.option("--key", help="Persistent key for this audience."),
    click.option("--replace", help="Current message ID to replace under the same key."),
    click.option(
        "--notify-ack", is_flag=True, help="Notify the sender on acknowledgment."
    ),
    prepare=body,
)
