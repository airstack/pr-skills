# ruff: noqa: F811 — the `env` fixture comes from test_aos_seats, and tests take it by name
"""#145 and the role entries (§6, §7 of the batch 1.1 spec): required reads from config.json, the route of an entry
with no `models`, compaction in the role entry, and `aos-read-protocol.py` paging, preview and registration."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from test_aos_seats import compact, env, hook, notice, record, set_compaction, turn, write_lines  # noqa: F401
from test_read_protocol import CMD, SCRIPTS, checkout, reads, run

sys.path.insert(0, str(SCRIPTS))
import aos_models as M  # noqa: E402

IMPL = ".agents/skills/pr-protocol/SKILL.md#Operations"


def config(state: Path, roles: dict, **top) -> Path:
    cfg = checkout(state) / ".aos-pr-skills" / "config" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    cfg.write_text(json.dumps({"schema": 1, "roles": roles, **top}))
    return cfg


def go(*args, state: Path, **kw):
    return run(*args, "--launched-by", "pr-coordinator", state=state, **kw)  # a config.json with no machine file


# --- §6: the role entry ---------------------------------------------------------------------------------------


def test_a_repo_with_no_roles_gives_the_built_in_routes():
    assert M.role_entry(None, "implementer") == M.BUILTIN_ENTRY
    assert M.role_entry({"roles": {}}, "council") == M.BUILTIN_ROLES["council"]


def test_an_entry_with_no_models_takes_its_route_from_the_next_one():
    star = {"models": ["m-a"], "effort": "high"}
    pol = {"roles": {"*": star, "ruler": {"compaction": {"compactAt": "120k"}},
                     "review-reader": {"models": ["m-r"], "differFrom": "implementer"},
                     "security-reader": {"requiredReads": ["@builtin"]}, "council": {"requiredReads": []}}}  # fmt: skip
    assert M.role_entry(pol, "ruler") == star
    assert M.role_entry(pol, "security-reader") == {"models": ["m-r"], "differFrom": "implementer"}
    assert M.role_entry(pol, "council") == star  # the repo's "*" comes before the built-in role


def test_the_role_hash_covers_the_route_only():
    base = {"roles": {"*": {"models": ["m-a"]}}}
    h = M.role_hash(base, "ruler")
    assert M.role_hash({"roles": {**base["roles"], "ruler": {"compaction": {"compactAt": "1k"}}}}, "ruler") == h
    assert M.role_hash({"roles": {**base["roles"], "ruler": {"requiredReads": ["x.md"]}}}, "ruler") == h
    assert M.role_hash({"roles": {"*": {"models": ["m-b"]}}}, "ruler") != h  # a route change in "*"
    # An entry with only route keys hashes as before #145.
    old = json.dumps({"models": ["m-a"]}, sort_keys=True, separators=(",", ":"))
    import hashlib

    assert h == "sha256:" + hashlib.sha256(old.encode()).hexdigest()[:16]


def test_compaction_merges_from_the_top_level_and_the_role_entries():
    pol = {"compaction": {"*": {"compactAt": "100k"}, "implementer": {"compactMax": "300k"}},
           "roles": {"*": {"compaction": {"compactAt": "120k"}}, "implementer": {"compaction": {"autoCompact": True}}}}  # fmt: skip
    assert M.compaction(pol, "implementer") == {"compactAt": 120_000, "compactMax": 300_000, "autoCompact": True}
    pol["roles"]["implementer"]["compaction"]["compactMax"] = "200k"  # the role entry wins over the top level
    assert M.compaction(pol, "implementer")["compactMax"] == 200_000


def test_lint_takes_the_new_keys_and_notes_the_old_section():
    pol = {"roles": {"ruler": {"compaction": {"compactAt": "120k"}}, "implementer": {"requiredReads": ["@runbook"]},
                     "merger": {"compaction": {"compactAt": "x"}}, "director": {"effort": "high"},
                     "coordinator": {"requiredReads": "SKILL.md"}}, "compaction": {"*": {"compactAt": "150k"}}}  # fmt: skip
    errs = M.lint_policy(pol)
    assert "merger: compactAt must be tokens: 150000, 150k or 1M" in errs
    assert "director: models must be a list of model ids" in errs  # a route key still needs models
    assert any(e.startswith("coordinator: requiredReads must be a list") for e in errs)
    assert not any(e.startswith(("ruler:", "implementer:")) for e in errs)
    assert any(n.startswith("compaction: the top-level section still works") for n in M.lint_notes(pol))


# --- §7: what the command prints ------------------------------------------------------------------------------


def test_a_repo_section_replaces_the_built_in_list(tmp_path):
    config(tmp_path, {"implementer": {"requiredReads": [IMPL, "docs/testing.md#Checks", "@runbook"]}})
    doc = checkout(tmp_path) / "docs" / "testing.md"
    doc.parent.mkdir()
    doc.write_text("# Testing\n\nintro\n\n## Checks\n\nrun the suite\n\n### Fast\n\nx\n\n## Other\n\ny\n")
    out = go("pr-implementer", state=tmp_path).stdout
    heads = [ln for ln in out.splitlines() if ln.startswith("==> ")]
    assert heads[1] == "==> docs/testing.md#Checks (lines 5-12 of 15)", heads
    assert "     7\trun the suite" in out and "    11\tx" in out and "    14\ty" not in out
    assert len(heads) == 3 and "#Signatures" not in out  # the built-in list is gone


def test_builtin_adds_the_roles_own_list(tmp_path):
    config(tmp_path, {"*": {"requiredReads": ["@builtin", "docs/fleet.md"]}})
    (checkout(tmp_path) / "docs").mkdir()
    (checkout(tmp_path) / "docs" / "fleet.md").write_text("fleet\n")
    for role, first in (("pr-implementer", "SKILL.md#Operations"), ("pr-director", "SKILL.md (")):
        heads = [ln for ln in go(role, state=tmp_path, t3="1").stdout.splitlines() if ln.startswith("==> ")]
        assert first in heads[0] and f"-{role}-" in heads[-2] and heads[-1] == "==> docs/fleet.md (1 lines)", heads
    config(tmp_path, {"*": {"requiredReads": ["docs/fleet.md"]}})
    for role in ("pr-implementer", "pr-director"):
        heads = [ln for ln in go(role, state=tmp_path, t3="1").stdout.splitlines() if ln.startswith("==> ")]
        assert heads == ["==> docs/fleet.md (1 lines)"]


def test_list_names_each_entry_and_its_source(tmp_path):
    config(tmp_path, {"*": {"requiredReads": ["@builtin", "docs/fleet.md"]}})
    lines = go("pr-ruler", "--list", state=tmp_path).stdout.splitlines()
    assert "LIST|.agents/skills/pr-protocol/references/tags.md|built-in" in lines
    assert "LIST|docs/fleet.md|config.json *" in lines and not any(ln.startswith("==> ") for ln in lines)


def test_long_output_pages_and_only_page_one_registers(tmp_path):
    seats = tmp_path / "seats"
    first = run("pr-coordinator", state=tmp_path, one_page=False, t3="1", CLAUDE_CODE_SESSION_ID="p1", AOS_SEATS_DIR=str(seats))
    lines = first.stdout.splitlines()
    m = re.fullmatch(r"PAGE\|1/(\d+)\|next=(.+) --page 2", lines[-1])
    assert m and int(m.group(1)) >= 2 and m.group(2).endswith("aos-read-protocol.py pr-coordinator"), lines[-1]
    assert len(first.stdout) < 30_000 and "SEAT|registered|role=pr-coordinator|" in first.stdout
    (seats / "p1.json").unlink()
    second = run("pr-coordinator", "--page", "2", state=tmp_path, t3="1", CLAUDE_CODE_SESSION_ID="p1",
                 AOS_SEATS_DIR=str(seats))  # fmt: skip
    assert not any(ln.startswith(("SEAT|", "SETUP|", "MIGRATE|")) for ln in second.stdout.splitlines())
    assert not (seats / "p1.json").exists()


def test_preview_writes_nothing(tmp_path):
    seats, state = tmp_path / "seats", tmp_path / "state"
    out = run("pr-implementer", "--preview", state=state, t3="1", CLAUDE_CODE_SESSION_ID="p1", AOS_SEATS_DIR=str(seats))
    assert "SEAT|preview|role=pr-implementer|roleKey=implementer|compactAt=150k|compactMax=180k|autoCompact=false" in (
        out.stdout)
    assert not seats.exists() and not (state / "runtime").exists()
    assert reads(out)[-1].parent == state / "runtime"  # the header names where a real run writes it


def test_a_read_role_registers_nothing(tmp_path):
    seats = tmp_path / "seats"
    out = run("pr-reviewer", state=tmp_path, CLAUDE_CODE_SESSION_ID="r1", AOS_SEATS_DIR=str(seats))
    assert "SEAT|none|read role" in out.stdout.splitlines() and not (seats / "r1.json").exists()


def test_a_record_with_another_role_is_kept(tmp_path):
    seats = tmp_path / "seats"
    seats.mkdir()
    (seats / "k1.json").write_text(json.dumps({"session": "k1", "role": "pr-coordinator", "compactAt": 9}))
    out = run("pr-implementer", state=tmp_path, t3="1", CLAUDE_CODE_SESSION_ID="k1", AOS_SEATS_DIR=str(seats))
    assert "SEAT|kept|role=pr-coordinator" in out.stdout.splitlines()
    assert json.loads((seats / "k1.json").read_text())["compactAt"] == 9


def test_an_unknown_harness_is_a_usage_error(tmp_path):
    out = subprocess.run([sys.executable, str(CMD), "pr-merger", "--harness", "nonesuch"], capture_output=True,
                         text=True)  # fmt: skip
    assert out.returncode == 2 and "claude, codex, grok, antigravity" in out.stderr


def test_the_help_names_every_env_var_the_script_reads():
    text = CMD.read_text()
    code = text.split('"""', 2)[2]
    names = set(re.findall(r"environ(?:\.get)?\(?\[?\"(AOS_\w+|T3\w+|CLAUDE\w+)\"", code))
    names |= {"AOS_RUNTIME", "AOS_T3", "T3CODE_THREAD_ID", "CLAUDE_CODE_SESSION_ID"}  # aos_runtime reads these
    help_text = subprocess.run([sys.executable, str(CMD), "--help"], capture_output=True, text=True).stdout
    for n in names:
        assert n in help_text, n
    assert "--preview" in help_text and "Writes (not with --preview)" in help_text


