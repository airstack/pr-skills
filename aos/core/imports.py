"""Apply normalized provider observations without creating outbound intents."""

import hashlib
import json
import re
import time

from . import actions, mail, router, seats, sync, verdicts
from .observed import UNHEARD, record_head, superseded
from .store import Failure
from aos.sdk import Outcome

# The fleet tools before 0.10 start each comment with this tag, in the first column.
LEGACY = re.compile(r"\A<!-- @aos action=\S[^\r\n]*?-->\s*")


def object_key(source, item):
    return (source.host, item.resource, item.object)


def previous(db, source, item):
    return db.execute(
        "SELECT * FROM facts WHERE host=? AND resource=? AND object=?",
        object_key(source, item),
    ).fetchone()


def newly_merged(db, source, item):
    """GitHub reports a merge that AOS did not know. A PR first seen after its merge is not new."""
    if item.kind != "state" or not item.facts.get("merged") or not source.topic.startswith("pr:"):
        return False
    if db.execute(
        "SELECT 1 FROM workflow WHERE topic=? AND kind='pr merge'", (source.topic,)
    ).fetchone():
        return False
    if old := previous(db, source, item):
        return not old["deleted"] and not json.loads(old["details"]).get("merged")
    # A seat created it, and it merged before the first poll.
    return db.execute(
        """SELECT 1 FROM workflow w JOIN topics t ON t.id=w.topic
           WHERE w.topic=? AND w.category='created' AND t.ended_at IS NULL""", (source.topic,)
    ).fetchone() is not None


def classification(source, item, project):
    facts = item.facts
    if item.marker and (
        facts["collaborator"]
        or (source.account and source.account.casefold() == facts["author"].casefold())
    ):
        if (
            item.marker.get("machine_id") == source.machine
            and item.marker.get("project") == project
        ):
            return "echo"
        return "comment"
    if (
        item.marker
        or facts["bot"]
        or not facts["collaborator"]
        or LEGACY.match(item.body)
    ):
        return "news"
    return "comment"


def echo(tx, source, item):
    stamp = item.marker
    attempt = sync.latest(tx.db, stamp.get("operation", ""))
    if not attempt:
        return None
    intent = json.loads(attempt.intent)
    remote = item.facts["remote_id"]
    known = tx.db.execute(
        "SELECT remote_id FROM mirrors WHERE operation=?", (attempt.operation,)
    ).fetchone()
    if not (
        (not known or known[0] == remote)
        and source.provider == intent["provider"]
        and source.topic == intent["target"]
        and source.repo_id == intent["repo_id"]
        and source.account == intent["account"]
        and item.facts["author"].lower() == intent["expected_author"].lower()
        and hashlib.sha256(item.body.encode()).hexdigest() == intent["fingerprint"]
        and all(
            stamp.get(k) == intent[k]
            for k in (
                "project",
                "seat",
                "seat_alias",
                "machine_id",
                "machine_name",
                "operation",
                "subject",
                "rev",
                "target",
                "repo_id",
                "fingerprint",
            )
        )
    ):
        return None
    sync.record(tx, attempt, Outcome("confirmed", remote), sync.Policy(), inspect=True)
    return intent["subject"]


def news(tx, source, summary):
    db = tx.db
    audience = db.execute(
        """SELECT seat FROM subscriptions WHERE topic=? UNION
         SELECT claimant FROM assignments a JOIN assignment_scopes s ON a.id=s.assignment
         WHERE s.topic=? AND status='claimed' LIMIT 257""",
        (source.topic, source.topic),
    ).fetchall()
    if len(audience) > 256:
        raise Failure("BUDGET", bound=256)
    followers = mail.followers(tx, source.topic, "comment")
    for (seat,) in audience:
        mail.news(tx, seat, source.topic, "comment", summary[:160], wake=followers.get(seat, True))


