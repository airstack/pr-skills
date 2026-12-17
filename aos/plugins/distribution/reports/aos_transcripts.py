"""aos_transcripts.py — read this machine's Claude Code transcripts for one repo.

Shared by aos-reports.py (a session report's numbers) and pr-session-analyze's
analyze_fleet.py (the fleet digest). Read-only: it changes no transcript.

Claude Code keeps one project directory per working directory under
`~/.claude/projects/` (`CLAUDE_PROJECTS_DIR` overrides it), named by the cwd
with each `/` and `.` turned into `-`. One repo spans several: the primary
checkout, each `AOS_WORKTREE_ROOT` tree under it, and each T3 worktree
(`<T3 worktree root>/<repo name>/<id>`, from aos_runtime.py, in or out of T3). A session is `<session-id>.jsonl`; its
dispatched subagents are `<session-id>/subagents/agent-<id>.jsonl`, each with
a `.meta.json` beside it (agentType, description, model).

Claude Code writes one line per content block of an assistant message, and
every line repeats the message's `usage`. Usage is summed once per message
id, or every count reads about 1.7 times too high.
"""

from __future__ import annotations

import json
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

USAGE = (
    "input_tokens",
    "cache_creation_input_tokens",
    "cache_read_input_tokens",
    "output_tokens",
)
# A turn that writes this many cache tokens after a gap past the cache TTL
# re-sent the whole context: a cache rebuild.
REBUILD_MIN_TOKENS = 30_000
SHORT_TTL_S = 300
LONG_TTL_S = 3600
IDLE_GAP_S = 300
# A /compact the seat hook queued: aos_seats.AUTO_TAG at the head of its args. Claude Code writes the compaction's
# boundary line first, and the `/compact` command line a few lines after it.
COMPACT_CMD = "<command-name>/compact</command-name>"
HOOK_COMPACT = "<command-args>aos-seat-hook:"

# Roles (#98). One role per transcript, pinned: pick_role() reads the whole transcript, never one window of it.
# A skill that loads but sets no role: a seat runs these on the side of its own role.
UTILITY_SKILLS = frozenset({"pr-assistant", "pr-session-report", "pr-status", "pr-protocol", "pr-session-analyze", "pr-skills-improve",
                            "pr-report"})  # fmt: skip
# The roles that are not skills: a read-only research seat, and a `Plan` subagent.
RESEARCH, PLAN = "probe", "plan"
# A parent with one of these roles (or none) does fleet work: its subagents get a role by their own dispatch.
FLEET_ROLES = frozenset({"pr-coordinator", "pr-director"})
OTHER = "other"
# A top-level session's launch prompt names its role in its first lines (PROMPT_HEAD_LINES): a seat brief opens with
# `Use the <role> skill.` (pr-protocol SKILL.md, "Seat briefs"). Only the head: a role named further down (the
# seat's director, a lane's coordinator) is someone else's, and a Director must never come from a mention (#98).
PROMPT_HEAD_LINES = 3
PROMPT_ROLES = (
    re.compile(r"^\s*Use the (pr-[a-z][a-z-]*|probe) skill\b", re.MULTILINE),
    re.compile(r"(?:aos-read-protocol\.py|\baos['\"]?\s+protocol)\s+(pr-[a-z][a-z-]*)"),
    re.compile(r"\bAOS_SKILL=[\"']?(pr-[a-z][a-z-]*)"),
)
# Fixed phrases rank above a signature (#121): `Act as the implementation sub-agent for <parent signature>`.
PHRASE_ROLES = (
    (
        re.compile(r"^\s*You are (pr-[a-z][a-z-]*)\b", re.MULTILINE),
        None,
    ),  # the role is the match
    (
        re.compile(r"\bAct as (?:the|an?) implement(?:er|ation)\b", re.IGNORECASE),
        "pr-implementer",
    ),
    (
        re.compile(r"\bAct as (?:the|an?) review owner\b", re.IGNORECASE),
        "pr-review-owner",
    ),
    (
        re.compile(
            r"\bAct as (?:the|an?) review(?:er)? (?:sub-?agent|reader)\b", re.IGNORECASE
        ),
        "pr-review-subagent",
    ),
    (re.compile(r"\bAct as (?:the|an?) merger\b", re.IGNORECASE), "pr-merger"),
    (re.compile(r"\bAct as (?:the|an?) designer\b", re.IGNORECASE), "pr-designer"),
)
# An agent signature: `name[pr-x|model]`. It counts only when it is the seat's own (#121): right after "You are",
# "I am" or "Sign as" on its line, or the same name and role as the first AOS_AGENT= in the seat's own tool calls. A
# brief often names its parent's signature ("a class seat for c1[pr-coordinator|…]"): that is not the seat's role.
SIGNATURE = re.compile(r"([\w.-]+)\[(pr-[a-z][a-z-]*|probe)\|")
OWN_LEAD = re.compile(r"\b(?:You are|I am|Sign as)\s*[`*\"']*$", re.IGNORECASE)
OWN_AGENT = re.compile(r"\bAOS_AGENT=[\"']?([\w.-]+\[(?:pr-[a-z][a-z-]*|probe)\|)")
SKILL_NAMED = re.compile(r"\((pr-[a-z][a-z-]*) skill\)")
BRIEF = re.compile(
    r"\bread\s+[`'\"]?([^\s`'\"]+)[`'\"]?\s+and\s+follow\b", re.IGNORECASE
)
# A brief file's name names a fleet role, longest name first: `brief-pr-review-owner-12.md`.
FLEET_SKILLS = ("pr-owner", "pr-reviewer", "pr-work-on-issue", "pr-review-subagent", "pr-security-review", "pr-review-owner", "pr-coordinator",
                "pr-implementer", "pr-designer", "pr-director", "pr-merger", "pr-ruler")  # fmt: skip
