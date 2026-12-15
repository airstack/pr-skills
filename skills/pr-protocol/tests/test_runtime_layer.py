"""The runtime layer (#89): skills name operations, never tools; runbooks per role, harness and T3.

Release gates from the spec (docs/specs/2026-12-09-repo-config-and-runtime-layers.md, "Tests and release gates"):
1. the tool-name guard, 2. the operation form, 4. the matrix, with each `aos-setup.py check` state and `pick` (#90).
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[2]
PROTOCOL = SKILLS / "pr-protocol"
RUNTIME = PROTOCOL / "runtime"
LOADER = PROTOCOL / "scripts" / "aos-read-protocol.py"
sys.path.insert(0, str(PROTOCOL / "scripts"))
import aos_models  # noqa: E402
import aos_protocol  # noqa: E402
from models_fixture import CHECK_STATES, MODELS, setup_state  # noqa: E402

HARNESSES = ("claude", "codex", "grok", "antigravity", "unknown")
# Read limits: Claude Code's Read tool reads 2000 lines by default and refuses a file of about 25k tokens.
READ_MAX_LINES, READ_MAX_CHARS = 2000, 25_000 * 4
LOADER_MAX_BYTES = 30_000  # Claude Code's Bash output limit: one page fits (#145)

# The tool names only runtime/*.md may write (spec item 1, and the T3 and Claude Code tools the skills named before).
TOOLS = re.compile(
    r"delegate_task|\bt3_|TaskStop|\bMonitor\b|T3CODE|CLAUDE_CODE_SESSION_ID|`Agent`|\bAgent tool\b|SendMessage"
    r"|(?:un)?watch_pull_request|(?:un)?link_pull_request|schedule_task|list_scheduled_tasks|task_cancel"
    r"|orchestrator_capabilities|run_in_background|subagent_type|\bSkill tool\b"
)
SPAN = re.compile(r"`[^`\n]*`")


def skill_text_files() -> list[Path]:
    """Every skill and role reference: all Markdown under pr-*/, less tests and the runbook pieces."""
    return sorted(
        p
        for p in SKILLS.glob("pr-*/**/*.md")
        if "tests" not in p.relative_to(SKILLS).parts and RUNTIME not in p.parents
    )


def _text(path: Path) -> str:
    text = path.read_text(encoding="utf-8")
    if path == PROTOCOL / "SKILL.md":  # the Roles table's ops column lists the ops; it does not use them
        text = re.sub(r"^## Roles\n.*?(?=^## )", "", text, flags=re.M | re.S)
    return text


def role_text(role: str) -> str:
    """The text a role reads: its own skill directory, and the pr-protocol files the loader lists for it."""
    own = [p for p in skill_text_files() if p.relative_to(SKILLS).parts[0] == role]
    text = [_text(p) for p in own]
    for entry in aos_models.builtin_reads(aos_models.reads_key(role)):  # the built-in required reads (#145)
        if entry == "@runbook":
            continue
        path = aos_protocol.entry_path(entry, SKILLS.parents[1])
        if "#" in entry:
            lines = path.read_text(encoding="utf-8").splitlines()
            a, b = aos_protocol.cut(lines, entry.split("#", 1)[1])
            text.append("\n".join(lines[a - 1 : b]))
        else:
            text.append(_text(path))
    return "\n".join(text)


def uses(text: str) -> list[str]:
    found = set(aos_protocol.OP_USE.findall(text))
    return [op for op in aos_protocol.OPS if op in found] + sorted(found - set(aos_protocol.OPS))


ROLES = sorted(aos_protocol.roles(PROTOCOL))


# --- 1. the tool-name guard ----------------------------------------------------------------------------------


def test_no_skill_text_names_a_tool():
    hits = []
    for md in skill_text_files():
        for n, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
            if m := TOOLS.search(line):
                hits.append(f"{md.relative_to(SKILLS)}:{n}: {m.group(0)}")
    assert not hits, "name an operation (`OP|<name>`); the tool goes in runtime/*.md:\n" + "\n".join(hits)


def test_the_guard_is_not_blind():
    pieces = "\n".join(p.read_text() for p in RUNTIME.glob("*.md"))
    for name in ("delegate_task", "t3_thread_send", "TaskStop", "Monitor", "T3CODE_THREAD_ID", "`Agent`",
                 "CLAUDE_CODE_SESSION_ID"):  # fmt: skip
        assert TOOLS.search(name), name
        assert name in pieces, name
    assert not TOOLS.search("An agent reads it. The agent tools differ.")  # a bare "agent" is prose
    assert TOOLS.search("call the Skill tool again") and not TOOLS.search("your skill loader")


# --- 2. the operation form -----------------------------------------------------------------------------------


def test_every_operation_in_skill_text_is_known_and_has_a_generic_section():
    _, generic = aos_protocol.sections(RUNTIME / "generic.md")
    assert list(generic) == list(aos_protocol.OPS), "generic.md covers every operation, in order"
    bad = []
    for md in skill_text_files():
        for op in set(aos_protocol.OP_USE.findall(md.read_text(encoding="utf-8"))):
            if op not in generic:
                bad.append(f"{md.relative_to(SKILLS)}: OP|{op}")
    assert not bad, bad


def test_no_runtime_file_has_a_section_for_an_unknown_operation():
    for piece in sorted(RUNTIME.glob("*.md")):
        text = piece.read_text(encoding="utf-8")
        heads = re.findall(r"^## (.*)$", text, re.M)
        assert all(h.startswith("OP|") for h in heads), (piece.name, heads)
        names = [h.removeprefix("OP|") for h in heads]
        assert len(names) == len(set(names)), piece.name
        assert set(names) <= set(aos_protocol.OPS), (piece.name, set(names) - set(aos_protocol.OPS))


def test_a_runtime_section_cites_no_other_operation():
    # A runbook holds only its role's operations: a section that points at another one could dangle.
    for piece in sorted(RUNTIME.glob("*.md")):
        _, secs = aos_protocol.sections(piece)
        for op, body in secs.items():
            assert not aos_protocol.OP_USE.findall(body), (piece.name, op)


def test_no_skill_text_writes_an_operation_name_bare_in_a_code_span():
    bare = {f"`{op}`" for op in aos_protocol.OPS}
    hits = [
        f"{md.relative_to(SKILLS)}:{n}: {span}"
        for md in skill_text_files()
        for n, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1)
        for span in SPAN.findall(line)
        if span in bare
    ]
    assert not hits, "write `OP|<name>`:\n" + "\n".join(hits)


def raw_pipes_in_table_cells(text: str) -> list[str]:
    """Code spans in a table row with a raw `|`, and an operation written `OP|x` outside one: GitHub ends the cell
    at a raw `|`, even inside backticks."""
    out = []
    for line in text.splitlines():
        if line.lstrip().startswith("|"):
            out += [s for s in SPAN.findall(line) if re.search(r"(?<!\\)\|", s)]
            out += re.findall(r"\bOP\|[a-z][a-z-]*", SPAN.sub("", line))
    return out


def test_a_table_cell_escapes_its_pipes():
    assert raw_pipes_in_table_cells("| `WARN|x` | y |") == ["`WARN|x`"]
    assert raw_pipes_in_table_cells("| `OP\\|watch-pr` | y |\nprose `OP|watch-pr`") == []
    assert raw_pipes_in_table_cells("| do OP|watch-pr | y |") == ["OP|watch-pr"]
    assert raw_pipes_in_table_cells("| do OP\\|watch-pr | y |") == []
    assert aos_protocol.OP_USE.findall("| `OP\\|watch-pr` |") == aos_protocol.OP_USE.findall("`OP|watch-pr`")
    hits = []
    for md in skill_text_files() + sorted(RUNTIME.glob("*.md")):
        hits += [f"{md.relative_to(SKILLS)}: {s}" for s in raw_pipes_in_table_cells(md.read_text(encoding="utf-8"))]
    assert not hits, "write `\\|` inside a table cell:\n" + "\n".join(hits)


# --- 4. the matrix -------------------------------------------------------------------------------------------


@pytest.fixture(scope="session")
def checks(tmp_path_factory) -> dict[str, tuple[Path, Path]]:
    """One fixture checkout and state dir per `check` state, shared: the loader and `pick` only read them (the
    runbook writes are atomic and the same bytes)."""
    out = {}
    for check in CHECK_STATES:
        base = tmp_path_factory.mktemp(f"check-{check}")
        setup_state(base / "repo", base / "state", check)
        out[check] = (base / "repo", base / "state")
    return out


def _env(harness: str, t3: bool, state: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items()
           if k not in ("CLAUDECODE", "T3CODE_THREAD_ID", "AOS_SKILLS_DIR", "AOS_AGENT", "AOS_MIGRATIONS_DIR")}
    env.update(AOS_DIR=str(state), AOS_RUNTIME=harness, AOS_T3="1" if t3 else "0")
    return env


def load(role: str, harness: str, t3: bool, state: Path, cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(LOADER), role, *args], capture_output=True, text=True,
                          env=_env(harness, t3, state), cwd=cwd, timeout=30)


# The runbook does not depend on the `check` state, so the runbook checks run in the `ok` state only. The setup
# lines depend on the state and the role's class, not the harness: `test_setup_matrix` covers them.
@pytest.mark.parametrize("t3", [True, False], ids=["t3", "no-t3"])
@pytest.mark.parametrize("harness", HARNESSES)
@pytest.mark.parametrize("role", ROLES)
def test_matrix(checks, role, harness, t3):
    repo, state = checks["ok"]
    out = load(role, harness, t3, state, repo, "--max-chars", "10000000")  # one page: every entry
    refused = role in aos_protocol.NEEDS_T3 and not t3
    assert out.returncode == (1 if refused else 0), out.stdout + out.stderr
    lines = out.stdout.splitlines()
    assert lines[0] == f"RUNTIME|harness={harness}|t3={'yes' if t3 else 'no'}"
    assert lines[1] == "SETUP|ok"
    if refused:
        assert lines[2] == f"ROLE|unsupported|{role}|needs t3"
    assert lines[-1].startswith("READ|done|") and not any(ln.startswith("READ|missing|") for ln in lines)
    runbook = Path(next(m.group(1) for ln in lines if (m := re.match(r"==> (\S+/runtime/\S+\.md) \(", ln))))
    text = runbook.read_text(encoding="utf-8")
    # The runbook is within Read limits and ends in its marker.
    assert len(text.splitlines()) < READ_MAX_LINES and len(text) < READ_MAX_CHARS
    assert text.splitlines()[-1] == f"RUNBOOK|end|{role}|{runbook.stem.rsplit('-', 1)[1]}"
    assert str(repo) not in text and "/home/" not in text  # stable bytes: no path, no session
    # The ops column, the role's skill text and the runbook's sections all match.
    column = aos_protocol.role_ops(role)
    sections = [h.removeprefix("OP|") for h in re.findall(r"^## (OP\|.*)$", text, re.M)]
    assert column == uses(role_text(role)) == sections, (column, uses(role_text(role)), sections)
    # A role that runs background tasks has the wait rules (#72): under T3, the taskIds rule of t3_background_wait.
    if "background" in column:
        assert "wait" in column, role
        if t3:
            assert 'taskIds: ["<id>"]' in text and "None of these IDs is running" in text, role
    # Reading a seat is part of OP|message-seat in every runbook, apart from sending to it: a send wakes the seat.
    if "message-seat" in sections:
        body = text.split("## OP|message-seat\n", 1)[1].split("\n## ", 1)[0]
        assert "**Read a seat**" in body and "Never" in body.split("**Read a seat**", 1)[1], (role, harness, t3)
    # No operation without a section or a named fallback.
    flat = " ".join(role_text(role).split())
    for op in column:
        body = text.split(f"## OP|{op}\n", 1)[1].split("\n## ", 1)[0]
        if aos_protocol.unsupported(body) and not refused:
            assert re.search(rf"`OP\\?\|{op}`[^.]*?UNSUPPORTED:", flat), f"{role}: name a fallback next to OP|{op}"
    # A no-T3 Claude Code runbook names no other vendor's model.
    if harness == "claude" and not t3:
        assert not re.search(r"(?i)\b(gpt|gemini|grok|composer|codex)\b|\bo[134]-", text), role


# One role of each class: an owner-started role, a role that never stops at setup, a role that needs T3.
SETUP_ROLES = ("pr-implementer", "pr-setup-machine", "pr-director")


def test_the_setup_roles_cover_each_class():
    assert "pr-implementer" not in aos_models.NEVER_STOP and "pr-setup-machine" in aos_models.NEVER_STOP
    assert "pr-director" in aos_protocol.NEEDS_T3 and set(SETUP_ROLES) <= set(ROLES)


@pytest.mark.parametrize("check", CHECK_STATES)
@pytest.mark.parametrize("t3", [True, False], ids=["t3", "no-t3"])
@pytest.mark.parametrize("role", SETUP_ROLES)
def test_setup_matrix(checks, role, t3, check):
    repo, state = checks[check]
    out = load(role, "claude", t3, state, repo)
    refused = role in aos_protocol.NEEDS_T3 and not t3
    stop = check in aos_models.STOP_STATES and role not in aos_models.NEVER_STOP
    assert out.returncode == (1 if refused or stop else 0), out.stdout + out.stderr
    assert len(out.stdout.encode()) < LOADER_MAX_BYTES
    lines = out.stdout.splitlines()
    assert lines[0] == f"RUNTIME|harness=claude|t3={'yes' if t3 else 'no'}"
    # The setup lines come next, one per true state, before any ROLE| line: they survive a cut.
    setup = [ln for ln in lines if ln.startswith("SETUP|")]
    assert lines[1 : 1 + len(setup)] == setup and setup[0].startswith(f"SETUP|{check}")
    if check in aos_models.STOP_STATES:
        assert f"|{'stop' if stop else 'go'}|" in setup[0]
    if refused:
        assert lines[1 + len(setup)] == f"ROLE|unsupported|{role}|needs t3"
    assert lines[-1].startswith(("READ|done|", "PAGE|1/")), lines[-1]  # a long list pages (#145)


def test_a_harness_intro_replaces_the_generic_one_and_t3_adds_to_it():
    intro = {n: aos_protocol.sections(RUNTIME / f"{n}.md")[0] for n in ("generic", "claude", "t3")}
    off = aos_protocol.runbook("pr-implementer", "claude", False)
    assert intro["claude"] in off and intro["generic"] not in off
    assert off.count("session id") == intro["claude"].count("session id")
    on = aos_protocol.runbook("pr-implementer", "claude", True)
    assert intro["claude"] in on and intro["t3"] in on and "`T3|pin`" in on
    assert intro["generic"] in aos_protocol.runbook("pr-implementer", "unknown", False)
    for name in ("codex", "grok", "antigravity"):  # a harness intro keeps the ids line generic.md had
        assert "aos_runtime.py session" in aos_protocol.runbook("pr-implementer", name, False), name


def test_the_runbook_layers_t3_then_the_harness_then_generic():
    _, t3 = aos_protocol.sections(RUNTIME / "t3.md")
    _, claude = aos_protocol.sections(RUNTIME / "claude.md")
    _, generic = aos_protocol.sections(RUNTIME / "generic.md")
    on = aos_protocol.runbook("pr-owner", "claude", True)
    off = aos_protocol.runbook("pr-owner", "claude", False)
    plain = aos_protocol.runbook("pr-owner", "unknown", False)
    assert t3["message-seat"] in on and claude["message-seat"] in off and generic["message-seat"] in plain
    # start-read: the T3 text, then the harness's (the `then: harness` marker, #91).
    t3_read = t3["start-read"].removesuffix(aos_protocol.THEN_HARNESS).rstrip()
    assert f"{t3_read}\n\n{claude['start-read']}" in on and claude["start-read"] in off and generic["start-read"] in plain
    assert generic["link-pr"] in off and t3["link-pr"] in on
    assert "<your role>" not in on and "--launched-by pr-owner" in on


# --- 4. the matrix: `pick` (#90) -------------------------------------------------------------------------------

PICK_LINE = re.compile(r"^(PICK\|(t3|harness|self)\|kind=(seat|read)\||NOTE\|[^|]+: |GAP\|[^|]+\|wanted=[^|]+\|candidates=[^|]+\|ask=owner$)")


# Representative role keys: a seat with an entry, a read with an entry, a need-all read, a role with no entry (the
# built-in policy). The kind, not the key, decides the line form. States that leave `pick`'s inputs as in `ok`
# (policy-changed, stale, unknown-model for these roles) give the same output, so they are left out.
PICK_ROLES = ("implementer", "review-reader", "security-slice", "coordinator")
PICK_STATES = ("ok", "missing-machine", "broken", "missing-policy", "degraded")


def test_the_pick_roles_cover_each_kind():
    from models_fixture import POLICY

    kinds = {aos_models.ROLES[r][0] for r in PICK_ROLES}
    assert kinds == {"seat", "read"} and "coordinator" not in POLICY["roles"]
    assert POLICY["roles"]["security-slice"]["need"] == "all" and set(PICK_STATES) <= set(CHECK_STATES)


@pytest.mark.parametrize("check", PICK_STATES)
@pytest.mark.parametrize("t3", [True, False], ids=["t3", "no-t3"])
@pytest.mark.parametrize("harness", HARNESSES)
@pytest.mark.parametrize("role", PICK_ROLES)
def test_pick_matrix(checks, role, harness, t3, check):
    repo, state = checks[check]
    env = _env(harness, t3, state)
    env["AOS_AGENT"] = "x[pr-coordinator|claude-opus-5-5:high]@m"  # the own model: the case most likely to give harness
    out = subprocess.run([sys.executable, str(MODELS), "pick", role], capture_output=True, text=True, env=env,
                         cwd=repo, timeout=30)
    assert out.returncode == 0, out.stdout + out.stderr
    lines = out.stdout.splitlines()
    assert all(PICK_LINE.match(ln) for ln in lines), lines
    assert any(ln.startswith(("PICK|", "GAP|")) for ln in lines), lines
    kind = aos_models.ROLES[role][0]
    assert all(f"|kind={kind}|" in ln for ln in lines if ln.startswith("PICK|"))
    if kind == "seat" and t3:
        assert not any(ln.startswith("PICK|harness|") for ln in lines), lines
    # No files at all: @top is the home vendor's catalog top models (#91). On Claude Code a need-all read runs on two
    # models (the own one as PICK|self); a harness whose vendor has no shipped top model keeps one PICK|self.
    if check == "missing-policy" and role == "security-slice":
        picks = [ln for ln in lines if ln.startswith("PICK|")]
        if harness == "claude":
            assert picks == ["PICK|self|kind=read|effort=medium",
                             "PICK|harness|kind=read|model=claude-fable-5-2|effort=medium|slug=claude-fable-5-2"], picks
        else:
            assert picks == ["PICK|self|kind=read|effort=medium"], picks


# --- reads through `pick` (#91) -------------------------------------------------------------------------------

# Each read role key and the role skills that start its reads (spec part 5, "Role keys"; part 7).
READ_CALLERS = {
    "review-reader": ("pr-owner",),
    "security-reader": ("pr-owner", "pr-coordinator"),  # #113
    "security-slice": ("pr-security-review",),
    "council": ("pr-designer",),
    "reader": ("pr-director",),
}
CALLERS = sorted({r for rs in READ_CALLERS.values() for r in rs})
MODEL_FAMILY = re.compile(r"(?i)\b(haiku|sonnet|opus|fable)\b|claude-[a-z]+-\d")


def own_text(role: str) -> str:
    return "\n".join(_text(p) for p in skill_text_files() if p.relative_to(SKILLS).parts[0] == role)


def section(text: str, op: str) -> str:
    """The op's section, with its line breaks as spaces."""
    return " ".join(text.split(f"## OP|{op}\n", 1)[1].split("\n## ", 1)[0].split())


