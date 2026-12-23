"""Each poll fetches one page outside the writer and commits under a fenced lease."""

import json
import os
import random
from contextlib import ExitStack
from dataclasses import replace
from aos.sdk import Source
from aos.core import imports, content, verdicts

import time

from aos.core import claims, router, mail, location
lazy from aos.core import polling, earlier
from aos.core.diagnostics import scrub
from aos.core.store import Failure, uid


def claim(store, source, duration):
    holder = claims.identity()

    def take(tx):
        cursor, due = tx.db.execute(
            "SELECT cursor,due FROM sources WHERE id=?", (source,)
        ).fetchone()
        if due <= time.time():
            lease = claims.acquire(tx, "poll", source, holder, duration)
            if lease:
                return lease, cursor

    return store.write(take)


def apply(store, lease, cursor, page, *, complete=True, interval=0):

    def commit(tx, prepared, final):
        db = tx.db
        check(db, lease, cursor)
        if len(prepared) > 32:
            raise Failure("BUDGET", bound=32)
        if (
            final
            and not db.execute(
                """UPDATE sources SET cursor=cursor+1,
                complete=CASE WHEN ? THEN cursor+1 ELSE complete END,due=?
                WHERE id=? AND cursor=?""",
                (complete, time.time() + interval, lease.key, cursor),
            ).rowcount
        ):
            raise Failure("FENCED")
        events = []
        messages = []
        revisions = []
        for key, subject, event_id in prepared:
            if not db.execute(
                "INSERT OR IGNORE INTO observations(provider,host,resource,object,version,subject,event) VALUES(?,?,?,?,?,?,?)",
                (*key, subject, event_id),
            ).rowcount:
                continue
            event = tx.event(
                "source.observed", subject, topic=key[2], origin=key, event_id=event_id
            )
            events.append(event)
            messages.append((subject, tx.allocate_number(), key[2]))
            revisions.append((subject, event_id, event["type"], event["seq"]))
        db.executemany("INSERT INTO messages VALUES(?,?,?,1)", messages)
        db.executemany("INSERT INTO revisions VALUES(?,1,NULL,?,?,?)", revisions)
        now = time.time()
        db.executemany(
            """INSERT INTO mail(subject,rev,author,title,kind,root,parent,created,expires,visibility,expired) VALUES(?,1,'system',?,'notice',?,NULL,?,?,'import',0)""",
            [
                (
                    e["subject"],
                    "Observed " + e["data"]["origin"][3],
                    e["subject"],
                    now,
                    now + getattr(tx.routing, "open_days", 30) * 86400,
                )
                for e in events
            ],
        )
        if events:
            router.route_batch(tx, events, mail.fixture_post(events[0]["topic"]))
        if final:
            lease.renew(db, 0)

    try:
        if not complete and any(remote.get("deleted") for remote in page):
            raise Failure("CONFLICT")
        fields = ("provider", "host", "resource", "object", "version")
        prepared = [(tuple(remote[k] for k in fields), uid(), uid()) for remote in page]
        split(
            prepared,
            lambda batch, final: store.write(lambda tx: commit(tx, batch, final)),
        )
    except Exception:
        # Release only our own generation. Expiry covers a failed cleanup write.
        try:
            store.write(lambda tx: lease.renew(tx.db, 0))
        except Failure:
            pass
        raise


def check(db, lease, cursor):
    lease.check(db)
    if not db.execute(
        "SELECT 1 FROM sources WHERE id=? AND cursor=?", (lease.key, cursor)
    ).fetchone():
        raise Failure("FENCED")


def split(items, commit, final=True):
    """Replay-safe prefix commits never consume the page's continuation."""
    try:
        commit(items, final)
        return
    except Failure as exc:
        if exc.code != "BUDGET" or len(items) < 2:
            raise
    half = len(items) // 2
    split(items[:half], commit, False)
    split(items[half:], commit, final)


def prepare(store, adapter, source, item, before=None):
    db = store.db
    if item.kind != "comment":
        return item, None
    old = imports.previous(db, source, item)
    if old and (
        old["deleted"]
        or item.updated < old["updated"]
        or db.execute(
            "SELECT 1 FROM observations WHERE host=? AND resource=? AND object=? AND version=?",
            (*imports.object_key(source, item), item.version),
        ).fetchone()
    ):
        return item, None
    if old and item.updated == old["updated"]:
        # A hash orders enumeration, never two edits within one timestamp.
        current = adapter.verify(source, item.resource, item.object)
        if current.version != item.version:
            return (current, None) if current.kind == "deleted" else (None, None)
    kind = imports.classification(source, item, store.project)
    if not old and kind in ("comment", "news") and None not in (item.created, before) and item.created < before:
        return replace(item, kind="earlier"), None
    if kind != "comment":
        return item, None
    if old and old["kind"] == "comment":
        key = old["subject"]
        rev = db.execute("SELECT rev FROM messages WHERE id=?", (key,)).fetchone()[0]
    else:
        key, rev = uid(), 0
    return item, (key, rev)


def log_failure(root, topic, cause):
    """Hourly private segments share the project log age and size sweep."""
    now = time.time()
    data = json.dumps({"at": now, "topic": topic, "error": cause}) + "\n"
    try:
        path = root / "logs" / f"poll-{int(now // 3600)}.jsonl"
        table = location.mounts()
        location.check(path.parent, table, directory=True)
        location.check(path, table)
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
        with os.fdopen(os.open(path, flags, 0o600), "ab", buffering=0) as log:
            log.write(data.encode())
    except (OSError, ValueError):
        # A diagnostic must never prevent backoff or replace the poll error.
        pass


