"""Bounded attention waits. Reports remain independent of delivery state."""

import base64
import hashlib
import json
import os
import shlex
import time

import click

from aos.forge import ForgeError
from aos.observe import trace

from .cache import Observation
from .context import actor, forge
from .mail import cache_for, message
from .runtime import action, preview

_BATCH = 16
_REMINDER = 300
_POLL = 10


def _digest(value):
    return hashlib.sha256(json.dumps(value).encode()).hexdigest()[:24]


def _cursor(scope, seen):
    return (
        base64.urlsafe_b64encode(
            json.dumps([scope, seen], separators=(",", ":")).encode()
        )
        .decode()
        .rstrip("=")
    )


def _decode(scope, token):
    if not token:
        return {}
    try:
        key, seen = json.loads(
            base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        )
        if (
            key == scope
            and isinstance(seen, dict)
            and all(type(t) is int for t in seen.values())
        ):
            return seen
    except (TypeError, ValueError, RecursionError):
        pass
    raise click.UsageError(
        "Invalid --after for this scope. Omit it to rediscover outstanding work."
    )


def _continuation(pr, lane, fleet, timeout):
    args = ["aos", "watch"]
    options = click.get_current_context().find_root().params
    for flag, value in (
        ("--repo", options.get("repo")),
        ("--account", options.get("account")),
        ("--pr", pr),
        ("--lane", lane),
    ):
        if value is not None:
            if str(value).startswith("-"):
                args.append(f"{flag}={value}")
            else:
                args.extend([flag, str(value)])
    if fleet:
        args.append("--fleet")
    if timeout != 120:
        args.extend(["--timeout", str(timeout)])
    return shlex.join(args)


def _snapshot(api, **scope):
    from .report import snapshot

    return snapshot(api, **scope)


def _batch(cache, scope, key, work, cursor, now, lost, dry, released):
    # Claim only the printed page. A concurrent rearm of this session must
    # see its deliveries, while a second participant can see the same work.
    def select(db):
        args = cache.repository, scope, key
        seen = {
            fp: t
            for fp, t in cursor.items()
            if fp in work and now < t <= now + _REMINDER
        }
        if db is not None and not lost:
            rows = db.execute(
                """SELECT fingerprint,remind FROM deliveries
                   WHERE repo=? AND scope=? AND observer=? AND remind>? AND remind<=?""",
                (*args, now, now + _REMINDER),
            )
            seen.update({fp: int(t) for fp, t in rows if fp in work})
        for fp in released:
            seen.pop(fp, None)
        fresh = sorted(
            (fp for fp in work if fp not in seen),
            key=lambda fp: (work[fp]["priority"], "sequence" not in work[fp]),
        )
        page = fresh[:_BATCH]
        if not dry:
            for fp in page:
                seen[fp] = int(now) + _REMINDER
            if db is not None and (page or lost):
                if lost:
                    db.execute(
                        "DELETE FROM deliveries WHERE repo=? AND scope=? AND observer=?",
                        args,
                    )
                db.execute(
                    "DELETE FROM deliveries WHERE repo=? AND scope=? AND observer=? AND remind<=?",
                    (*args, now),
                )
                db.executemany(
                    "INSERT INTO deliveries(repo,scope,observer,fingerprint,remind) VALUES(?,?,?,?,?)"
                    " ON CONFLICT(repo,scope,observer,fingerprint) DO UPDATE SET remind=excluded.remind",
                    [(*args, fp, seen[fp]) for fp in page],
                )
        return seen, [work[fp] for fp in page], len(fresh) - len(page)

    if key:
        batch = cache._run(select, write=not dry)
        if batch is not None:
            return batch
    return select(None)


def _merged(api, cache, number, now):
    """Share one unsaved predecessor probe per poll, including failed reads."""
    lease = cache.begin_refresh(f"watch/depends/{number}", now=now, max_age=_POLL)
    if lease.state in ("cached", "busy"):
        return bool(lease.previous and lease.previous.facts.get("merged") is True)
    result = None
    try:
        try:
            merged = bool(api.pull(number).merged_at)
        except ForgeError:
            merged = None
        result = Observation({"merged": merged}, now)
        return merged
    finally:
        if lease.state == "owner":
            cache.finish_refresh(lease, result)


