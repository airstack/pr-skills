"""Preserve the board identity and predecessor while editing its two public sections."""

from datetime import UTC, datetime

from aos.core.api import Refused
from aos.core.registry import digest

from .github import verify

HEARTBEAT = "<!-- board heartbeat="
PLAN = "## Plan"


def version(issue):
    return digest(
        [issue["number"], issue["title"], issue["user"]["login"], issue["body"]]
    )


def checked(issue, state, repo, board, login=None):
    if (
        verify(issue, state) != board
        or issue.get("state") not in ("open", "closed")
        or not issue.get("title")
        or not (issue.get("user") or {}).get("login")
        or (login and issue["user"]["login"] != login)
        or str(issue.get("url")).lower()
        != f"https://api.github.com/repos/{repo}/issues/{board}"
    ):
        raise Refused("board.unverified_destination")
    return version(issue)


def sections(body):
    lines = body.splitlines()
    beat = None
    if lines and lines[0].startswith(HEARTBEAT) and lines[0].endswith(" -->"):
        beat = lines.pop(0)[len(HEARTBEAT) : -4]
    if any(line.startswith(HEARTBEAT) for line in lines) or lines.count(PLAN) > 1:
        raise Refused("board.ambiguous_body")
    pos = lines.index(PLAN) if PLAN in lines else len(lines)
    return "\n".join(lines[:pos]).rstrip(), "\n".join(lines[pos + 1 :]).strip(), beat


def edit(body, content):
    prefix, prior, _ = sections(body)
    plan = prior if content is None else content
    stamp = datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
    text = f"{HEARTBEAT}{stamp} -->\n{prefix}"
    if plan:
        text += f"\n\n{PLAN}\n\n{plan}"
    if len(text.encode()) > 64000:
        raise Refused("board.body_too_large")
    return text