def test_every_read_role_key_has_a_caller():
    assert {k for k, (kind, _) in aos_models.ROLES.items() if kind == "read"} == set(READ_CALLERS)


@pytest.mark.parametrize("key", sorted(READ_CALLERS))
def test_a_read_caller_names_pick_with_its_role_key(key):
    for role in READ_CALLERS[key]:
        assert re.search(rf"aos-models\.py pick {re.escape(key)}\b", " ".join(own_text(role).split())), (role, key)
        assert "start-read" in aos_protocol.role_ops(role), role


def test_the_security_lead_is_one_seat_from_pick():
    # Spec part 5: `security-lead` is a seat with need: first; the two-vendor check is `security-slice`, need: all.
    text = " ".join(own_text("pr-security-review").split())
    assert "aos-models.py pick security-lead" in text
    assert not re.search(r"(?i)two (independent )?reviewers|one per model|PHASE 1 DONE|<letter>-n", text)
    assert '"Reviewers"' not in text
    # The director's launch, its title, the lead's signature, its message to the director, and the draft check.
    seats = " ".join((SKILLS / "pr-director" / "references" / "seats.md").read_text(encoding="utf-8").split())
    assert "aos-models.py pick security-lead" in seats and "board.py title security --issue" in seats
    assert "AOS_SKILL=pr-security-review" in text and "AOS_EXECUTION" in text
    assert "message-seat" in aos_protocol.role_ops("pr-security-review") and "`OP|message-seat`" in text
    assert "<state>/security-review/<date>/<slice>-<model>.md" in text and "**Check the draft**" in text