BRIEF_ROLE = re.compile(
    r"(?<![a-z])(?:" + "|".join([*FLEET_SKILLS, RESEARCH]) + r")(?![a-z])"
)
# The last fallback for a top-level session: its title. Never a director: a repo without one must not get one by a
# guess. First match wins.
TITLE_ROLES = (
    (re.compile(r"\bPR Designer\b|^(?:des|design)\b", re.IGNORECASE), "pr-designer"),
    (re.compile(r"^(?:impl\b|fix-|i\d+(?:\s|$))", re.IGNORECASE), "pr-implementer"),
    (re.compile(r"^(?:merger?\b|m\d+(?:\s|$))", re.IGNORECASE), "pr-merger"),
    (re.compile(r"\bsecurity round\b|^secrev", re.IGNORECASE), "pr-security-review"),
    (re.compile(r"^(?:rev\b|ro\d+(?:\s|$))", re.IGNORECASE), "pr-review-owner"),
    (
        re.compile(r"^(?:probe|dbg|diag)\b|^(?:read|res|check)-", re.IGNORECASE),
        RESEARCH,
    ),
    (re.compile(r"\bPR Coordinator\b|\bLane\b", re.IGNORECASE), "pr-coordinator"),
)
# A subagent of a fleet parent: its dispatch description, then its agentType.
DESC_ROLES = (
    (
        re.compile(r"\breview\b.*\bround\b|\bround \d|\bcold read", re.IGNORECASE),
        "pr-review-subagent",
    ),
    (re.compile(r"\bmerge", re.IGNORECASE), "pr-merger"),
    (re.compile(r"\bimplement|\bimpl\b|\bbuild\b", re.IGNORECASE), "pr-implementer"),
    (
        re.compile(r"\breview owner|\bown(s|ing)? (the )?review", re.IGNORECASE),
        "pr-review-owner",
    ),
)
TYPE_ROLES = {"Explore": RESEARCH, "Plan": PLAN}


def is_role_skill(name: str) -> bool:
    return name.startswith("pr-") and name not in UTILITY_SKILLS


def _known(role: str) -> bool:
    return role == RESEARCH or is_role_skill(role)


