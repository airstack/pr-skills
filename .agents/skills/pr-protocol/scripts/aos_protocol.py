"""aos_protocol.py — the files each fleet role reads before it acts.

The source is the Roles table in pr-protocol's SKILL.md: every role reads that SKILL.md and
`references/harness.md`, then the references its row names. `aos-read-protocol.py` prints them;
the seat hook names that command when a role skill loads; pr-session-analyze's `doc_reads.py`
checks the reads.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

# .agents/skills/pr-protocol; AOS_SKILLS_DIR moves the skills dir, as for aos_seats.py
PROTOCOL = Path(os.environ.get("AOS_SKILLS_DIR") or Path(__file__).resolve().parents[2]) / "pr-protocol"
EVERY_ROLE = ("SKILL.md", "references/harness.md")
ROW = re.compile(r"^\|\s*[^|]+\|\s*`(pr-[a-z-]+)`\s*\|\s*([^|]*)\|\s*$")


def roles(protocol: Path = PROTOCOL) -> dict[str, list[str]]:
    """{role skill: [its files, relative to pr-protocol]}, from the Roles table."""
    text = (protocol / "SKILL.md").read_text(encoding="utf-8")
    section = re.search(r"^## Roles\n(.*?)(?=^## )", text, re.M | re.S)
    out: dict[str, list[str]] = {}
    for line in (section.group(1) if section else "").splitlines():
        m = ROW.match(line)
        if m:
            refs = [f"references/{r}" for r in re.findall(r"`([\w.-]+\.md)`", m.group(2))]
            out[m.group(1)] = list(EVERY_ROLE) + refs
    return out


def required(skill: str, protocol: Path = PROTOCOL) -> list[str] | None:
    """The files `skill` reads first, relative to pr-protocol; None when it is not a fleet role."""
    name = skill.split(":")[-1].strip().lstrip("/")
    return roles(protocol).get(name)