def test_the_gate_sets_the_council_size_and_pick_its_models():
    # #91: the gate sets the size (none, one, three), the policy sets only the models; members cycle the PICK| lines.
    seats = " ".join((SKILLS / "pr-director" / "references" / "seats.md").read_text(encoding="utf-8").split())
    assert "Its council reads belong to the designer" in seats
    designs = " ".join(own_text("pr-designer").split()).split("## Council under a director", 1)[1].split("## ", 1)[0]
    for want in ("- One member: one contract or gate.",
                 "- Three members: a new surface, a contract change, a security gate, or a spec PR.",
                 "aos-models.py pick council`: the policy sets the models, never the size",
                 "**Size** = the gate size or the number of `PICK|` lines, whichever is larger",
                 "start again at the first line", "A line used twice is a second, independent read on that route",
                 "One member: its answer is the review. Three: two that agree are the decision. More than three: a "
                 "majority decides."):
        assert want in designs, want
    # #114: the built-in council effort is medium; a repo raises it in config.json.
    assert aos_models.role_entry(None, "council") == {"models": ["@top"], "need": "all", "effort": "medium"}
    assert "(the built-in council effort is `medium`; a repo raises it in its `config.json`)" in designs


def test_the_security_lead_needs_no_director_and_flags_one_model():
    text = " ".join((SKILLS / "pr-security-review" / "SKILL.md").read_text(encoding="utf-8").split())
    assert "Send a director a message (`OP|message-seat`) only when your brief names its thread" in text
    assert "follow `models.md`, \"Gaps\", item 1 or 2" in text
    assert "Fewer than two `PICK|` lines: the report's Reads row says \"one model\", and tell the user" in text
    assert "first `PICK|` line whose model differs from your own; with none, its first line" in text
    assert aos_models.role_entry(None, "security-slice") == {"models": ["@top"], "need": "all", "effort": "medium"}
    setup = " ".join((SKILLS / "pr-setup" / "SKILL.md").read_text(encoding="utf-8").split())
    assert '`council` and `security-slice`: `{"models": ["@top"], "need": "all", "effort": "medium"}`' in setup


