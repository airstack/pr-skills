"""Shared advisory report observations. Never use these to authorize writes."""

from time import sleep, time
from types import SimpleNamespace

from aos.forge import ForgeError, monitor
from aos.observe import trace

from . import board, mail
from .cache import Observation
from .projection import project

_SUBJECT = "report/v1"
_INTERVAL = 60
_LABEL_INTERVAL = 180


class _ProjectionAPI:
    """Only issue labels are needed by the review policy. Share them across PRs."""

    def __init__(self, api, previous, now):
        self.api = api
        self.previous = previous
        self.now = now
        self.labels = {}
        self.missing = set()

    def __getattr__(self, name):
        return getattr(self.api, name)

    def issue(self, number):
        key = str(number)
        if number in self.missing:
            raise ForgeError("Issue labels unavailable.")
        if key not in self.labels:
            old = self.previous.get(key)
            if old and 0 <= self.now - old["observed"] < _LABEL_INTERVAL:
                self.labels[key] = old
            else:
                try:
                    labels = self.api.issue(number).labels
                except ForgeError:
                    self.missing.add(number)
                    raise
                self.labels[key] = {"observed": self.now, "labels": list(labels)}
        return SimpleNamespace(labels=self.labels[key]["labels"])


def _read(api, previous, now, refresh):
    planning = board.snapshot(api)
    warnings = list(planning["warnings"])
    pulls = monitor.observe(api)
    source = _ProjectionAPI(api, {} if refresh else previous.get("labels", {}), now)
    rows = [project(source, row) for row in pulls.items]
    numbers = {row["pr"] for row in rows}
    complete = planning["complete"] and pulls.complete
    if not pulls.complete:
        warnings.append("Open PR list incomplete. Missing PRs may be stale.")
        for row in previous.get("rows", []):
            if row["pr"] not in numbers:
                rows.append(
                    dict(
                        row,
                        complete=False,
                        signoff=False,
                        last_known=row.get("last_known", previous["observed"]),
                    )
                )
    for row in rows:
        if not row["complete"] or source.missing.intersection(row["issues"]):
            row.update(complete=False, signoff=False)
            complete = False
            warnings.append(f"PR #{row['pr']} coverage incomplete.")

    latest = {r["subject"]: r for r in planning["records"]}
    linked = {n for row in rows for n in row["issues"]}
    for record in latest.values():
        if record.get("pr") in numbers and record.get("action") in ("group", "plan"):
            linked.update(record.get("issues", ()))
    pending = {
        n
        for r in latest.values()
        if r.get("scope") == "issues"
        and r["action"] in ("assign", "handoff", "ruling", "plan", "group")
        for n in r["issues"]
    } - linked
    # Small queues need no repository-wide scan. Unknown IDs stay visible.
    closed_issues = []
    if len(pending) <= 5:
        for number in sorted(pending):
            try:
                if api.issue(number).state == "closed":
                    closed_issues.append(number)
            except ForgeError:
                complete = False
                warnings.append(
                    f"Cannot verify issue #{number}. Check its number and access."
                )
    else:
        try:
            issues = api.issues()
        except ForgeError:
            issues = None
        if issues is not None and issues.complete:
            closed_issues = sorted(pending.difference(i.number for i in issues.items))
        else:
            complete = False
            warnings.append("Cannot confirm unlinked issue closures.")
    dependencies = {n for r in latest.values() for n in r.get("depends", ())}
    merged = []
    for number in sorted(dependencies - numbers):
        try:
            if api.pull(number).merged_at:
                merged.append(number)
        except ForgeError:
            complete = False
            warnings.append(f"Cannot verify dependency #{number}.")
    return {
        "rows": rows,
        "board": planning,
        "merged": merged,
        "closed_issues": closed_issues,
        "complete": complete,
        "warnings": warnings,
        "observed": now,
        "labels": source.labels,
    }


def _valid(data):
    """Discard malformed snapshots even when SQLite and JSON are readable."""
    try:
        return (
            type(data["observed"]) is int
            and type(data["complete"]) is bool
            and isinstance(data["warnings"], list)
            and isinstance(data["merged"], list)
            and isinstance(data["board"]["records"], list)
            and isinstance(data["rows"], list)
            and all(
                type(r["pr"]) is int
                and isinstance(r["issues"], list)
                and "signoff" in r
                and "complete" in r
                for r in data["rows"]
            )
            and all(
                type(item["observed"]) is int and isinstance(item["labels"], list)
                for item in data["labels"].values()
            )
        )
    except (KeyError, TypeError, AttributeError):
        return False


def collect(api, *, refresh=False):
    """Share one refresh per clone, including gaps so observers don't retry in parallel."""
    cache = mail.cache_for(api)
    started = time()
    now = int(started)
    lease = cache.begin_refresh(
        _SUBJECT, now=started, max_age=0 if refresh else _INTERVAL
    )
    previous = lease.previous.facts if lease.previous else {}
    if lease.previous and not _valid(previous):
        previous = {}
        if lease.state == "cached":
            lease = cache.begin_refresh(_SUBJECT, now=started, max_age=0)
    if lease.state == "cached":
        trace.event("report_cache.hit", fresh=True)
    if lease.state == "busy":
        recent = previous and 0 <= now - previous["observed"] < 2 * _INTERVAL
        trace.event("report_cache.busy", fresh=bool(recent))
        if refresh or not recent:
            # Join a concurrent reader without accepting the old snapshot
            # as the result of a forced refresh.
            for _ in range(5):
                sleep(0.1)
                current = cache.observation(_SUBJECT)
                if current and current != lease.previous and _valid(current.facts):
                    current.facts.pop("labels", None)
                    return current.facts
        previous.pop("labels", None)
        result = previous or {
            "rows": [],
            "board": {
                "configured": True,
                "complete": False,
                "records": [],
                "conflicts": [],
                "warnings": [],
            },
            "merged": [],
            "observed": now,
        }
        return dict(
            result,
            refreshing=previous.get("complete", True),
            complete=False,
            warnings=[
                *result.get("warnings", []),
                "Report refresh in progress. Coverage uncertain.",
            ],
        )
    if lease.state == "cached":
        result = previous
    else:
        observation = None
        try:
            with trace.span("report_cache.refresh", kind="internal"):
                result = _read(api, previous, now, refresh)
                observation = Observation(result, started)
        finally:
            if lease.state == "owner":
                cache.finish_refresh(lease, observation)
    if cache.error:
        result["warnings"].append(f"Shared report cache unavailable ({cache.error}).")
    result.pop("labels", None)
    return result
