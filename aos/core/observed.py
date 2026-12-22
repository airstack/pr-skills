"""Observed remote state, written by commands and by the poll.

A command that learns or changes remote state records it as observed state and notifies the
other followers. It does not wake the acting seat for a fact that the command's receipt gives
to that seat. Everything else wakes normally. An acknowledgment never modifies earlier NEWS,
acknowledges obligations, advances feed progress, or suppresses independent observations.

This is acknowledgment, not authorship. `--head H` proves the seat knows H. It does not prove
who pushed H. A new command action must declare its `Action.echo`.
"""

import time

from . import mail

# Marks the version of a stored check or review that nobody heard: stored while its head was
# not current, or a check still waiting for its full scan when the head moved.
UNHEARD = "unheard:"


def told_seat(action, seat, *, operator):
    """The seat that the receipt gives this head to. A person may be using an operator call."""
    return seat if action.named_head and not operator else None


def record_head(tx, topic, head, *, told_seat, state=None):
    """Record a head. A command passes no state. The poll passes the PR state and no seat.

    Returns the follows that the change ended, for `mail.receipt_notes`.
    """
    previous = tx.db.execute("SELECT head FROM topics WHERE id=?", (topic,)).fetchone()
    if state is None and (not previous or previous[0] == head):
        return []
    _reread(tx, topic, head)
    if state is not None:
        return mail.observe(tx, topic, head, state, told_seat=told_seat)
    ended = []
    # A preflight can learn about a push before the next poll. Preserve the
    # silent first state baseline when no open state has been observed yet.
    if not tx.db.execute(
        "UPDATE topics SET head=? WHERE id=? AND verdict IS NOT 'open'", (head, topic)
    ).rowcount:
        ended = mail.observe(tx, topic, head, "open", told_seat=told_seat)
    # The poll can have committed a newer head while this command ran. Make the next
    # poll apply GitHub's value again, even when that value has not changed.
    tx.db.execute(
        "UPDATE facts SET version='' WHERE topic=? AND kind='state' AND deleted=0", (topic,)
    )
    # One row per PR: the head a command last wrote, and when. `superseded` reads it.
    tx.db.execute(
        "INSERT OR REPLACE INTO facts VALUES('local','',?,'head-pin',?,'',?,'pin','{}',NULL,?,0)",
        (topic, topic, head, time.time()),
    )
    return ended


def _reread(tx, topic, head):
    """Before the head changes to `head`, make the next scan announce what nobody heard.

    A scan can store a check or review while another head is current. Only those rows are
    read again. A review stored while its head was current was announced at once. A check
    stored while its head was current waits for the end of the full scan (`checks_dirty`);
    if the head moves first, the checks of the head being left are marked unheard here.
    A result that was announced is never announced twice.
    """
    tx.db.execute(
        """UPDATE facts SET version=?||version WHERE topic=? AND kind='check' AND deleted=0
           AND version NOT LIKE ? AND json_extract(details,'$.head')=
             (SELECT head FROM topics WHERE id=? AND checks_dirty AND head!=?)""",
        (UNHEARD, topic, UNHEARD + "%", topic, head),
    )
    tx.db.execute(
        """UPDATE facts SET version='' WHERE topic=? AND kind IN ('check','review') AND deleted=0
           AND version LIKE ? AND json_extract(details,'$.head')=?
           AND EXISTS(SELECT 1 FROM topics WHERE id=? AND head IS NOT NULL AND head!=?)""",
        (topic, UNHEARD + "%", head, topic, head),
    )


def superseded(db, topic, head, read):
    """An open state read before a command wrote a different head is out of date."""
    return db.execute(
        "SELECT 1 FROM facts WHERE topic=? AND kind='pin' AND seen>? AND version!=?",
        (topic, read, head),
    ).fetchone() is not None