# --- registration and the hook --------------------------------------------------------------------------------


def test_a_seat_that_only_ran_the_command_gets_its_notice(env, tmp_path):
    t = write_lines(env["projects"] / "c1.jsonl", [turn("a", 1200)])
    out = subprocess.run([sys.executable, str(CMD), "pr-coordinator", "--launched-by", "pr-director"],
                         capture_output=True, text=True, cwd=env["repo"],
                         env={**os.environ, "CLAUDE_CODE_SESSION_ID": "c1", "AOS_RUNTIME": "claude",
                              "AOS_DIR": str(tmp_path / "st")})  # fmt: skip
    assert "SEAT|registered|role=pr-coordinator|roleKey=coordinator|compactAt=1k|" in out.stdout, out.stdout
    assert record(env, "c1")["source"] == "read-protocol" and record(env, "c1")["thread"] == "kid"
    text = notice(hook("stop", {"session_id": "c1", "transcript_path": str(t), "cwd": str(env["repo"])}))
    assert "compact point for pr-coordinator" in text


def test_the_hook_registers_a_seat_from_its_identity_record(env,monkeypatch):
    from seat_fixture import claude
    t = write_lines(env["projects"] / "i1.jsonl", [turn("a", 1200)])
    claude(env["repo"],"kid","i1","pr-merger")
    monkeypatch.setenv("AOS_DIR",str(env["repo"]))
    text = notice(hook("stop", {"session_id": "i1", "transcript_path": str(t), "cwd": str(env["repo"])}))
    assert "compact point for pr-merger" in text and record(env, "i1")["role"] == "pr-merger"
    # Another session's identity record registers nothing.
    t2 = write_lines(env["projects"] / "i2.jsonl", [turn("a", 1200)])
    assert notice(hook("stop", {"session_id": "i2", "transcript_path": str(t2), "cwd": str(env["repo"])})) == ""