def _released(api, cache, view, depends, now):
    if set(depends).intersection(view.get("merged", ())):
        return True
    # Unsaved dependencies may be absent from the shared plan.
    return any(_merged(api, cache, number, now) for number in depends)


@action("watch", write=False)
@click.option("--pr", type=click.IntRange(1, 2147483647))
@click.option("--lane")
@click.option("--fleet", is_flag=True)
@click.option(
    "--timeout",
    type=click.IntRange(0, 240),
    default=120,
    show_default=True,
    help="Seconds to wait. Use zero for a single check.",
)
@click.option("--after", metavar="CURSOR")
@click.option(
    "--defer-until",
    type=click.IntRange(1),
    metavar="EPOCH",
    help="Locally wait past current routine decisions for --pr.",
)
@click.option(
    "--depends",
    type=click.IntRange(1, 2147483647),
    multiple=True,
    help="Reconsider when this predecessor merges.",
)
@click.option("--deferred", multiple=True, hidden=True)
@click.option(
    "--lost", is_flag=True, help="Replay outstanding decisions after a lost result."
)
def watch(pr, lane, fleet, timeout, after, lost, defer_until, depends, deferred):
    """Check report now, then wait in the background for changed decisions."""

    if sum([pr is not None, lane is not None, fleet]) > 1:
        raise click.UsageError("Choose one of --pr, --lane or --fleet.")
    if lost and after:
        raise click.UsageError("Omit --after to replay lost results.")
    if (defer_until and not pr) or ((depends or deferred) and not defer_until):
        raise click.UsageError("Use --defer-until with --pr and optional --depends.")
    api = forge()
    cache = cache_for(api)
    observer = actor().get("agent")
    scope = _digest([cache.repository, observer, pr, lane, fleet])
    session = os.getenv("AOS_SESSION_ID")
    key = _digest(session) if session else None
    next_command = _continuation(pr, lane, fleet, timeout)
    seen = _decode(scope, after)
    dry = preview()
    end = time.monotonic() + (0 if dry else timeout)
    waiting = set(deferred)
    while True:
        trace.heartbeat()
        with trace.cycle():
            view = _snapshot(api, pr=pr, lane=lane, fleet=fleet, observer=observer)
            now = time.time()
            deadlines = [view.get("next_at")]
            work = {}
            for item in view["attention"]:
                until = item.get("deferred_until")
                if until and until > now:
                    deadlines.append(until)
                else:
                    work[_digest(item["id"])] = item
            released = set()
            if defer_until:
                if not waiting:
                    waiting = {
                        fp
                        for fp, item in work.items()
                        if item["priority"] > 0 and "sequence" not in item
                    }
                if (
                    (not waiting and not view.get("refreshing"))
                    or now >= defer_until
                    or _released(api, cache, view, depends, now)
                ):
                    released, waiting, defer_until = waiting, set(), None
                else:
                    for fp in waiting:
                        work.pop(fp, None)
                    deadlines.append(defer_until)
            seen, page, omitted = _batch(
                cache, scope, key, work, seen, now, lost, dry, released
            )
            suppressed = len(work) - len(page) - omitted
            if suppressed > 0:
                trace.event("watch.suppressed", count=suppressed)
            if page:
                trace.event("watch.wake", count=len(page))
            lost = False
            remaining = end - time.monotonic()
            deadlines.extend(seen.values())
            upcoming = [t for t in deadlines if t and t > now]
            if page or remaining <= 0:
                break
        time.sleep(min([_POLL, remaining, *(t - now for t in upcoming)]))

    if defer_until:
        next_command += f" --defer-until {defer_until}"
        for n in depends:
            next_command += f" --depends {n}"
        for fp in sorted(waiting):
            next_command += " --deferred " + shlex.quote(fp)
    if seen and (not key or cache.error or after):
        next_command += " --after " + _cursor(scope, seen)
    result = {
        "status": "attention" if page else "timeout",
        "attention": page,
        "omitted": omitted,
        "next": next_command,
    }
    for field in ("warnings", "coverage"):
        if view.get(field):
            result[field] = view[field]
    if cache.error:
        result["warning"] = (
            "Session delivery unavailable. Use the printed continuation."
        )
    if upcoming:
        result["next_reminder"] = min(upcoming)
    return result


ACTIONS = (watch, message)
