"""The start of a watched topic. Comments from before it are history, not questions.

The first scan alone uses the start. Without a certain answer, a comment stays a question.
"""

import time

from . import mail
from .claims import BOOT

# Seconds that cover GitHub's whole-second times. Clock drift adds to it.
MARGIN = 10


def boot_clock():
    """Seconds since boot, also through suspend. A correction of the wall clock never moves it."""
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def start(key):
    return dict(source=key, boot=BOOT, at=boot_clock())


def limit(saved, key, clock):
    """The provider time before which a comment is certainly history, or None.

    `clock` pairs a provider time with the boot clock at its receipt.
    """
    began = saved.get("start") if isinstance(saved, dict) else None
    if (
        not clock
        or not isinstance(began, dict)
        or (saved.get("source"), began.get("source"), began.get("boot")) != (key, key, BOOT)
        or type(began.get("at")) not in (int, float)
        or not 0 <= began["at"] <= clock[1]
    ):
        return None
    elapsed = clock[1] - began["at"]
    return clock[0] - elapsed * 1.001 - MARGIN


def creating(tx, source):
    """A PR can come from a creation that AOS has not confirmed. Such a PR has no history."""
    # A restore quarantines only attempts with these states. CROSS JOIN starts at their index.
    return source.topic.startswith("pr:") and tx.db.execute(
        """SELECT 1 FROM attempts t CROSS JOIN actions a ON a.id=t.operation
           WHERE t.status IN ('started','uncertain') AND a.action='pr create'
             AND lower(json_extract(t.intent,'$.repo'))=? LIMIT 1""",
        (source.repo.lower(),),
    ).fetchone() is not None


def carry(tx, key, cursor, added, keep):
    """Return the next saved cursor with the count and, if `keep`, the start. None means no new cursor yet."""
    saved = mail.saved_cursor(tx.db.execute("SELECT cursor FROM feeds WHERE id=?", (key,)).fetchone()[0])
    following = dict(saved if cursor is None else cursor)
    following.pop("earlier", None)
    if count := mail.earlier_count(saved) + added:
        following["earlier"] = count
    if keep:
        following["start"] = saved.get("start")
    return following


def scanned(tx, topic):
    mail.tell_earlier(tx, topic, [seat for (seat,) in tx.db.execute(
        """SELECT DISTINCT a.claimant FROM assignments a JOIN assignment_scopes s ON s.assignment=a.id
           WHERE s.topic=? AND a.status='claimed'""", (topic,))])