def prompt_role(prompt: str, own_agent: str = "") -> str:
    """The role the head of a launch prompt names, or "". In order: PROMPT_ROLES, PHRASE_ROLES, the seat's own
    signature, a `(pr-x skill)`, then a brief file's name. `own_agent`: `name[role|` from the seat's first AOS_AGENT=.
    """
    head = "\n".join(
        [ln for ln in (prompt or "").splitlines() if ln.strip()][:PROMPT_HEAD_LINES]
    )
    for rx in PROMPT_ROLES:
        for m in rx.finditer(head):
            if _known(m.group(1)):
                return m.group(1)
    for rx, role in PHRASE_ROLES:
        for m in rx.finditer(head):
            if role or _known(m.group(1)):
                return role or m.group(1)
    for m in SIGNATURE.finditer(head):
        line_start = head.rfind("\n", 0, m.start()) + 1
        own = OWN_LEAD.search(head[line_start : m.start()]) or m.group(0) == own_agent
        if own and _known(m.group(2)):
            return m.group(2)
    for m in SKILL_NAMED.finditer(head):
        if _known(m.group(1)):
            return m.group(1)
    for m in BRIEF.finditer(head):
        if r := BRIEF_ROLE.search(Path(m.group(1)).name):
            return r.group(0)
    return ""


def pick_role(skills=(), prompt: str = "", title: str = "", agent_type: str = "", description: str = "",
              parent: str | None = None, own_agent: str = "") -> str:  # fmt: skip
    """One transcript's role (#98). `skills`: every skill it loaded, in order. `parent`: a subagent's parent's role.
    `own_agent`: the seat's own signature head (`name[role|`) from its first AOS_AGENT= (#121).

    A top-level session: its first role skill, the role its launch prompt names, its title, else OTHER.
    A subagent: its first role skill; for a fleet parent (or one with no role) its description, then its agentType;
    else its parent's role.
    """
    for s in skills:
        if is_role_skill(s):
            return s
    if not agent_type:
        if r := prompt_role(prompt, own_agent):
            return r
        for rx, role in TITLE_ROLES:
            if rx.search(title or ""):
                return role
        return OTHER
    parent = parent or OTHER
    if parent in FLEET_ROLES or parent == OTHER:
        for rx, role in DESC_ROLES:
            if rx.search(description or ""):
                return role
        if agent_type in TYPE_ROLES:
            return TYPE_ROLES[agent_type]
    return parent


def projects_dir() -> Path:
    return Path(
        os.environ.get("CLAUDE_PROJECTS_DIR") or Path.home() / ".claude" / "projects"
    )


def slug(path: str) -> str:
    return re.sub(r"[/.]", "-", path)


def parse_ts(value) -> datetime | None:
    if not value:
        return None
    try:
        ts = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return ts if ts.tzinfo else ts.replace(tzinfo=UTC)


def _t3_prefix(root: Path) -> str:
    """`<T3 worktree root>/<repo name>/`. Transcripts are history: T3 made those trees whether or not it runs now."""
    return f"{Path(os.environ.get('T3CODE_HOME') or Path.home() / '.t3').expanduser() / 'worktrees'}/{root.resolve().name}/"


def repo_project_dirs(
    root: Path, worktree_root: str = ".claude/worktrees"
) -> list[Path]:
    """Every project directory whose sessions ran in this repo's checkouts.

    The primary checkout, its `worktree_root` trees, and its T3 trees. A name
    that only starts with the repo's is a subdirectory (`<repo>/docs`) or a
    sibling repo (`<repo>-old`): the slug reads both as `<repo>-…`, so the
    `cwd` its transcripts record decides.
    """
    base = projects_dir()
    if not base.is_dir():
        return []
    real = str(root.resolve())
    own = slug(real)
    trees = own + slug(f"/{worktree_root.strip('/')}/")
    t3 = _t3_prefix(root)
    out = []
    for d in sorted(base.iterdir()):
        if not d.is_dir():
            continue
        if (
            d.name == own
            or d.name.startswith(trees)
            or (t3 and d.name.startswith(slug(t3)))
            or d.name.startswith(own + "-")
            and recorded_cwd(d).startswith(real + "/")
        ):
            out.append(d)
    return out


