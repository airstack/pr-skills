"""Bounded watcher reads. Manual sync remains an all-or-nothing verification."""

from aos.core.api import encode
from aos.core.registry import digest

from .github import PAGES, SINGLE, extract, metadata, query

LIMIT = 4
INVALID = (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError)


class Budget(OSError):
    pass


class SweepReader:
    def __init__(self, forge, previous):
        self.forge = forge
        self.left = LIMIT
        self.generation = previous["generation"] + 1
        self.previous = previous["prs"]
        sweep = previous.get("sweep") or {}
        self.after = sweep.get("after")
        self.rotation = sweep.get("rotation", 0)
        self.resume = sweep.get("page") or {}
        self.page = None
        self.seen = set(sweep.get("seen", ())) if self.after else set()
        self.inventory = not self.after
        self.nodes = {}
        self.rows = {}
        self.gaps = set()
        self.issues = set()
        self.size = 0
        self.overflow = None

    def read(self, text, **params):
        if not self.left:
            raise Budget
        self.left -= 1
        return query(self.forge, text, **params)

    def listing(self):
        """Leave a slot for review threads and checks of missing PRs."""
        total = None
        visited = set()
        while self.left > 1:
            failed = {}
            try:
                page = self.read(PAGES, cursor=self.after, failed=failed)[
                    "pullRequests"
                ]
                if total is None:
                    total = page["totalCount"]
                if (
                    type(total) is not int
                    or not 0 <= total <= 5000
                    or page["totalCount"] != total
                    or not isinstance(page["nodes"], list)
                ):
                    raise OSError("open PR count changed")
                for index, node in enumerate(page["nodes"]):
                    number = node.get("number") if isinstance(node, dict) else None
                    if type(number) is not int or not 0 < number < 2**63:
                        self.inventory = False
                        continue
                    if number in self.seen:
                        self.inventory = False
                        self.nodes.pop(number, None)
                        self.gaps.add(number)
                        continue
                    self.seen.add(number)
                    if index in failed:
                        self.gaps.add(number)
                        if failed[index]:
                            self.block_links(node)
                        else:
                            self.inventory = False
                        continue
                    self.nodes[number] = node
                info = page["pageInfo"]
                if info["hasNextPage"] is False:
                    self.inventory &= len(self.seen) == total
                    self.after = None
                    return
                cursor = info["endCursor"]
                if (
                    info["hasNextPage"] is not True
                    or not isinstance(cursor, str)
                    or not 0 < len(cursor) <= 512
                    or cursor in visited
                    or cursor == self.after
                ):
                    raise OSError("invalid open PR cursor")
                visited.add(cursor)
                self.after = cursor
            except INVALID as exc:
                if not self.nodes and not self.after:
                    raise OSError("unavailable open PR inventory") from exc
                # Preserve finished pages. An unusable saved cursor resets on retry.
                if not self.nodes:
                    self.after = None
                self.inventory = False
                return
        self.inventory = False

    def collect(self, number):
        node = self.nodes.get(number)
        partial = dict(self.resume) if self.resume.get("pr") == number else {}
        try:
            if node is None:
                node = self.read(SINGLE, number=number)["pullRequest"]
            row = extract(
                self.forge, node, self.generation, fetch=self.read, progress=partial
            )
            if row.pr != number or (row.state == "open") != (number in self.nodes):
                self.inventory = False
                raise OSError("PR identity or disposition changed")
            size = len(encode(row))
            if self.size + size > 56_000:
                if self.overflow is None:
                    self.overflow = number
                raise Budget
            self.rows[number] = row
            self.size += size
            return
        except INVALID as exc:
            if (
                isinstance(exc, Budget)
                and partial
                and not self.page
                and len(encode(partial)) <= 32000
            ):
                self.page = partial
        self.gaps.add(number)
        if number in self.nodes:
            self.block_links(node)

    def block_links(self, node):
        try:
            record = metadata(self.forge, node, self.generation)
            if record.state != "open":
                raise OSError("missing open PR metadata")
            self.issues.update(record.issues)
        except INVALID:
            self.inventory = False

    def run(self, targets):
        if targets:
            self.after = None
            self.seen.clear()
            self.inventory = True
        self.listing()
        # Only the end of a scan permits targeted disposition checks.
        absent = (
            (set(self.previous) | set(targets)) - self.seen if not self.after else set()
        )
        candidates = sorted(self.nodes.keys() | absent)
        ordered = sorted(candidates, key=lambda n: n <= self.rotation)
        # Finish a bounded thread scan before allocating its checkpoint to
        # another PR. A failing follow-up forfeits this priority.
        resume = self.resume.get("pr")
        if resume in ordered:
            ordered.remove(resume)
            ordered.insert(0, resume)
        if targets:
            ordered.sort(key=lambda pr: pr not in targets)
        # Rotate the first contested request. Keep fast rows independent of
        # timeouts, deleted PRs and other expensive follow-ups.
        first = None
        for number in ordered:
            left = self.left
            self.collect(number)
            if first is None and self.left < left:
                first = number
        if targets and (not self.inventory or set(targets) - self.rows.keys()):
            raise OSError("incomplete targeted PR or link inventory")
        if self.overflow is not None:
            self.rotation = self.overflow - 1
        elif first is not None:
            self.rotation = first if self.gaps else 0
        return {
            "after": self.after,
            "seen": sorted(self.seen) if self.after else [],
            "rotation": self.rotation,
            "inventory": self.inventory,
            "gaps": sorted(self.gaps),
            "issues": sorted(self.issues),
            "page": self.page,
        }


def poll(authority, forge, previous, started_ms, *, targets=()):
    batch = SweepReader(forge, previous)
    sweep = batch.run(targets)
    # Include a bounded thread checkpoint even across a process restart.
    rows = list(batch.rows.values())
    if len(encode(sweep)) + batch.size > 62_000:
        sweep["page"] = None
    return authority.provider_call(
        "scheduler.sync",
        {
            "started_ms": started_ms,
            "source": digest(forge.repo),
            "generation": batch.generation,
            "rows": rows,
            "sweep": sweep,
        },
    )
