"""Reduce grouped forge observations to scheduler input without rereading each PR."""

import re
from collections import defaultdict
from types import SimpleNamespace

from aos.forge import Collection
from aos.forge.facts import Comment, Review

from . import evidence
from .diff import PUBLIC, SHA
from .issues import _CLAIM, _intent
from .review_history import TAG, record, review_summary
from .test_provider import stamp

_CLAIMANT = re.compile(
    re.escape(_CLAIM)
    + r"[a-f0-9]{32} -->\r?\nClaiming implementation work as ("
    + PUBLIC.pattern
    + r")\.(?:\r?\n\r?\n[^\r\n]+)?"
)


class _Grouped:
    """Supply the same collections as the individual review command."""

    def __init__(self, api, row):
        self.api = api
        self.row = row
        self.native = tuple(Review(**r) for r in row["reviews"])

    def __getattr__(self, name):
        return getattr(self.api, name)

    def reviews(self, number):
        if number == self.row["pr"]:
            return Collection(self.native, self.row["complete"])
        return self.api.reviews(number)

    def paths(self, pr):
        if pr.number == self.row["pr"] and pr.head == self.row["head"]:
            return Collection(tuple(self.row["paths"]), self.row["complete"])
        return self.api.paths(pr)


def _tests(pr, comments, row):
    suites = defaultdict(list)
    gaps = [] if row["complete"] else ["Incomplete observation"]
    evidence._reports(
        pr,
        comments,
        suites,
        gaps,
        source=None,
        suite=None,
        head=pr.head,
        candidate=None,
        environment=None,
        inputs=None,
        definition=None,
    )
    states = [row["tests"]]
    updates = []
    for reports in suites.values():
        for report in reports:
            if report["state"] != "missing":
                states.append(report["state"])
                if report.get("updated"):
                    updates.append(report["updated"])
    return evidence._state(states, gaps), updates


def _times(events, updates, fallback):
    ready = []
    for event in events:
        item = record(event)
        if not item or not event.updated:
            continue
        if item["action"] == "ready" and SHA.fullmatch(item.get("head", "")):
            ready.append(event.updated)
        elif item["coverage"] != "declared":
            continue
        updates.append(event.updated)

    def times(values):
        for value in values:
            try:
                yield int(stamp(value).timestamp())
            except (TypeError, ValueError, OverflowError):
                continue

    first = min(times(ready), default=fallback)
    return first, max(first, max(times(updates), default=first))


def project(api, row):
    """Project one open PR. Keep public aliases separate from account logins."""
    grouped = _Grouped(api, row)
    pr = SimpleNamespace(number=row["pr"], repository=api.repository, **row)
    comments = [Comment(**c) for c in row["comments"]]
    summary = review_summary(grouped, pr, comments)
    try:
        _, refs, closes = _intent(pr.body)
        issues = sorted(refs | closes)
    except ValueError:
        issues = []  # Policy already records the ambiguity.
    owner = next(
        (m[1] for c in comments if (m := _CLAIMANT.fullmatch(c.body.strip()))),
        None,
    )
    tests, updates = _tests(pr, comments, row)
    ready, progress = _times([*comments, *grouped.native], updates, row["updated"])
    return {
        **{k: v for k, v in row.items() if k not in ("comments", "reviews", "body")},
        **summary,
        # A COMMENTED review has a forge-supplied commit. Discussion comments
        # have no such binding, even if their text quotes a SHA or says APPROVE.
        "head_review_comments": [
            r.url
            for r in grouped.native
            if r.head == pr.head and r.state == "COMMENTED"
        ],
        "discussion_comments": [
            c.url
            for c in comments
            if not TAG.match(c.body) and not c.body.startswith(_CLAIM)
        ],
        "repo": pr.repository.name,
        "issues": issues,
        "owner": owner,
        "ready_at": ready,
        "progress_at": progress,
        "tests": tests,
        "active": [list(pair) for pair in summary["active"]],
    }