READ_BRIEFS = ("pr-owner/review-subagent-prompt.md", "pr-security-review/references/reviewer-briefs.md",
               "pr-security-review/SKILL.md", "pr-director/references/readers.md", "pr-designer/SKILL.md")


@pytest.mark.parametrize("path", READ_BRIEFS)
def test_every_read_brief_says_read_only(path):
    # T3's delegate_task has no read-only flag: the brief text carries it (#91).
    assert "Read-only: change no files, post nothing" in " ".join((SKILLS / path).read_text(encoding="utf-8").split())


def test_t3_says_read_only_comes_from_the_brief():
    _, t3 = aos_protocol.sections(RUNTIME / "t3.md")
    assert "no read-only flag: read-only comes from the brief text" in " ".join(t3["start-read"].split())


def test_a_threaded_review_read_loads_its_skill_so_the_hook_gives_it_a_compact_point():
    # #115: the seat hook sets a role only on a skill load. A review read in its own T3 thread loads
    # pr-reviewer, and so gets the review-reader compact point.
    raw = (SKILLS / "pr-owner" / "review-subagent-prompt.md").read_text(encoding="utf-8")
    text = " ".join(raw.split())
    assert text.count("Use the pr-reviewer skill. Run aos-read-protocol.py pr-reviewer "
                      "--launched-by pr-owner --seat [SEAT].") == 2
    assert text.count("If the skill loader is unavailable read [SKILL_FILE]") == 2
    sys.path.insert(0, str(PROTOCOL / "scripts"))
    import aos_transcripts

    brief = raw.split("prompt: |\n", 1)[1]
    assert aos_transcripts.prompt_role(brief) == "pr-reviewer"
    _, t3 = aos_protocol.sections(RUNTIME / "t3.md")
    assert ("A review read's brief opens with `Use the pr-reviewer skill.`: the read loads it with its Skill "
            "tool, so the seat hook gives it the `review-reader` compact point (#115)") in " ".join(t3["start-read"].split())


