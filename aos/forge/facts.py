"""Public observations. A failed individual read raises ForgeError, lists retain coverage."""

from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class Repository:
    host: str
    id: str
    name: str
    default_branch: str


@dataclass(frozen=True)
class Issue:
    repository: Repository
    number: int
    url: str
    title: str
    body: str
    state: str
    author: str | None
    updated: str
    labels: tuple[str, ...]


@dataclass(frozen=True)
class Pull(Issue):
    id: str
    branch: str
    source: str | None
    head: str
    target: str
    base: str
    draft: bool
    merged_at: str | None
    merge_commit: str | None
    changed_files: int | None


@dataclass(frozen=True)
class Link:
    repository_id: str
    number: int
    url: str
    title: str
    state: str


@dataclass(frozen=True)
class Comment:
    id: int
    author: str | None
    url: str
    body: str
    updated: str | None
    created: str | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class Review(Comment):
    head: str
    state: str


@dataclass(frozen=True)
class Outcome:
    state: Literal["observed", "rejected", "uncertain"]
    inspection: str
    identity: str | None = None
    reason: str | None = None
    pull: Pull | None = None
