"""aos_protocol.py — the fleet roles, their runbooks, and the text of a required read. Standard library only.

The Roles table in pr-protocol's SKILL.md names each fleet role skill and its operations. The runbook holds one
`## OP|<name>` section for each operation in the row's ops column, taken from `runtime/`: the `t3.md` section when T3
is on and the file has one, else the harness's own file's section, else the `generic.md` section (#89). What a role
reads comes from config.json (`aos_models.required_reads`, #145); this module finds an entry's file and cuts its
section. `aos-read-protocol.py` prints the reads; the seat hook names that command when a role skill loads.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path

# .agents/skills/pr-protocol; AOS_SKILLS_DIR moves the skills dir, as for aos_seats.py
PROTOCOL = Path(os.environ.get("AOS_SKILLS_DIR") or Path(__file__).resolve().parents[2]) / "pr-protocol"
SKILLS_DIR = PROTOCOL.parent
SKILLS_REL = ".agents/skills/"  # an entry under it resolves in SKILLS_DIR (AOS_SKILLS_DIR moves it)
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


def _rows(protocol: Path) -> dict[str, list[str]]:
    """{role skill: ops} from the Roles table (role, skill, ops)."""
    text = (protocol / "SKILL.md").read_text(encoding="utf-8")
    section = re.search(r"^## Roles\n(.*?)(?=^## )", text, re.M | re.S)
    out: dict[str, list[str]] = {}
    for line in (section.group(1) if section else "").splitlines():
        if not line.startswith("|"):
            continue
        cells = _cells(line)
        m = re.fullmatch(r"`(pr-[a-z-]+)`", cells[1]) if len(cells) >= 3 else None
        if not m:
            continue
        out[m.group(1)] = OP_USE.findall(cells[2])
    return out


def _name(skill: str) -> str:
    return skill.split(":")[-1].strip().lstrip("/")


def roles(protocol: Path = PROTOCOL) -> list[str]:
    """The fleet role skills, from the Roles table."""
    return list(_rows(protocol))


def is_role(skill: str, protocol: Path = PROTOCOL) -> bool:
    return _name(skill) in _rows(protocol)


def role_ops(skill: str, protocol: Path = PROTOCOL) -> list[str] | None:
    """The operations in the role's ops column, in `OPS` order; None when it is not a fleet role."""
    row = _rows(protocol).get(_name(skill))
    return None if row is None else [op for op in OPS if op in row]


# --- a required read: its file and its section (#145) ---------------------------------------------------------

HEADING = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
FENCE = re.compile(r"^[ \t]*(```|~~~)")


def entry_path(entry: str, root: Path) -> Path:
    """The file of an entry (`<path>` or `<path>#<heading>`), from the repo root. A path under `.agents/skills/`
    resolves in SKILLS_DIR, so a test or a moved skills dir reads its own copy."""
    path = entry.split("#", 1)[0]
    if path.startswith(SKILLS_REL):
        return SKILLS_DIR / path[len(SKILLS_REL) :]
    return root / path


def cut(lines: list[str], heading: str) -> tuple[int, int]:
    """(first, last) line numbers, from 1, of the Markdown section with that exact heading text (any level): the
    heading line to the line before the next heading of the same or a higher level. Fenced code is not read for
    headings. LookupError when no heading has that text."""
    start = level = 0
    fenced = False
    for i, line in enumerate(lines, 1):
        if FENCE.match(line):
            fenced = not fenced
            continue
        m = None if fenced else HEADING.match(line)
        if not m:
            continue
        if start and len(m.group(1)) <= level:
            return start, i - 1
        if not start and m.group(2) == heading:
            start, level = i, len(m.group(1))
    if not start:
        raise LookupError(f"no heading {heading!r}")
    return start, len(lines)


def cited_sections(skill_dir: Path) -> set[str]:
    """The pr-protocol SKILL.md sections a role cites by quoted heading or Markdown anchor in its
    SKILL.md and its references. The cite guard (#145): its required reads must hold each one, or the whole file."""
    heads = {m.group(2) for m in map(HEADING.match, (PROTOCOL / "SKILL.md").read_text(encoding="utf-8").splitlines())
             if m and len(m.group(1)) == 2}  # fmt: skip
    anchors = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-"): h for h in heads}
    found: set[str] = set()
    for p in [skill_dir / "SKILL.md", *sorted((skill_dir / "references").glob("*.md"))]:
        try:
            text = p.read_text(encoding="utf-8")
        except OSError:
            continue
        for m in re.finditer(r'pr-protocol[^\n"]{0,40}?"([^"]+)"', text):
            if m.group(1) in heads:
                found.add(m.group(1))
        for path, anchor in re.findall(r"\]\(((?:\.\./)+pr-protocol/SKILL\.md)#([\w-]+)\)", text):
            if (
                anchor in anchors
                and (p.parent / path).resolve() == (skill_dir.parent / "pr-protocol/SKILL.md").resolve()
            ):
                found.add(anchors[anchor])
    return found


def cite_gaps(skill: str, entries: list[str], protocol: Path = PROTOCOL) -> list[str]:
    """The sections `skill` cites that `entries` leave out (neither the section nor the whole SKILL.md)."""
    whole = f"{SKILLS_REL}pr-protocol/SKILL.md"
    if whole in entries:
        return []
    have = {e.split("#", 1)[1] for e in entries if e.startswith(whole + "#")}
    return sorted(cited_sections(protocol.parent / _name(skill)) - have)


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
        "Each `## OP|<name>` section says how to do that operation in this runtime. Stay in your worktree. "
        "Copy the value after `AOS|launcher=` from the loader, including any quotes, for `<aos>` in commands, "
        "briefs and recovery. The last line is `RUNBOOK|end`: if you did not see it, read this file again.",
    ]
    for part in intro:
        body += ["", part]
    for op in ops:
        found = [s[op] for _, s in layers if op in s]
        if not found:
            raise LookupError(f"runtime/generic.md has no section OP|{op}")
        text = found[0]
        if op == "compact" and harness == "codex":
            text = sections(rt / "codex.md")[1][op]
        if text.endswith(THEN_HARNESS):
            text = "\n\n".join([text.removesuffix(THEN_HARNESS).rstrip(), *found[1:2]])
        body += ["", f"## OP|{op}", "", text.replace(ROLE_SLOT, name)]
    if tools:
        body += ["", "## TOOLS", "", *tools]
    out = "\n".join(body).rstrip() + "\n"
    return f"{out}\nRUNBOOK|end|{name}|{digest(out)}\n"


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]