def test_each_review_read_has_its_own_tree():
    # Two review reads (need: all) never share a tree, and only the first may fix in-round (#91).
    text = " ".join((SKILLS / "pr-owner" / "review-subagent-prompt.md").read_text(encoding="utf-8").split())
    assert "`rev-<pr>-r<n>-<k>`" in text and "`rev-<pr>-cold-<k>`" in text
    assert not re.search(r"`rev-<pr>-(r<n>|cold)`", text)
    assert "Only the read on the first `PICK|` line may fix the trivial class" in text
    owner = " ".join((SKILLS / "pr-owner" / "SKILL.md").read_text(encoding="utf-8").split())
    assert "A later round resumes each round-1 reader when your runtime can" in owner
    assert "the round-1 reader**" not in owner


def test_pick_runs_with_the_signature_exported():
    # `pick` reads the own model from AOS_AGENT; without it a read under T3 never gets PICK|harness.
    # #103: `pick` is a read: under T3 it may read the identity record instead (test_seat_identity.py).
    rule = " ".join((PROTOCOL / "references" / "models.md").read_text(encoding="utf-8").split())
    assert "Run `pick` with `AOS_AGENT` and `AOS_SKILL` exported, or under T3 with them recorded" in rule
    core = " ".join((PROTOCOL / "SKILL.md").read_text(encoding="utf-8").split())
    assert "Read-only lookup without a seat requires a unique binding" in core and "AOS_EXECUTION" in core


