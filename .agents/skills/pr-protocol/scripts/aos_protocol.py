"""aos_protocol.py — the files each fleet role reads before it acts, and its runbook.

The source is the Roles table in pr-protocol's SKILL.md: every role reads that SKILL.md, then the references its
row names, then its runbook. The runbook holds one `## OP|<name>` section for each operation in the row's ops
column, taken from `runtime/`: the `t3.md` section when T3 is on and the file has one, else the harness's own
file's section, else the `generic.md` section (#89). `aos-read-protocol.py` writes the runbook and lists the
files; the seat hook names that command when a role skill loads; pr-session-analyze's `doc_reads.py` checks the
reads.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

# .agents/skills/pr-protocol; AOS_SKILLS_DIR moves the skills dir, as for aos_seats.py
PROTOCOL = Path(os.environ.get("AOS_SKILLS_DIR") or Path(__file__).resolve().parents[2]) / "pr-protocol"
EVERY_ROLE = ("SKILL.md",)
# Every operation, in runbook order. Skill text writes each as `OP|<name>` (`OP\|<name>` in a table cell).
OPS = (
    "start-seat",
    "start-read",
    "message-seat",
    "stop-seat",
    "background",
    "wait",
    "watch-pr",
    "compact",
    "link-pr",
    "settle",
    "schedule",
    "discover",
    "smoke-test",
)
OP_USE = re.compile(r"OP\\?\|([a-z][a-z-]*)")
SECTION = re.compile(r"^## OP\|([a-z][a-z-]*)[ \t]*$", re.M)
# A t3.md section that ends with this line adds to the harness's section (or generic.md's) instead of replacing it:
# the T3 text first, then the harness's (#91).
THEN_HARNESS = "<!-- then: harness -->"
# A role a runtime cannot serve, and why: (role skill, needs T3).
NEEDS_T3 = ("pr-director",)
# The runtime files write this where the loader puts the role's name.
ROLE_SLOT = "<your role>"


def _cells(line: str) -> list[str]:
    """A table row's cells; `\\|` inside a cell is text, not a cell edge."""
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]


def _rows(protocol: Path) -> dict[str, tuple[list[str], list[str]]]:
    """{role skill: (ops, references)} from the Roles table."""
    text = (protocol / "SKILL.md").read_text(encoding="utf-8")
    section = re.search(r"^## Roles\n(.*?)(?=^## )", text, re.M | re.S)
    out: dict[str, tuple[list[str], list[str]]] = {}
    for line in (section.group(1) if section else "").splitlines():
        if not line.startswith("|"):
            continue
        cells = _cells(line)
        m = re.fullmatch(r"`(pr-[a-z-]+)`", cells[1]) if len(cells) >= 3 else None
        if not m:
            continue
        ops = OP_USE.findall(cells[2]) if len(cells) >= 4 else []
        refs = [f"references/{r}" for r in re.findall(r"`([\w.-]+\.md)`", cells[-1])]
        out[m.group(1)] = (ops, refs)
    return out


def _name(skill: str) -> str:
    return skill.split(":")[-1].strip().lstrip("/")


def roles(protocol: Path = PROTOCOL) -> dict[str, list[str]]:
    """{role skill: [its files, relative to pr-protocol]}, from the Roles table. The runbook is not listed: it is
    written per runtime (`runbook`)."""
    return {name: list(EVERY_ROLE) + refs for name, (_, refs) in _rows(protocol).items()}


def required(skill: str, protocol: Path = PROTOCOL) -> list[str] | None:
    """The files `skill` reads first, relative to pr-protocol; None when it is not a fleet role."""
    return roles(protocol).get(_name(skill))


def role_ops(skill: str, protocol: Path = PROTOCOL) -> list[str] | None:
    """The operations in the role's ops column, in `OPS` order; None when it is not a fleet role."""
    row = _rows(protocol).get(_name(skill))
    return None if row is None else [op for op in OPS if op in row[0]]


def sections(path: Path) -> tuple[str, dict[str, str]]:
    """A runtime file's intro (the text between its title and its first section) and {op: section text}."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return "", {}
    parts = SECTION.split(text)
    intro = re.sub(r"\A#[^\n]*\n", "", parts[0]).strip()
    return intro, {parts[i]: parts[i + 1].strip() for i in range(1, len(parts), 2)}


def unsupported(section: str) -> bool:
    """A section whose first line says UNSUPPORTED: the skill names a fallback next to the operation."""
    return section.lstrip().startswith("UNSUPPORTED")


def runbook(
    skill: str, harness: str, t3: bool, protocol: Path = PROTOCOL, tools: list[str] | None = None
) -> str | None:
    """The runbook text for the role, ending in `RUNBOOK|end|<role>|<hash8>`; None when it is not a fleet role.
    `tools`: the `TOOLS|` and `TOOL|` lines of the `## TOOLS` section, last (#117). The hash covers them.

    Stable bytes: the same pieces give the same text, with no time, session id or path in it."""
    name = _name(skill)
    ops = role_ops(name, protocol)
    if ops is None:
        return None
    rt = protocol / "runtime"
    layers = ([sections(rt / "t3.md")] if t3 else []) + [sections(rt / f"{harness}.md"), sections(rt / "generic.md")]
    # The harness's intro replaces generic.md's; T3's adds to it.
    intro = [i for i in (layers[-2][0] or layers[-1][0], layers[0][0] if t3 else "") if i]
    body = [
        f"# Runbook: {name} · harness={harness} · t3={'yes' if t3 else 'no'}",
        "",
        "Each `## OP|<name>` section says how to do that operation in this runtime. Script paths are from your "
        "checkout root. The last line is `RUNBOOK|end`: if you did not see it, read this file again.",
    ]
    for part in intro:
        body += ["", part]
    for op in ops:
        found = [s[op] for _, s in layers if op in s]
        if not found:
            raise LookupError(f"runtime/generic.md has no section OP|{op}")
        text = found[0]
        if text.endswith(THEN_HARNESS):
            text = "\n\n".join([text.removesuffix(THEN_HARNESS).rstrip(), *found[1:2]])
        body += ["", f"## OP|{op}", "", text.replace(ROLE_SLOT, name)]
    if tools:
        body += ["", "## TOOLS", "", *tools]
    out = "\n".join(body).rstrip() + "\n"
    return f"{out}\nRUNBOOK|end|{name}|{digest(out)}\n"


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
