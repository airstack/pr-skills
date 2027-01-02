"""Each poll fetches one page outside the writer and commits under a fenced lease."""

import json
import os
import random
lazy import re
from contextlib import ExitStack
from dataclasses import replace
from aos.sdk import Source
from aos.core import imports, content, verdicts

import time

from aos.core import claims, router, mail, location
lazy from aos.core import polling, earlier
from aos.core.diagnostics import scrub
from aos.core.store import Failure, uid


def claim(store, source, duration, reserved=None):
    holder = claims.identity()

    def take(tx):
        cursor, due = tx.db.execute(
            "SELECT cursor,due FROM sources WHERE id=?", (source,)
        ).fetchone()
        if due <= time.time():
            lease = claims.acquire(tx, "poll", source, holder, duration, reserved)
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


def lookups(error):
    found = re.search(r"train lookup (\d+)", error or "")
    return int(found[1]) if found else 0


def containing(store, adapter, source, items, error):
    """Name the PR that brought each newly merged PR in. Only such a PR costs a request.

    `error` is the last poll error. It keeps the count of failed lookups, also through other failures.
    """
    lookup = getattr(adapter, "train", None)
    trains = {}
    for item, _ in items:
        if lookup and item and imports.newly_merged(store.db, source, item):
            try:
                trains[item.object] = lookup(source, item.facts)
            except Exception as exc:
                if getattr(exc, "limited_until", None):
                    raise
                failed = lookups(error) + 1
                # Retry the poll, but a lasting failure must not hide the merge.
                if failed <= 3:
                    cause = getattr(exc, "poll_diagnostic", None) or type(exc).__name__
                    exc.poll_diagnostic = f"train lookup {failed} · {cause}"
                    raise
    return trains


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


def refresh(store, key, adapter, duration=45, interval=60, reserved=None):
    row = store.db.execute("SELECT spec FROM feeds WHERE id=?", (key,)).fetchone()
    github = json.loads(row["spec"]).get("host") == "github.com"
    if github and polling.limited(store.root):
        return
    token = claim(store, key, duration, reserved)
    if not token:
        return
    lease, cursor = token
    feed = store.db.execute("SELECT * FROM feeds WHERE id=?", (key,)).fetchone()
    source = Source(**json.loads(feed["spec"]))

    def fail(tx, cause):
        check(tx.db, lease, cursor)
        if (count := lookups(feed["error"])) and not lookups(cause):
            cause += f" · train lookup {count}"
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
        saved = mail.saved_cursor(feed["cursor"])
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
        trains = containing(store, adapter, source, items, feed["error"])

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
                        imports.accept(tx, source, item, files, page.observed, trains.get(item.object, ""))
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
                    if interval and github and page.coverage == "complete" and following.get("summary"):
                        # Page workers finish at different times. Rejoin the next shared tick.
                        due -= due % interval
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


def scan(store, key, adapter, duration, interval, reserved=None):
    """Read the pages of one source. A new process for each page costs more than the read."""
    started = time.monotonic()
    left = duration
    # The parent kills the worker when the first lease ends. Keep half of it for the last page.
    while left >= duration / 2:
        page = refresh(store, key, adapter, left, interval, reserved)
        # The worker wakes threads when it ends. New mail must not wait for the other pages.
        if not page or page.coverage != "scanning" or store.wake_targets:
            return
        left = duration - (time.monotonic() - started)


def batch(store, key, adapter, duration, interval, reserved=None):
    """One project lease for the request. Fence each result against ordinary polls too."""
    if polling.limited(store.root):
        return
    holder = claims.identity()
    lease = store.write(lambda tx: claims.acquire(tx, "batch", store.project, holder, duration, reserved))
    if not lease:
        return
    try:
        spec = store.db.execute("SELECT spec FROM feeds WHERE id=?", (key,)).fetchone()
        first = Source(**json.loads(spec[0]))
        now = time.time()
        rows = store.db.execute(
            f"""SELECT s.id,s.due,s.cursor AS generation,f.cursor,f.spec
            FROM sources s JOIN feeds f ON s.id=f.id
            WHERE s.due<=? AND {polling.BATCHABLE} AND NOT {polling.IDLE}
            AND json_extract(f.spec,'$.repo')=? AND json_extract(f.spec,'$.repo_id')=?
            AND json_extract(f.spec,'$.account')=?
            AND NOT EXISTS (SELECT 1 FROM leases WHERE kind='poll' AND key=s.id AND boot=? AND until>?)
            ORDER BY s.due LIMIT 32""",
            (now, first.repo, first.repo_id, first.account, claims.BOOT, time.monotonic()),
        ).fetchall()
        sources = [Source(**json.loads(row["spec"])) for row in rows]
        try:
            values = adapter.bounded(lease.until).summaries(sources) if sources else {}
        except Exception:
            # This optional query has its own quota. Never set the REST backoff.
            values = {}
        for row in rows:
            finish_summary(store, lease, row, values.get(row["id"]), now, interval)
    finally:
        store.write(lambda tx: lease.renew(tx.db, 0))


def finish_summary(store, lease, row, value, now, interval):
    saved = mail.saved_cursor(row["cursor"])
    through = saved.get("through")
    reconciled = saved.get("reconciled")
    previous = saved.pop("summary", None)
    # Round down to a shared tick so topics read by staggered page workers
    # converge again. Go direct now if the next tick would exceed five minutes.
    due = (now // interval + 1) * interval if interval else 0
    unchanged = (value and value == previous and saved.get("source") == row["id"]
                 and "upper" not in saved and saved.get("page") == 1
                 and type(through) in (int, float) and through <= now < due <= through + 300
                 and type(reconciled) in (int, float) and 0 <= now - reconciled < 3600)
    if unchanged:
        due = min(due, reconciled + 3600)
    else:
        due = 0
        if value:
            saved["before"] = value
            if (isinstance(previous, list) and len(previous) == 2
                    and type(previous[1]) == int and value[1] < previous[1]):
                saved["full"] = True  # Reconcile missing comments, including older ones.
            saved.pop("closing", None)  # Links can change without a push.
    cursor = json.dumps(saved)

    def finish(tx):
        lease.check(tx.db)
        if not tx.db.execute(
            """UPDATE sources SET due=? WHERE id=? AND due=? AND cursor=?
            AND NOT EXISTS (SELECT 1 FROM leases WHERE kind='poll' AND key=? AND boot=? AND until>?)
            AND EXISTS (SELECT 1 FROM feeds WHERE id=? AND spec=? AND cursor IS ?)""",
            (due, row["id"], row["due"], row["generation"], row["id"], claims.BOOT,
             time.monotonic(), row["id"], row["spec"], row["cursor"]),
        ).rowcount:
            return
        if unchanged:
            tx.db.execute("UPDATE feeds SET observed=? WHERE id=?", (now, row["id"]))
        elif len(cursor) <= 8192:
            tx.db.execute("UPDATE feeds SET cursor=? WHERE id=?", (cursor, row["id"]))

    store.write(finish)