def test_setup_check_notes_a_cut_list_and_the_agent_file(tmp_path):
    root = checkout(tmp_path)
    pol = {"roles": {"designer": {"requiredReads": [IMPL, "AGENTS.md", "docs/gone.md", "@runbook"]}}}
    notes = M.reads_notes(pol, root)
    assert 'pr-designer cites "Compaction"; its requiredReads leave it out' in notes
    assert "pr-designer: AGENTS.md is loaded by the harness in every session; leave it out" in notes
    assert "pr-designer: docs/gone.md: no file" in notes
    assert M.reads_notes({"roles": {}}, root) == []


def test_registration_stamps_the_harness_process(tmp_path):
    # #159 review: a record the command writes carries pid and pidStart, as a hook write does. The command runs under
    # this test process (python, not a shell), so the walk stops at it.
    if not sys.platform.startswith("linux"):
        return
    import aos_seatrec

    seats = tmp_path / "seats"
    run("pr-merger", state=tmp_path, t3="1", CLAUDE_CODE_SESSION_ID="st1", AOS_SEATS_DIR=str(seats))
    rec = json.loads((seats / "st1.json").read_text())
    assert (rec["pid"], rec["pidStart"]) == (os.getpid(), aos_seatrec._proc_stat(os.getpid())[2])


