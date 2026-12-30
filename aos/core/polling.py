"""Which sources are worth a request now: idle topics and the GitHub rate limit."""

import json
import os
import fcntl
import time
from pathlib import Path

# A finished topic that no seat needs is still read this often, to notice a reopen.
IDLE_SECONDS = 4 * 3600
# A finished topic that only has open mail. A late remote reply must not wait for hours.
MAIL_SECONDS = 900
# GitHub resets its quota hourly. A longer stored time is damage, not a limit.
LIMIT_SECONDS = 3660
# Finished check results. They live here so a plain command need not load verdicts.
PASSING = {"success", "neutral", "skipped"}
FAILED = {
    "failure",
    "error",
    "timed_out",
    "action_required",
    "startup_failure",
    "cancelled",
    "stale",
}

# The directive scopes that bear on a topic: itself and, for a PR, its linked
# issues. Board controls use the same list, so the two cannot drift.
SCOPES = "SELECT {0} AS scope UNION SELECT issue FROM issue_links WHERE pr={0}"

# How long a finished source rests. The list of open mail does not depend on the
# feed, so SQLite builds it only once per query.
REST = """CASE WHEN f.topic IN (SELECT m.topic FROM obligations o CROSS JOIN messages m ON m.id=o.subject
   WHERE o.closed IS NULL AND o.expires>unixepoch('subsec') AND m.topic IS NOT NULL)
  THEN %d ELSE %d END""" % (MAIL_SECONDS, IDLE_SECONDS)

# True for a source `s` with feed `f` that can wait REST seconds. It is computed
# from current state, so a new follow, claim, assignment or reopen re-arms the
# source without a hook. `due=0` is an explicit request for one read.
# Most feeds of an old project are idle. The list of directives is also built once.
IDLE = """(s.due>0 AND f.coverage='complete' AND f.observed IS NOT NULL
 AND f.observed>unixepoch('subsec')-(%s)
 AND EXISTS(SELECT 1 FROM topics t WHERE t.id=f.topic AND f.observed>=t.ended_at)
 AND NOT EXISTS(SELECT 1 FROM subscriptions u JOIN seats p ON p.id=u.seat
   WHERE u.topic=f.topic AND p.retired IS NULL)
 AND NOT EXISTS(SELECT 1 FROM assignment_scopes x JOIN assignments a ON a.id=x.assignment
   WHERE x.topic=f.topic AND a.status IN ('pending','claimed'))
 AND NOT EXISTS(SELECT 1 FROM (%s) WHERE scope IN
   (SELECT scope FROM active_directives WHERE scope IS NOT NULL)))""" % (
    REST, SCOPES.format("f.topic"))


def path(root):
    """The backoff belongs to the machine: every project under one AOS home."""
    home = root.parent.parent if root.parent.name == "projects" else root
    return home / "github-rate-limit.json"


def root_of(db):
    """The project directory that holds this database, as `<root>/state/<file>`."""
    return Path(db.execute("PRAGMA database_list").fetchone()[2]).parents[1]


def _until(text):
    try:
        until = float(json.loads(text)["until"])
    except (ValueError, KeyError, TypeError):
        return None
    now = time.time()
    return until if now < until <= now + LIMIT_SECONDS else None


def limited(root):
    """When GitHub may be called again, or None."""
    try:
        return _until(path(root).read_text())
    except (OSError, UnicodeError):
        return None


def limit(root, until):
    """Record the backoff. Return its bounded end and whether this call started it.

    The returned end is the one to use everywhere: GitHub's value is not trusted.
    """
    until = min(until, time.time() + LIMIT_SECONDS)
    target = path(root)
    try:
        flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW
        with os.fdopen(os.open(target.with_suffix(".lock"), flags, 0o600), "r+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            current = limited(root)
            until = max(until, current or 0)
            # Readers take no lock, so the file is replaced whole.
            draft = target.with_suffix(".tmp")
            draft.unlink(missing_ok=True)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
            with os.fdopen(os.open(draft, flags, 0o600), "w") as file:
                json.dump({"until": until}, file)
            os.replace(draft, target)
        return until, current is None
    except (OSError, UnicodeError):
        # Each source keeps its own delay when the shared file cannot be written.
        return until, True


def notice(until):
    return "GitHub rate limited until " + time.strftime("%H:%M:%SZ", time.gmtime(until))


# Only normal repeats can be satisfied by a summary. A batch hands a topic
# back to the ordinary page workers by setting due=0.
SETTLED = tuple(sorted(PASSING | FAILED))
BATCHABLE = f"""(s.due>0 AND s.complete>0 AND s.cursor=s.complete
 AND f.coverage='complete' AND f.error IS NULL AND f.failures=0
 AND json_extract(f.spec,'$.host')='github.com'
 AND json_extract(f.spec,'$.provider') IN ('github','github-issues')
 AND (f.topic LIKE 'issue:%' OR EXISTS (
   SELECT count(*) FROM topics t, json_each(t.last_checks,'$[1]') c
   WHERE t.id=f.topic AND t.head=json_extract(t.last_checks,'$[0]')
   HAVING count(*)>0 AND min(c.value IN {SETTLED})=1)))"""