@pytest.mark.parametrize("role", CALLERS)
def test_no_read_caller_names_a_model_family(role):
    hits = MODEL_FAMILY.findall(own_text(role))
    assert not hits, f"{role}: the model comes only from `pick`: {hits}"


def test_the_model_family_guard_is_not_blind():
    assert MODEL_FAMILY.search("readers: summary=haiku:low:fresh") and MODEL_FAMILY.search("on claude-opus-5-5")
    assert not MODEL_FAMILY.search("pick reader; the opposite model")


@pytest.mark.parametrize("harness", HARNESSES)
@pytest.mark.parametrize("role", CALLERS)
def test_a_read_callers_start_read_maps_every_pick_kind(role, harness):
    # Under T3: a PICK|t3 read starts on the line's instance, model and options; the runtime picks the tool (#144).
    # A read on the own instance can get PICK|harness, so the T3 section maps that too.
    off = section(aos_protocol.runbook(role, harness, False), "start-read")
    on = section(aos_protocol.runbook(role, harness, True), "start-read")
    for want in ("PICK|t3", "that instance and model, with each `opt.` field as an option", "PICK|harness", "PICK|self",
                 "references/models.md"):
        assert want in on, (role, harness, want)
    # Without T3: the harness's own subagent tool, with the slug as its model name. PICK|t3 starts nothing, and the
    # user hears of it. Under T3 the harness's part follows the T3 part whole.
    for want in ("**From a pick.**", "PICK|harness", "PICK|self", "references/models.md",
                 "Without T3, a `PICK|t3` line cannot start: start nothing, and tell the user"):
        assert want in off, (role, harness, want)
    assert "`model` = its `slug`" in off or "`slug` as the tool's model name" in off, (role, harness)
    assert on.endswith(off) and on.index("PICK|t3|kind=read") < on.index(off), (role, harness)