def recorded_cwd(project_dir: Path) -> str:
    """The cwd the first transcript in a project directory records, or ""."""
    for f in sorted(project_dir.glob("*.jsonl")):
        for n, e in enumerate(iter_entries(f)):
            if e.get("cwd"):
                return str(e["cwd"])
            if n >= 20:
                break
    return ""


def repo_rel(path: str, root: Path, worktree_root: str = ".claude/worktrees") -> str:
    """A file path as the repo names it, whatever checkout it was read in (`worktree_root`: AOS_WORKTREE_ROOT)."""
    p = path
    r = str(root.resolve()) + "/"
    # The repo's own worktree root, anchored at the primary checkout: a bare `/trees/` would also
    # match a file such as `docs/trees/guide.md`.
    trees = r + worktree_root.strip("/") + "/"
    if p.startswith(trees):
        rest = p[len(trees) :]
        return rest.split("/", 1)[1] if "/" in rest else rest
    t3 = _t3_prefix(root)
    if t3 and p.startswith(t3):
        rest = p[len(t3) :]
        return rest.split("/", 1)[1] if "/" in rest else rest
    return p.removeprefix(r)


READ_CMDS = {"cat", "sed", "head", "tail", "nl", "bat", "less"}
READ_EXT = re.compile(r"\.(md|py|sh|json|jsonc|toml|ya?ml|ts|tsx|js|txt|env|cfg|ini)$")


def bash_reads(command: str) -> list[str]:
    """The files a Bash command reads whole or in part: `cat f`, `sed -n 1,80p f`, `head f`.

    A relative path after a `cd <dir>` in the same command is joined to that dir.
    """
    out = []
    here = ""
    for seg in re.split(r"&&|\|\||;|\||\n", command):
        words = seg.strip().split()
        if (
            len(words) == 2
            and words[0] == "cd"
            and not any(c in words[1] for c in "$`")
        ):
            here = (
                words[1]
                if words[1].startswith("/")
                else (f"{here}/{words[1]}" if here else words[1])
            )
            continue
        if not words or words[0] not in READ_CMDS:
            continue
        if words[0] == "sed" and any(w.startswith("-i") for w in words):
            continue  # an in-place edit, not a read
        for w in words[1:]:
            if w.startswith((">", "1>")):
                break  # what follows is a write target: `cat > f`
            w = w.strip("'\"")
            if w.startswith("-") or any(c in w for c in "*?$<>{}()"):
                continue
            if READ_EXT.search(w):
                out.append(
                    os.path.normpath(
                        w if w.startswith("/") or not here else f"{here}/{w}"
                    )
                )
    return out


def exit_code(out: str) -> int | None:
    m = re.match(r"\s*Exit code (\d+)", out)
    return int(m.group(1)) if m else None


def first_error_line(out: str) -> str:
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    rest = [ln for ln in lines if not re.fullmatch(r"Exit code \d+", ln)]
    return (rest or lines or [""])[0]