def comment(tx, source, item, staged):
    db = tx.db
    foreign = bool(item.marker)
    author = (
        (
            item.marker["seat_alias"]
            + "/"
            + (item.marker.get("machine_name") or "unknown")
        )
        if foreign
        else item.facts["author"]
    )
    if foreign:
        author += f" ({item.facts['author']})"
    key, previous_rev, files = staged
    if previous_rev:
        db.execute(
            "UPDATE obligations SET closed=? WHERE subject=? AND closed IS NULL",
            (tx.routing.superseded, key),
        )
    now = time.time()
    expires = now + getattr(tx.routing, "open_days", 30) * 86400
    title = (item.body.strip().splitlines() or ["(empty)"])[0][:100]
    kind = "send" if foreign else "ask"
    mentions = tuple(sorted(set(mail.MENTION.findall(item.body)))[:256])
    post = mail.Post(source.topic, title, kind, mentions, "", "", "import", expires)
    receipt = router.message(tx, key, previous_rev, source.topic, files, post=post)
    db.execute(
        "INSERT INTO mail(subject,rev,author,title,kind,root,parent,created,expires,visibility,expired) VALUES(?,?,?,?,?,?,NULL,?,?,'import',0)",
        (key, receipt["rev"], "remote:" + author, title, kind, key, now, expires),
    )
    return key


