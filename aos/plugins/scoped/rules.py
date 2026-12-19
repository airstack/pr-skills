"""Cache only an explicit plan denial. Never cache test results here."""

from time import time

from aos.forge import GitHub, ci
from aos.observe import trace

from .cache import Cache

_TTL = 900
_KEY = ("ci.rules", "plan_unavailable")


def observe(api, head, target):
    client = api.client
    if not isinstance(api, GitHub) or client.dry_run:
        return ci.observe(client, head, target)
    repo = api.repository
    cache = Cache.for_checkout(client.root, f"{repo.host}/{repo.id}")
    now = time()
    stamp = cache.timer(*_KEY)
    cached = stamp is not None and 0 <= now - stamp < _TTL
    if cached:
        trace.event("ci.rules.cached", reason="plan_unavailable")
    result = ci.observe(client, head, target, skip_rules=cached)
    if not cached and any(g.reason == "plan_unavailable" for g in result.coverage.gaps):
        cache.set_timer(*_KEY, now)
    return result