def refresh(store, key, adapter, duration=45, interval=60):
    row = store.db.execute("SELECT spec FROM feeds WHERE id=?", (key,)).fetchone()
    github = json.loads(row["spec"]).get("host") == "github.com"
    if github and polling.limited(store.root):
        return
    token = claim(store, key, duration)
    if not token:
        return
    lease, cursor = token
    feed = store.db.execute("SELECT * FROM feeds WHERE id=?", (key,)).fetchone()
    source = Source(**json.loads(feed["spec"]))

    def fail(tx, cause):
        check(tx.db, lease, cursor)
        delay = random.uniform(0.8, 1.2) * min(900, 2 ** min(feed["failures"], 10))
        tx.db.execute("UPDATE sources SET due=? WHERE id=?", (time.time() + delay, key))
        tx.db.execute(
            "UPDATE feeds SET failures=failures+1,error=?,coverage='partial' WHERE id=?",
            (cause, key),
        )
        lease.renew(tx.db, 0)

    try:
        deadline = store.db.execute(
            "SELECT until FROM leases WHERE kind='poll' AND key=? AND generation=?",
            (key, lease.generation),
        ).fetchone()
        if not deadline:
            raise Failure("FENCED")
        adapter = adapter.bounded(deadline[0])
        saved = json.loads(feed["cursor"] or "{}")
        page = adapter.pull(source, saved)
        before = earlier.limit(saved, source.key, page.clock)
        if page.reconcile:
            # A missing row on a moving page is never enough to infer a delete.
            missing = store.db.execute(
                """SELECT object FROM facts WHERE topic=? AND host=? AND resource=?
              AND kind IN ('comment','news','echo','ambiguous','evidence') AND seen<? ORDER BY seen LIMIT 4""",
                (source.topic, source.host, *page.reconcile),
            ).fetchall()
            verified = tuple(
                adapter.verify(source, page.reconcile[0], row[0])
                for row in missing
                if row[0] not in {i.object for i in page.items}
            )
            page = replace(page, items=page.items + verified)
        items = [
            prepare(store, adapter, source, item, before)
            for item in {i.object: i for i in page.items}.values()
        ]

        def commit(batch, final):
            with ExitStack() as stack:
                stripes = set()
                staged = []
                for item, revision in batch:
                    if item is None:
                        continue
                    files = None
                    if revision:
                        subject, previous = revision
                        stripe = content.stripe_for(f"{subject}.r{previous + 1}")
                        if stripe in stripes:
                            raise Failure("BUDGET")
                        stripes.add(stripe)
                        files = (
                            *revision,
                            stack.enter_context(
                                content.publish(
                                    store, subject, previous, item.body.encode()
                                )
                            ),
                        )
                    staged.append((item, files))

                def write(tx):
                    check(tx.db, lease, cursor)
                    for item, files in staged:
                        imports.accept(tx, source, item, files, page.observed)
                    added = sum(item.kind == "earlier" for item, _ in staged)
                    # The first scan can take several polls. All use the same start.
                    # A start that did not fit is gone for good.
                    following = earlier.carry(
                        tx, key, page.cursor if final else None, added,
                        before is not None and page.coverage != "complete",
                    )
                    if not final:
                        tx.db.execute(
                            "UPDATE feeds SET coverage='scanning',cursor=? WHERE id=?",
                            (json.dumps(following), key),
                        )
                        return
                    if (
                        source.topic.startswith("pr:")
                        and not page.error
                        and page.coverage != "scanning"
                    ):
                        verdicts.polled_checks(tx, source.topic)
                    due = time.time() + (
                        0 if page.coverage == "scanning" or page.error else interval
                    )
                    first = page.coverage == "complete" and not tx.db.execute(
                        "SELECT complete FROM sources WHERE id=?", (key,)).fetchone()[0]
                    tx.db.execute(
                        """UPDATE sources SET cursor=cursor+1,complete=CASE WHEN ? THEN cursor+1 ELSE complete END,due=?
                       WHERE id=?""",
                        (page.coverage == "complete", due, key),
                    )
                    tx.db.execute(
                        """UPDATE feeds SET cursor=?,coverage=?,observed=CASE WHEN ? THEN observed ELSE ? END,
                       error=?, failures=0 WHERE id=?""",
                        (
                            json.dumps(following),
                            page.coverage,
                            bool(page.error),
                            page.observed,
                            page.error or None,
                            key,
                        ),
                    )
                    if first:
                        earlier.scanned(tx, source.topic)
                    lease.renew(tx.db, 0)

                store.write(write)

        split(items, commit)
        return page
    except Exception as exc:
        if isinstance(exc, Failure):
            message = scrub(exc.details.get("message") or "")
            detail = " · ".join(filter(None, (exc.code, message)))
        else:
            detail = getattr(exc, "poll_diagnostic", None) or type(exc).__name__
        cause = f"source unavailable · {detail}"
        until = getattr(exc, "limited_until", None)
        if until:
            # The limit is the machine's, not this source's: no failure, one line.
            until, started = polling.limit(store.root, until)
            if started:
                log_failure(store.root, "github", polling.notice(until))
        else:
            log_failure(store.root, source.topic, cause)

        def defer(tx):
            check(tx.db, lease, cursor)
            tx.db.execute("UPDATE sources SET due=? WHERE id=?", (until, key))
            lease.renew(tx.db, 0)

        try:
            store.write(defer if until else lambda tx: fail(tx, cause))
        except Failure:
            pass
        raise
