"""Bind a local, complete Git diff to immutable forge references."""

import os
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

import msgspec

from aos.core.api import Refused
from aos.core.types import Head
from aos.plugins.workspace.local import git

from .github import compare, fetch, verify


def package(forge, repo, folder, pr, head, since=None):
    row = fetch(forge, pr)
    if head != row["head"]:
        raise Refused("project.moved")
    base = (
        msgspec.convert(since, Head) if since else compare(forge, row["base_sha"], head)
    )
    if (
        base == head
        or git(repo, "--no-replace-objects", "merge-base", base, head).strip()
        != base.encode()
    ):
        raise Refused("project.invalid_range")
    revision = f"{base}..{head}"
    flags = (
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--ignore-submodules=none",
        "--no-relative",
    )
    commits = git(
        repo,
        "--no-replace-objects",
        "log",
        "--no-show-signature",
        "--format=%H %s",
        revision,
        "--",
    )
    stat = git(repo, "--no-replace-objects", "diff", *flags, "--stat", revision, "--")
    diff = git(
        repo,
        "--no-replace-objects",
        "diff",
        *flags,
        "--binary",
        "--full-index",
        "-U10",
        revision,
        "--",
    )
    if not commits.strip() or not diff.strip():
        raise Refused("project.empty_range")
    content = (
        f"# Review package: PR #{pr} {revision}\n\n## Commits\n".encode()
        + commits
        + b"\n## Files changed\n"
        + stat
        + b"\n## Diff\n"
        + diff
    )
    if len(content) > 16 * 1024 * 1024:
        raise Refused("project.package_limit")
    verify(forge, [row])
    signature = sha256(content).hexdigest()
    path = folder / f"review-{pr}-{signature}.md"
    with NamedTemporaryFile(dir=folder, delete=False) as stream:
        try:
            stream.write(content)
            stream.close()
            os.replace(stream.name, path)
        finally:
            Path(stream.name).unlink(missing_ok=True)
    return {
        "pr": pr,
        "base": base,
        "head": head,
        "package": signature,
        "bytes": len(content),
        "file": str(path),
    }