def accept(tx, source, item, files, observed, train=""):
    db = tx.db
    key = object_key(source, item)
    old = previous(db, source, item)
    reopened = False
    if item.kind == "state" and not item.facts.get("merged"):
        lifecycle = db.execute(
            "SELECT verdict,ended_at FROM topics WHERE id=?", (source.topic,)
        ).fetchone()
        if item.facts["state"] == "open" and superseded(
            db, source.topic, item.facts.get("head", ""), observed
        ):
            return
        # A poll begun before a merge must not undo its confirmation or receipt.
        if lifecycle and lifecycle["verdict"] == "merged":
            return
        if lifecycle and lifecycle["ended_at"] is not None:
            if observed < lifecycle["ended_at"]:
                return
            # A receipt can observe the closure between identical open polls.
            reopened = item.facts["state"] == "open"
    if old:
        db.execute(
            "UPDATE facts SET seen=? WHERE host=? AND resource=? AND object=?",
            (observed, *key),
        )
        if (
            item.updated < old["updated"]
            or old["deleted"]
            or (old["version"] in (item.version, UNHEARD + item.version) and not reopened)
        ):
            return
    if not db.execute(
        "INSERT OR IGNORE INTO observations(provider,host,resource,object,version,subject,event) VALUES(?,?,?,?,?,NULL,NULL)",
        (source.provider, *key, item.version),
    ).rowcount:
        # A current state or check can legitimately return to a prior value.
        if item.kind not in ("state", "check", "review"):
            return
    event = tx.event("source.observed", item.object, topic=source.topic, origin=key)
    kind = item.kind
    subject = None
    details, version = item.facts, item.version
    if kind == "deleted":
        if old and old["kind"] == "state":
            for seat in mail.followers(tx, source.topic, "deleted"):
                mail.news(tx, seat, source.topic, "deleted", "deleted", wake=True)
            mail.complete_follows(tx, source.topic, "", "deleted")
        if old and old["kind"] == "comment":
            subject = old["subject"]
            db.execute("DELETE FROM pending_mail WHERE subject=?", (subject,))
            db.execute(
                "UPDATE obligations SET closed=? WHERE subject=? AND closed IS NULL",
                (tx.routing.deleted, subject),
            )
        tx.event("source.deleted", item.object, topic=source.topic)
    elif kind == "comment":
        kind = classification(source, item, tx.project)
        if kind == "echo":
            subject = echo(tx, source, item)
            if not subject:
                kind = "ambiguous"
        elif kind == "news":
            news(tx, source, item.facts["author"] + " · " + LEGACY.sub("", item.body))
        else:
            subject = comment(tx, source, item, files)
    elif kind == "earlier":
        # History opens no mail and no news. The poll counts it.
        kind = "news"
    elif kind == "state":
        from . import labels

        # Keep other fields from a poll begun before the ready confirmation.
        if details.get("draft") and (ready := db.execute(
            """SELECT w.operation FROM workflow w JOIN actions a ON a.id=w.operation
               WHERE w.topic=? AND w.category='ready' AND w.at>?
               AND a.provider=? AND a.resource=? LIMIT 1""",
            (source.topic, observed, source.provider, item.resource),
        ).fetchone()):
            details = dict(details, draft=False)
            version = ready[0]
        project = getattr(tx.routing, "project", {})
        if "labels" in project:
            db.execute("DELETE FROM label_links WHERE topic=?", (source.topic,))
            db.executemany(
                "INSERT OR IGNORE INTO label_links VALUES(?,?,?)",
                [
                    (source.topic, board, lane)
                    for board, lane in labels.lanes(
                        project, item.facts.get("labels", [])
                    )
                ],
            )
        if old and (held := json.loads(old["details"]).get("held_merge")) is not None:
            details = dict(details, held_merge=held)
        if newly_merged(db, source, item):
            if actions.merging(db, source.topic):
                # The seat's own receipt can still record this merge.
                details = dict(details, held_merge=train)
            else:
                actions.observed_merge(
                    tx, source.topic, item.facts.get("head", ""), item.facts.get("merged_at"), train
                )
        status = "merged" if item.facts.get("merged") else item.facts["state"]
        head = item.facts.get("head", "")
        ended_at = item.facts.get("merged_at") or item.facts.get("closed_at")
        record_head(tx, source.topic, head, told_seat=None, state=status)
        seats.observe_endpoints(tx, {source.topic: (status, ended_at)}, cause=event["id"])
        previous_state = json.loads(old["details"]) if old else {}
        if (
            status == "open"
            and item.facts.get("mergeable") is False
            and (
                previous_state.get("mergeable") is not False
                or previous_state.get("state") != "open"
                or previous_state.get("head") != head
            )
        ):
            verdicts.notify(tx, source.topic, head, "merge conflict", news=True)
    elif kind == "check":
        # A later follow must not fire on an unchanged replay of this result.
        db.execute(
            "UPDATE topics SET checks_dirty=1 WHERE id=? AND head=?",
            (source.topic, item.facts.get("head")),
        )
    elif kind == "review" and (head := item.facts.get("head")):
        if old and item.facts["state"] != "DISMISSED" and (
            seat := json.loads(old["details"]).get("seat")
        ):
            # An edit of the comment cannot close the request.
            details = dict(details, state="CHANGES_REQUESTED", seat=seat)
        state = item.facts["state"].lower()
        if (
            state in ("approved", "changes_requested")
            and db.execute(
                "SELECT 1 FROM topics WHERE id=? AND head=?", (source.topic, head)
            ).fetchone()
            and not db.execute(
                """SELECT 1 FROM workflow WHERE topic=? AND head=? AND category='review'
               AND CASE WHEN json_valid(detail) THEN json_extract(detail,'$.url') END=?""",
                (source.topic, head, item.facts.get("url") or None),
            ).fetchone()
        ):
            verdicts.notify(tx, source.topic, head, state)
    if kind in ("check", "review") and not db.execute(
        "SELECT 1 FROM topics WHERE id=? AND head=?", (source.topic, details.get("head"))
    ).fetchone():
        version = UNHEARD + version
    db.execute(
        "UPDATE observations SET subject=?,event=? WHERE host=? AND resource=? AND object=? AND version=?",
        (subject, event["id"], *key, item.version),
    )
    db.execute(
        """INSERT OR REPLACE INTO facts VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            source.provider,
            *key,
            source.topic,
            item.updated,
            version,
            kind,
            json.dumps(details),
            subject,
            observed,
            int(kind == "deleted"),
        ),
    )