def test_under_t3_claude_keeps_its_read_rules():
    # The T3 start-read section adds to the harness's (#91): a Claude Code read under T3 still has the no-fork rule,
    # the keep-reader cache rule (pr-director readers.md, "Keep or fresh") and the no-compaction line. #144: no
    # subagent type and no T3 tool: the runtime picks the tool.
    on = section(aos_protocol.runbook("pr-director", "claude", True), "start-read")
    for want in ("Never `fork`", "`subagentPromptCacheTtl`", "An `Agent` subagent cannot be compacted"):
        assert want in on, want
    for gone in ("subagent_type", "`delegate_task`", "task_status", "t3_thread_send"):
        assert gone not in on, gone
    assert aos_protocol.THEN_HARNESS not in aos_protocol.runbook("pr-director", "claude", True)


def test_then_harness_adds_the_next_layer_only_where_marked(tmp_path):
    rt = tmp_path / "runtime"
    rt.mkdir()
    (tmp_path / "SKILL.md").write_text("## Roles\n\n| r | s | ops | refs |\n| :- | :- | :- | :- |\n"
                                       "| x | `pr-x` | `OP\\|start-read`, `OP\\|wait` | none |\n\n## Next\n")
    (rt / "t3.md").write_text(f"# T3\n\n## OP|start-read\n\nT3 READ\n\n{aos_protocol.THEN_HARNESS}\n\n"
                              "## OP|wait\n\nT3 WAIT\n")
    (rt / "claude.md").write_text("# C\n\n## OP|start-read\n\nCLAUDE READ\n\n## OP|wait\n\nCLAUDE WAIT\n")
    (rt / "generic.md").write_text("# G\n\n## OP|start-read\n\nGENERIC READ\n\n## OP|wait\n\nGENERIC WAIT\n")
    on = aos_protocol.runbook("pr-x", "claude", True, tmp_path)
    assert "T3 READ\n\nCLAUDE READ" in on and "GENERIC READ" not in on
    assert "T3 WAIT" in on and "CLAUDE WAIT" not in on  # no marker: T3 replaces
    assert "T3 READ\n\nGENERIC READ" in aos_protocol.runbook("pr-x", "unknown", True, tmp_path)
    assert "T3 READ" not in aos_protocol.runbook("pr-x", "claude", False, tmp_path)


