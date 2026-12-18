"""Private, clone-local correspondence. Never project bodies onto the board."""

import re

import click

from .cache import Cache
from .context import actor, forge
from .runtime import action

_PRIORITY = {"urgent": 0, "normal": 2, "low": 3}
_SCHEMA = """
CREATE TABLE IF NOT EXISTS mail(
    seq INTEGER PRIMARY KEY AUTOINCREMENT, repo TEXT NOT NULL,
    sender TEXT, recipient TEXT NOT NULL, priority INTEGER NOT NULL,
    body TEXT NOT NULL) STRICT
"""


def cache_for(api):
    repo = api.repository
    return Cache.for_checkout(api.client.root, f"{repo.host}/{repo.id}")


def _mailbox(api):
    # Deleting disposable observations must not delete private correspondence.
    cache = cache_for(api)
    return Cache(
        cache.path.with_name("mail.sqlite3") if cache.path else None, cache.repository
    )


def attention(api, observer):
    if not observer:
        return []
    box = _mailbox(api)

    def read(db):
        db.execute(_SCHEMA)
        return db.execute(
            """SELECT seq, sender, recipient, priority, body FROM mail
               WHERE repo=? AND (recipient=? OR sender=?) ORDER BY seq""",
            (box.repository, observer, observer),
        ).fetchall()

    rows = box._run(read)
    if rows is None:
        return [
            {
                "id": "mail:unavailable",
                "priority": 0,
                "summary": "Local mail unavailable. Delivery unknown.",
                "next": "Retry aos report or contact the participant directly.",
            }
        ]
    items = []
    for seq, sender, recipient, priority, body in rows:
        if recipient == observer:
            items.append(
                {
                    "id": f"mail:{seq}",
                    "sequence": seq,
                    "priority": priority,
                    "summary": f"Private message from {sender or 'anonymous'} · {body}",
                    "next": f"When resolved, run aos message --resolve {seq}",
                }
            )
        else:
            items.append(
                {
                    "id": f"outgoing:{seq}",
                    "sequence": seq,
                    "priority": 3,
                    "summary": f"Message {seq} to {recipient} remains open. Delivery unconfirmed.",
                    "next": "Contact the recipient directly if needed.",
                }
            )
    return sorted(items, key=lambda item: item["priority"])


@action("message", write=True)
@click.option("--to", "recipient", metavar="ALIAS")
@click.option("--body")
@click.option("--body-file", type=click.File("r", encoding="utf-8"))
@click.option("--priority", type=click.Choice(tuple(_PRIORITY)))
@click.option("--resolve", type=click.IntRange(1, 2**63 - 1), metavar="SEQUENCE")
def message(recipient, body, body_file, priority, resolve):
    """Send local mail to an AOS_PUBLIC_AGENT alias or close your own incoming message."""
    sender = actor().get("agent")
    if resolve:
        if not sender or any(
            value is not None for value in (recipient, body, body_file, priority)
        ):
            raise click.UsageError(
                "Use --resolve alone as the recipient (AOS_PUBLIC_AGENT)."
            )
    else:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}", recipient or ""):
            raise click.UsageError("Supply --to with the recipient's public alias.")
        if (body is None) == (body_file is None):
            raise click.UsageError("Supply exactly one of --body and --body-file.")
        if body_file is not None:
            try:
                body = body_file.read(8193)
            except (OSError, UnicodeError) as exc:
                raise click.ClickException(
                    "Could not read UTF-8 message body."
                ) from exc
        if not body.strip() or len(body) > 8192:
            raise click.UsageError(
                "Supply a nonempty message of at most 8192 characters."
            )
    box = _mailbox(forge())

    def write(db):
        db.execute(_SCHEMA)
        if resolve:
            return db.execute(
                "DELETE FROM mail WHERE repo=? AND recipient=? AND seq=?",
                (box.repository, sender, resolve),
            ).rowcount
        return db.execute(
            "INSERT INTO mail(repo,sender,recipient,priority,body) VALUES(?,?,?,?,?)",
            (box.repository, sender, recipient, _PRIORITY[priority or "normal"], body),
        ).lastrowid

    result = box._run(write, write=True)
    if result is None:
        raise click.ClickException(
            "Local mail unavailable. Delivery unconfirmed. Contact the recipient directly."
        )
    if resolve:
        if not result:
            raise click.ClickException("No such incoming message.")
        return {"resolved": resolve}
    return {
        "sequence": result,
        "to": recipient,
        "status": "Queued in this clone only. Delivery unconfirmed.",
        "next": "Recipient can run aos report or aos watch with their public alias.",
    }