def iter_entries(path: Path):
    with path.open(errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def text_of(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            b.get("text", "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        )
    return ""


@dataclass
class Stats:
    """One transcript's numbers inside a window. Sums are per message id."""

    path: str = ""
    session: str = ""
    title: str = ""
    first: datetime | None = None
    last: datetime | None = None
    turns: int = 0
    usage: Counter = field(default_factory=Counter)
    models: Counter = field(default_factory=Counter)
    efforts: Counter = field(default_factory=Counter)
    skills_loaded: list = field(default_factory=list)
    skill_usage: dict = field(default_factory=lambda: defaultdict(Counter))
    tools: Counter = field(default_factory=Counter)
    tool_result_chars: Counter = field(default_factory=Counter)
    errors: list = field(
        default_factory=list
    )  # (tool, command-or-input, first error line, exit code)
    bash: list = field(
        default_factory=list
    )  # (command, output chars, seconds or None, is_error)
    reads: Counter = field(default_factory=Counter)
    compactions: list = field(default_factory=list)  # preTokens per compaction
    # By who started it: "auto" (the harness, at its window), "manual" (a /compact: the seat, the director or
    # the seat hook), and "hook" (the /compact turns the seat hook queued, a part of "manual").
    compact_by: Counter = field(default_factory=Counter)
    rebuilds: list = field(default_factory=list)  # (gap seconds, cache tokens written)
    peak_context: int = 0
    idle_s: float = 0.0
    t3_sends: Counter = field(default_factory=Counter)  # by mode
    ttl: Counter = field(
        default_factory=Counter
    )  # turns that wrote the cache, by TTL ("1h", "5m")
    agent_type: str = ""
    description: str = ""
    cwd: str = ""
    # Role inputs, from the whole transcript whatever the window (pick_role): every skill loaded, the launch prompt.
    all_skills: list = field(default_factory=list)
    prompt: str = ""
    # Turn waste (#120), in the window: one [ts, context, tokens, tool calls, wake source] per turn; the wakes by
    # source; the text of each message sent to another seat.
    turn_log: list = field(default_factory=list)
    # The calls of each turn in turn_log, at the same index: [(tool name, shell command)] (#148, read chains).
    turn_calls: list = field(default_factory=list)
    wakes: Counter = field(default_factory=Counter)
    sent: list = field(default_factory=list)
    exports: int = 0  # shell commands that start with `export AOS_` (#118, #120)
    own_agent: str = (
        ""  # `name[role|` from the first AOS_AGENT= in the seat's own tool calls (#121)
    )

    @property
    def wall_s(self) -> float:
        return (
            (self.last - self.first).total_seconds()
            if self.first and self.last
            else 0.0
        )

    @property
    def cache_hit(self) -> float:
        total = sum(self.usage[k] for k in USAGE[:3])
        return self.usage["cache_read_input_tokens"] / total if total else 0.0

    def role(self, parent: str | None = None) -> str:
        """This transcript's pinned role (pick_role). `parent`: a subagent's parent's role."""
        return pick_role(self.all_skills, self.prompt, self.title, self.agent_type, self.description, parent,
                         self.own_agent)  # fmt: skip


PROMPT_CHARS = 20_000


# What woke a seat (#120): the user line that starts a wake, by its head. Order matters: first match wins. A line that
# is none of these (the owner typing) is a message.
WAKE_SOURCES = (
    (
        "child",
        re.compile(r"^(?:Delegated task node:|<task-notification>\s*<task-id>a)"),
    ),  # a child or subagent ended
    (
        "background",
        re.compile(r"^(?:<task-notification>|Update on pull request )"),
    ),  # a background task, a watch
    ("other", re.compile(r"^\[T3 Code: scheduled task ")),
    (
        "message",
        re.compile(r"^\[T3 Code: (?:the agent in T3 thread|this message came)"),
    ),
)
EXPORT_RX = re.compile(r"^\s*export\s+AOS_")
# Not a wake: the lines a compaction writes.
NOT_WAKE = re.compile(r"^(?:This session is being continued|<command-name>/compact|<local-command-stdout>|"
                      r"<command-message>|Caveat: )")  # fmt: skip


def wake_source(text: str) -> str | None:
    """The source of a wake from a user line's text; None for a line that wakes nothing (a compaction's)."""
    t = (text or "").lstrip()
    if not t or NOT_WAKE.match(t):
        return None
    return next((src for src, rx in WAKE_SOURCES if rx.match(t)), "message")


def note_tool_role(st: Stats, name: str, inp: dict) -> None:
    """Keep what pick_role reads from one tool call: a Skill load, the first AOS_AGENT= in a shell command."""
    if name == "Skill":
        st.all_skills.append(str(inp.get("skill") or "?"))
    elif (
        name == "Bash"
        and not st.own_agent
        and (m := OWN_AGENT.search(str(inp.get("command") or "")))
    ):
        st.own_agent = m.group(1)


def note_role_input(st: Stats, e: dict) -> None:
    """Keep what pick_role reads from one entry, in or out of the window: its tool calls, the first user text."""
    msg = e.get("message") or {}
    if e.get("type") == "assistant":
        for b in msg.get("content") or []:
            if isinstance(b, dict) and b.get("type") == "tool_use":
                note_tool_role(st, str(b.get("name") or ""), b.get("input") or {})
    elif e.get("type") == "user" and not st.prompt and not e.get("isMeta"):
        st.prompt = text_of(msg.get("content"))[:PROMPT_CHARS]


def read_stats(
    path: Path, since: datetime | None = None, until: datetime | None = None
) -> Stats:
    st = Stats(path=str(path), session=path.stem)
    seen: dict[str, dict] = {}
    pending: dict[str, tuple] = {}  # tool_use_id -> (name, input, ts)
    prev_turn_ts = None
    prev_ts = None
    manual_open = False  # a manual compaction seen, its /compact command line not yet
    turn_at: dict[str, int] = {}  # message id -> its index in st.turn_log
    wake = "other"  # the window may start inside a wake
    for e in iter_entries(path):
        etype = e.get("type")
        if etype == "custom-title":
            st.title = e.get("customTitle") or st.title
            continue
        if not st.cwd and e.get("cwd"):
            st.cwd = str(e["cwd"])
        note_role_input(st, e)
        ts = parse_ts(e.get("timestamp"))
        if ts is not None and ((since and ts < since) or (until and ts >= until)):
            continue
        if ts is not None:
            st.first = st.first or ts
            if prev_ts and (ts - prev_ts).total_seconds() > IDLE_GAP_S:
                st.idle_s += (ts - prev_ts).total_seconds()
            st.last = prev_ts = ts
        if etype == "system" and e.get("subtype") == "compact_boundary":
            meta = e.get("compactMetadata") or {}
            st.compactions.append(meta.get("preTokens") or 0)
            st.compact_by[str(meta.get("trigger") or "?")] += 1
            manual_open = meta.get("trigger") == "manual"
        elif etype == "assistant":
            msg = e.get("message") or {}
            mid = msg.get("id") or e.get("uuid")
            usage = msg.get("usage") or {}
            if mid not in seen:
                seen[mid] = usage
                st.turns += 1
                st.models[msg.get("model") or "?"] += 1
                if e.get("effort"):
                    st.efforts[e["effort"]] += 1
                for k in USAGE:
                    st.usage[k] += usage.get(k) or 0
                cc = usage.get("cache_creation") or {}
                w1, w5 = (
                    cc.get("ephemeral_1h_input_tokens") or 0,
                    cc.get("ephemeral_5m_input_tokens") or 0,
                )
                if not (w1 or w5) and usage.get("cache_creation_input_tokens"):
                    w5 = usage[
                        "cache_creation_input_tokens"
                    ]  # no breakdown: count it as 5m
                if w1 or w5:
                    st.ttl["1h" if w1 >= w5 else "5m"] += 1
                skill = e.get("attributionSkill")
                if skill:
                    su = st.skill_usage[skill]
                    su["turns"] += 1
                    for k in USAGE:
                        su[k] += usage.get(k) or 0
                ctx = sum(usage.get(k) or 0 for k in USAGE[:3])
                st.peak_context = max(st.peak_context, ctx)
                turn_at[mid] = len(st.turn_log)
                st.turn_log.append(
                    [
                        ts.isoformat() if ts else "",
                        ctx,
                        ctx + (usage.get("output_tokens") or 0),
                        0,
                        wake,
                    ]
                )
                st.turn_calls.append([])
                written = usage.get("cache_creation_input_tokens") or 0
                if prev_turn_ts and ts and written >= REBUILD_MIN_TOKENS:
                    gap = (ts - prev_turn_ts).total_seconds()
                    ttl = (
                        LONG_TTL_S
                        if e.get("promptCacheRequested") == "1h"
                        else SHORT_TTL_S
                    )
                    if gap > ttl:
                        st.rebuilds.append((gap, written))
                prev_turn_ts = ts or prev_turn_ts
            for b in msg.get("content") or []:
                if not isinstance(b, dict) or b.get("type") != "tool_use":
                    continue
                name, inp = b.get("name") or "?", b.get("input") or {}
                st.tools[name] += 1
                if mid in turn_at:
                    st.turn_log[turn_at[mid]][3] += 1
                    st.turn_calls[turn_at[mid]].append(
                        (name, str(inp.get("command") or ""))
                    )
                pending[b.get("id")] = (name, inp, ts)
                if name == "Skill":
                    st.skills_loaded.append(str(inp.get("skill") or "?"))
                elif name == "Read" and inp.get("file_path"):
                    st.reads[str(inp["file_path"])] += 1
                elif name == "Bash":
                    for f in bash_reads(str(inp.get("command") or "")):
                        st.reads[f] += 1
                    st.exports += bool(EXPORT_RX.match(str(inp.get("command") or "")))
                elif name.endswith("t3_thread_send"):
                    st.t3_sends[str(inp.get("mode") or "default")] += 1
                    st.sent.append(str(inp.get("message") or "")[:4000])
        elif etype == "user":
            content = (e.get("message") or {}).get("content")
            if isinstance(content, str) and COMPACT_CMD in content:
                # The command line of the compaction just before it: a tagged one is the hook's. A tagged line with
                # no compaction before it never ran, and is not counted.
                if manual_open and HOOK_COMPACT in content:
                    st.compact_by["hook"] += 1
                manual_open = False
            if (
                not e.get("isMeta")
                and not (
                    isinstance(content, list)
                    and any(
                        isinstance(b, dict) and b.get("type") == "tool_result"
                        for b in content
                    )
                )
                and (src := wake_source(text_of(content))) is not None
            ):
                wake = src
                st.wakes[src] += 1
            if not isinstance(content, list):
                continue
            for b in content:
                if not isinstance(b, dict) or b.get("type") != "tool_result":
                    continue
                name, inp, call_ts = pending.pop(b.get("tool_use_id"), ("?", {}, None))
                out = text_of(b.get("content"))
                st.tool_result_chars[name] += len(out)
                err = bool(b.get("is_error"))
                if err:
                    what = (
                        inp.get("command")
                        or inp.get("file_path")
                        or inp.get("skill")
                        or ""
                    )
                    first = first_error_line(out)
                    st.errors.append((name, str(what), first[:300], exit_code(out)))
                if name == "Bash":
                    secs = (ts - call_ts).total_seconds() if ts and call_ts else None
                    st.bash.append((str(inp.get("command") or ""), len(out), secs, err))
    return st


def subagent_paths(session_path: Path) -> list[Path]:
    d = session_path.with_suffix("") / "subagents"
    return sorted(d.rglob("agent-*.jsonl")) if d.is_dir() else []


def read_meta(agent_path: Path) -> dict:
    meta = agent_path.with_suffix(".meta.json")
    try:
        return json.loads(meta.read_text())
    except (OSError, ValueError):
        return {}


def find_session(session_id: str) -> Path | None:
    base = projects_dir()
    hits = list(base.glob(f"*/{session_id}.jsonl")) if base.is_dir() else []
    return hits[0] if hits else None


def session_summary(path: Path) -> dict:
    """The numbers a session report's front matter carries, top-level and subagents."""
    st = read_stats(path)
    subs = [read_stats(p) for p in subagent_paths(path)]
    sub_usage = Counter()
    for s in subs:
        sub_usage.update(s.usage)
    return {
        "started": st.first.strftime("%Y-%m-%dT%H:%MZ") if st.first else "",
        "turns": st.turns,
        "tokens_input": st.usage["input_tokens"],
        "tokens_cache_write": st.usage["cache_creation_input_tokens"],
        "tokens_cache_read": st.usage["cache_read_input_tokens"],
        "tokens_output": st.usage["output_tokens"],
        "cache_hit": f"{st.cache_hit:.3f}",
        "peak_context": st.peak_context,
        "compactions": len(st.compactions),
        "cache_rebuilds": len(st.rebuilds),
        "subagents": len(subs),
        "subagent_tokens_output": sub_usage["output_tokens"],
        "subagent_tokens_cache_read": sub_usage["cache_read_input_tokens"],
    }
