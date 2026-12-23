"""The start of a watched topic. Comments from before it are history, not questions.

The first scan alone uses the start. Without a certain answer, a comment stays a question.
"""

import json
import time

from . import mail
from .claims import BOOT
from .store import Failure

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


def tell(tx, topic, seats):
    """Leave each claimant one quiet line. Its first inbox view removes the line."""
    count = tx.db.execute(
        """SELECT max(CASE WHEN json_valid(f.cursor) THEN json_extract(f.cursor,'$.earlier') END)
           FROM feeds f JOIN sources s ON s.id=f.id WHERE f.topic=? AND s.complete>0""",
        (topic,),
    ).fetchone()[0]
    if not count:
        return
    kind, _, name = topic.partition(":")
    repo, _, number = name.partition("#")
    text = (f"{count} earlier comment{'s' if count != 1 else ''} · "
            f"gh {kind} view {number} --repo {repo} --comments")
    for seat in seats:
        mail.news(tx, seat, topic, "earlier", text, wake=False)


def carry(tx, key, cursor, added, keep):
    """Return the next saved cursor with the count and, if `keep`, the start. None means no new cursor yet."""
    row = tx.db.execute("SELECT cursor FROM feeds WHERE id=?", (key,)).fetchone()
    saved = json.loads(row[0] or "{}")
    saved = saved if isinstance(saved, dict) else {}
    if added and "start" not in saved:
        # A creation receipt removed the start during this poll. Read the page again.
        raise Failure("FENCED")
    following = dict(saved if cursor is None else cursor)
    if count := (saved.get("earlier") or 0) + added:
        following["earlier"] = count
    if keep and "start" in saved:
        following["start"] = saved["start"]
    return following


def scanned(tx, topic):
    tell(tx, topic, [seat for (seat,) in tx.db.execute(
        """SELECT DISTINCT a.claimant FROM assignments a JOIN assignment_scopes s ON s.assignment=a.id
           WHERE s.topic=? AND a.status='claimed'""", (topic,))])