def test_claude_code_with_no_t3_registers_nothing(tmp_path):
    # #160 review: with no T3, a seat may be a subagent that shares its parent's session id. It must not make the
    # parent's session a seat.
    seats = tmp_path / "seats"
    out = run("pr-merger", state=tmp_path, t3="0", CLAUDE_CODE_SESSION_ID="n1", AOS_SEATS_DIR=str(seats))
    assert "SEAT|none|no t3: a subagent shares its parent's session id" in out.stdout.splitlines()
    assert not (seats / "n1.json").exists()
    out = run("pr-merger", state=tmp_path, harness="codex", t3="0", AOS_SEATS_DIR=str(seats))
    assert "SEAT|none|no t3" not in out.stdout  # another harness: as before


def test_preview_shows_the_no_t3_line_a_real_run_prints(tmp_path):
    # #161 review: --preview shows what the agent would see, so it applies the same rule as a real run.
    real = run("pr-merger", state=tmp_path, t3="0", CLAUDE_CODE_SESSION_ID="v1", AOS_SEATS_DIR=str(tmp_path / "s"))
    preview = run("pr-merger", "--preview", state=tmp_path, t3="0", CLAUDE_CODE_SESSION_ID="v1")
    line = "SEAT|none|no t3: a subagent shares its parent's session id"
    assert line in real.stdout.splitlines() and line in preview.stdout.splitlines()


def test_required_reads_follow_protocol_links_from_roles_and_references(tmp_path):
    import aos_protocol

    role = tmp_path / "pr-example"
    refs = role / "references"
    refs.mkdir(parents=True)
    (role / "SKILL.md").write_text('[Plan](../pr-protocol/SKILL.md#the-pr-plan)\npr-protocol SKILL.md, "Labels"\n')
    (refs / "resume.md").write_text(
        "[Recover](../../pr-protocol/SKILL.md#compaction) [Other](../../pr-other/SKILL.md#operations)\n"
    )
    assert aos_protocol.cited_sections(role) == {"The PR plan", "Compaction", "Labels"}