# --- #144: the runtime decides the tool --------------------------------------------------------------------------

SUBAGENT_TOOLS = re.compile(r"delegate_task|`Agent`|\bAgent tool\b|spawn_agent|SendMessage|task_status|t3_thread_send"
                            r"|\bTask\b tool|`Task`")  # fmt: skip


@pytest.mark.parametrize("piece", sorted(p.name for p in RUNTIME.glob("*.md")))
def test_no_pick_line_in_a_start_section_names_a_subagent_tool(piece):
    # A PICK| line names where a model runs; the runtime's own rules pick the tool that starts it (#144).
    _, ops = aos_protocol.sections(RUNTIME / piece)
    hits = []
    for op in ("start-seat", "start-read"):
        for line in ops.get(op, "").splitlines():
            if "PICK|" in line and SUBAGENT_TOOLS.search(line):
                hits.append(f"{op}: {line.strip()}")
    assert not hits, "\n".join(hits)


def test_the_start_sections_map_no_pick_kind_to_a_tool():
    # The old text mapped PICK|t3 to delegate_task and its fields, and named the Agent tool's subagent types (#144).
    for piece in sorted(RUNTIME.glob("*.md")):
        _, ops = aos_protocol.sections(piece)
        for op in ("start-seat", "start-read"):
            text = ops.get(op, "")
            for gone in ("delegate_task", "providerInstanceId", "subagent_type", "task_status", "t3_thread_send",
                         "`Agent` tool", "`Task` tool", "run_in_background"):
                assert gone not in text, (piece.name, op, gone)


def test_the_tool_guard_is_not_blind():
    assert SUBAGENT_TOOLS.search("`PICK|t3`: `delegate_task` with the brief")
    assert SUBAGENT_TOOLS.search("`PICK|harness`: the `Agent` tool with `model` = its `slug`")
    assert not SUBAGENT_TOOLS.search("`PICK|harness`: `model` = its `slug`, `effort` = its `effort`.")


def test_the_review_owner_has_no_sleep_loop():
    # #144: the runtime says whether reads answer in the turn or as a wake; the skill keeps no poll loop of its own.
    text = (SKILLS / "pr-owner" / "SKILL.md").read_text(encoding="utf-8")
    assert not re.search(r"\bsleep\b", text)
    assert not re.search(r"\buntil\b[^\n]*;\s*do\b", text)
    flat = " ".join(text.split())
    assert "Your reads answer in your turn, or as a wake: your harness says which" in flat
    assert "Watch it (`OP|watch-pr`)." in flat


def test_seatless_chat_and_explicit_single_item_routing():
    # #237: keep ambiguous status requests out of authority acquisition.
    assistant = own_text("pr-assistant")
    assert "aos_scheduler.py admit status" in assistant
    assert "aos-read-protocol.py" not in assistant and "--new" not in assistant
    assert "Never write fleet state" in assistant
    assert "explicit request" in own_text("pr-director").split("---", 2)[1]
    item = own_text("pr-work-on-issue")
    assert item.index("aos_scheduler.py admit merge --pr N") < item.index("aos-read-protocol.py pr-work-on-issue")
    assert "standalone `merge`, finish there" in item
    assert "pr-coordinator" not in item
    assert "pr-assistant" not in aos_protocol.roles(PROTOCOL)


def test_per_pr_traffic_does_not_require_scheduler_or_reader_impersonation():
    owner = own_text("pr-owner")
    lane = own_text("pr-coordinator")
    assert "aos_scheduler.py next" in owner and "aos_seats.py bind-pr" in owner
    assert "aos_review.py plan" in owner and "aos_review.py verdict" in owner
    assert "aos_review.py attest" not in owner and "aos_review.py attest" in own_text("pr-reviewer")
    assert "board.py landing enqueue" in owner and "landing claim" not in owner
    assert "aos-claim-issue.py" not in lane and "board.py merge-turn" not in lane
    assert "A lane never launches or grants a merger" in lane
