"""aos_seats.py and aos-seat-hook.py: per-role compaction limits under T3."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
HOOK = SCRIPTS / "aos-seat-hook.py"
sys.path.insert(0, str(SCRIPTS))
import aos_models  # noqa: E402
import aos_seats as seats  # noqa: E402


def turn(mid: str, ctx: int, *, out: int = 10, w1: int = 0, w5: int = 0, sidechain: bool = False) -> dict:
    """One assistant line whose input + cache read + cache write add up to `ctx`."""
    write = w1 + w5
    return {
        "type": "assistant",
        "isSidechain": sidechain,
        "message": {
            "id": mid,
            "model": "claude-opus-5-5",
            "usage": {
                "input_tokens": 10,
                "cache_read_input_tokens": ctx - 10 - write,
                "cache_creation_input_tokens": write,
                "cache_creation": {"ephemeral_1h_input_tokens": w1, "ephemeral_5m_input_tokens": w5},
                "output_tokens": out,
            },
        },
    }


def compact(post: int) -> dict:
    return {"type": "system", "subtype": "compact_boundary", "compactMetadata": {"preTokens": 9, "postTokens": post}}


def write_lines(path: Path, entries: list[dict], *, mode: str = "w") -> Path:
    with path.open(mode) as f:
        for e in entries:
            f.write(json.dumps(e) + "\n")
    return path


# The fixture repo's `compaction` section (#115): small limits, so a test turn can pass them.
COMPACTION = {"*": {"compactAt": "1000", "compactMax": "1500"}, "review-owner": {"compactAt": "2k", "compactMax": "2.5k"}}


def set_compaction(env: dict, section: dict | None) -> None:
    cfg = env["repo"] / ".aos-pr-skills" / "config" / "config.json"
    cfg.parent.mkdir(parents=True, exist_ok=True)
    doc = {"schema": 1, "roles": {}}
    if section is not None:
        doc["compaction"] = section
    cfg.write_text(json.dumps(doc))


@pytest.fixture
def env(tmp_path: Path, monkeypatch):
    """Fixture skills, a fixture repo with a config.json, a seats dir, a projects dir, a stub `t3`, a fixture config,
    a T3 thread."""
    skills = tmp_path / "skills"
    for name in ("pr-coordinator", "pr-implementer", "pr-review-owner", "pr-review-subagent", "pr-protocol"):
        (skills / name).mkdir(parents=True)
        (skills / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: x\n---\n\n# {name}\n")
    (skills / "pr-protocol" / "SKILL.md").write_text(  # a Roles table: the read notice's source
        "---\nname: pr-protocol\n---\n\n## Roles\n\n| role | skill | also read |\n| :--- | :--- | :--- |\n"
        "| coordinator | `pr-coordinator` | `lifecycle.md`, `tags.md` |\n| implementer | `pr-implementer` | `tags.md` |\n"
        "\n## Repo docs\n")
    sends = tmp_path / "t3-sends.log"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    # A stub `t3`: logs each `t3 thread send <id> <message>`; T3_FAIL=1 makes it fail.
    (bin_dir / "t3").write_text(f'#!/bin/sh\n[ -n "$T3_FAIL" ] && exit 1\nprintf "%s|%s\\n" "$3" "$4" >> "{sends}"\n')
    (bin_dir / "t3").chmod(0o755)
    config = tmp_path / "aos-pr-skills.env"
    config.write_text('AOS_EXPECT_CACHE_TTL="main=1h sub=5m"\n')
    projects = tmp_path / "projects" / "-repo"
    projects.mkdir(parents=True)
    monkeypatch.setenv("AOS_SKILLS_DIR", str(skills))
    monkeypatch.setenv("AOS_SEATS_DIR", str(tmp_path / "seats"))
    monkeypatch.setenv("AOS_PR_SKILLS_ENV", str(config))
    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(tmp_path / "projects"))
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("T3CODE_THREAD_ID", "kid")
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)  # a fixture checkout: the scripts find its config.json with no git call
    e = {"tmp": tmp_path, "sends": sends, "config": config, "projects": projects, "seats": tmp_path / "seats", "repo": repo}
    set_compaction(e, COMPACTION)
    return e


def hook(event: str, payload: dict | str, **env_over: str | None) -> subprocess.CompletedProcess:
    data = payload if isinstance(payload, str) else json.dumps(payload)
    e = {**os.environ, **{k: v for k, v in env_over.items() if v is not None}}
    for k in [k for k, v in env_over.items() if v is None]:
        e.pop(k, None)
    return subprocess.run([sys.executable, str(HOOK), event], input=data, capture_output=True, text=True, timeout=30, env=e)


def sent(env: dict) -> list[str]:
    return env["sends"].read_text().splitlines() if env["sends"].exists() else []


def seat(env: dict, ctx: int, role: str = "pr-coordinator") -> dict:
    """A session s1 at `ctx` that loaded `role` through the Skill tool; returns the hook input base."""
    t = write_lines(env["projects"] / "s1.jsonl", [turn("a", ctx)])
    base = {"session_id": "s1", "transcript_path": str(t), "cwd": str(env["repo"])}
    assert hook("skill", {**base, "tool_input": {"skill": role}}).returncode == 0
    return base


def notice(out: subprocess.CompletedProcess) -> str:
    return json.loads(out.stdout)["hookSpecificOutput"]["additionalContext"] if out.stdout else ""


def record(env: dict, session: str = "s1") -> dict:
    return json.loads((env["seats"] / f"{session}.json").read_text())


# --- the bar lives in config.json (#115) ----------------------------------

SKILLS_DIR = SCRIPTS.parents[1]


def test_a_role_skills_compact_point_comes_from_the_compaction_section(env):
    repo = env["repo"]
    assert seats.compact_points("pr-coordinator", repo) == (1000, 1500)
    assert seats.compact_points("pr-review-owner", repo) == (2000, 2500)
    assert seats.compact_points("/pr-coordinator", repo) == (1000, 1500)
    assert seats.compact_points("plugin:pr-coordinator", repo) == (1000, 1500)


def test_the_compaction_section_merges_key_by_key(env):
    # Built-in "*", built-in role, the repo's "*", the repo's role.
    set_compaction(env, {"*": {"compactAt": "120k"}, "implementer": {"autoCompact": True},
                         "review-owner": {"compactMax": "400k"}})  # fmt: skip
    c = lambda skill: seats.compaction_for(skill, env["repo"])  # noqa: E731
    assert c("pr-coordinator") == {"roleKey": "coordinator", "compactAt": 120_000, "compactMax": 144_000,
                                   "autoCompact": False}  # fmt: skip
    assert c("pr-implementer")["autoCompact"] is True and c("pr-implementer")["compactAt"] == 120_000
    # The repo's "*" compactAt overrides the built-in review-owner one: the repo layers come after the built-ins.
    assert (c("pr-review-owner")["compactAt"], c("pr-review-owner")["compactMax"]) == (120_000, 400_000)


def test_the_built_in_compaction_defaults(env):
    set_compaction(env, None)  # a config.json with no compaction section
    c = lambda skill: seats.compaction_for(skill, env["repo"])  # noqa: E731
    for skill in ("pr-coordinator", "pr-implementer", "pr-director", "pr-designer", "pr-merger", "pr-work-on-issue",
                  "pr-security-review"):  # fmt: skip
        assert (c(skill)["compactAt"], c(skill)["compactMax"], c(skill)["autoCompact"]) == (150_000, 180_000, False)
    assert (c("pr-review-owner")["compactAt"], c("pr-review-owner")["compactMax"]) == (250_000, 300_000)
    assert c("pr-review-subagent")["compactAt"] == 150_000 and c("pr-review-subagent")["roleKey"] == "review-reader"
    assert (c("pr-ruler")["compactAt"], c("pr-ruler")["compactMax"]) == (150_000, 180_000)  # #119: the "*" point
    (env["repo"] / ".aos-pr-skills" / "config" / "config.json").unlink()  # no config.json at all: the same
    assert c("pr-coordinator")["compactAt"] == 150_000


def test_aos_auto_compact_is_the_star_default_for_one_release(env):
    set_compaction(env, {"coordinator": {"autoCompact": False}})
    env["config"].write_text('AOS_AUTO_COMPACT="on"\n')
    assert seats.compaction_for("pr-implementer", env["repo"])["autoCompact"] is True
    assert seats.compaction_for("pr-coordinator", env["repo"])["autoCompact"] is False  # the repo's role wins
    set_compaction(env, {"*": {"autoCompact": False}})
    assert seats.compaction_for("pr-implementer", env["repo"])["autoCompact"] is False  # and the repo's "*"


def test_a_compact_point_reads_tokens_with_a_unit():
    assert [seats.tokens(v) for v in ("200000", "200k", "200K", "1M", "1.5M", " 250k ")] == [
        200_000, 200_000, 200_000, 1_000_000, 1_500_000, 250_000]
    assert [seats.tokens(v) for v in ("", "k", "200 tokens", "-5", "0")] == [None] * 5
    assert seats.tokens(150_000) == 150_000 and seats.tokens(True) is None


def test_a_support_skill_or_a_skill_outside_roles_is_no_role(env):
    assert seats.compact_points("pr-protocol", env["repo"]) is None  # never a role
    assert seats.compact_points("pr-status", env["repo"]) is None
    assert seats.compact_points("pr-nonesuch", env["repo"]) is None
    assert seats.compact_points("../etc", env["repo"]) is None


def test_no_role_skill_carries_a_compact_point_in_its_frontmatter():
    # #115: the frontmatter keys are gone; every role skill in ROLES exists in the bundle.
    for path in SKILLS_DIR.glob("pr-*/SKILL.md"):
        front = path.read_text(encoding="utf-8").split("---", 2)[1]
        assert "aos-compact" not in front, path
    for skill in aos_models.SKILL_ROLES:
        assert (SKILLS_DIR / skill / "SKILL.md").is_file(), skill


def test_a_max_at_or_under_the_compact_point_is_ignored(env):
    for mx in ("200k", "150k"):
        set_compaction(env, {"*": {"compactAt": "200k", "compactMax": mx}})
        assert seats.compact_points("pr-coordinator", env["repo"]) == (200_000, 240_000)


# --- reading the transcript -----------------------------------------------


def test_the_context_size_is_the_last_main_thread_turn(tmp_path):
    t = write_lines(tmp_path / "t.jsonl", [turn("a", 500), turn("b", 900), turn("c", 99, sidechain=True)])
    assert seats.context_size(t) == 900


def test_a_compaction_after_the_last_turn_resets_the_size(tmp_path):
    t = write_lines(tmp_path / "t.jsonl", [turn("a", 900_000), compact(14_000)])
    assert seats.context_size(t) == 14_000


def test_the_size_reads_only_the_tail_and_skips_the_cut_line(tmp_path):
    t = write_lines(tmp_path / "t.jsonl", [turn("a", 111)] + [{"type": "user", "pad": "x" * 500}] * 20 + [turn("b", 222)])
    assert seats.context_size(t, tail=2000) == 222
    assert seats.context_size(tmp_path / "missing.jsonl") is None


def test_a_synthetic_or_empty_turn_is_not_a_size(tmp_path):
    synthetic = {"type": "assistant", "message": {"id": "z", "model": "<synthetic>", "usage": {"input_tokens": 0}}}
    empty = {"type": "assistant", "message": {"id": "y", "model": "claude-opus-5-5", "usage": {}}}
    t = write_lines(tmp_path / "t.jsonl", [turn("a", 700), synthetic, empty])
    assert seats.context_size(t) == 700


def test_auto_compact_is_unset_unless_the_config_names_it():
    assert seats.auto_compact({}) is None
    assert seats.auto_compact({"AOS_AUTO_COMPACT": "off"}) is False
    assert seats.auto_compact({"AOS_AUTO_COMPACT": "on"}) is True


# --- the notice -----------------------------------------------------------


def test_the_notice_comes_once_then_after_growth_and_at_every_stop_past_the_max():
    rec = {"compactAt": 200_000, "maxAt": 300_000}
    assert seats.nudge_level(rec, 150_000) is None
    assert seats.nudge_level(rec, 210_000) == "compact"
    assert seats.nudge_level(rec, 230_000) is None
    assert seats.nudge_level(rec, 260_000) == "compact"  # 50k more
    assert seats.nudge_level(rec, 300_000) == "max"
    assert seats.nudge_level(rec, 301_000) == "max"  # the max repeats
    assert seats.nudge_level(rec, 40_000) is None and "nudged" not in rec  # compacted: cleared


def test_the_notice_carries_the_whole_method_every_time():
    rec = {"compactAt": 200_000, "maxAt": 300_000, "role": "pr-coordinator", "thread": "t-1"}
    seats.nudge_level(rec, 238_114)
    text = seats.nudge_text(rec, 238_114, "compact")
    assert "your context is 238k" in text and "compact point for pr-coordinator (200k)" in text
    assert '`t3_thread_send` with `threadId: "t-1"`, `message: "/compact"`, `mode: "queue"`' in text
    assert "`t3 thread send t-1 /compact`" in text and "handoff" in text and "repeat" not in text
    seats.nudge_level(rec, 310_000)
    text = seats.nudge_text(rec, 310_000, "max")
    assert "max for pr-coordinator (300k)" in text and "repeat notice" in text and '`threadId: "t-1"`' in text


# --- the hook -------------------------------------------------------------


def test_a_role_skill_sets_the_role_and_the_stop_hook_gives_the_notice(env):
    base = seat(env, 1200)
    rec = record(env)
    assert (rec["role"], rec["compactAt"], rec["maxAt"], rec["thread"]) == ("pr-coordinator", 1000, 1500, "kid")
    text = notice(hook("stop", base))
    assert "compact point for pr-coordinator (1k)" in text and '`threadId: "kid"`' in text
    assert hook("stop", base).stdout == ""  # once
    assert hook("stop", {**base, "stop_hook_active": True}).stdout == ""
    assert sent(env) == []  # off by default: the hook never sends


def test_a_typed_slash_command_sets_the_role_through_the_expansion_event(env):
    t = write_lines(env["projects"] / "s1.jsonl", [turn("a", 10)])
    base = {"session_id": "s1", "transcript_path": str(t), "cwd": str(env["repo"])}
    hook("expansion", {**base, "expansion_type": "slash_command", "command_name": "pr-review-owner", "prompt": "/pr-review-owner"})
    assert (record(env)["role"], record(env)["maxAt"]) == ("pr-review-owner", 2500)


def test_only_a_slash_command_expansion_sets_the_role(env):
    t = write_lines(env["projects"] / "s1.jsonl", [turn("a", 10)])
    base = {"session_id": "s1", "transcript_path": str(t), "cwd": str(env["repo"])}
    hook("expansion", {**base, "expansion_type": "other", "command_name": "pr-coordinator"})
    assert not (env["seats"] / "s1.json").exists()
    hook("expansion", {**base, "expansion_type": "slash_command", "command_name": "pr-coordinator"})
    assert record(env)["role"] == "pr-coordinator"


def test_a_support_skill_or_another_skill_does_not_replace_the_role(env):
    base = seat(env, 10, "pr-review-owner")
    for other in ("pr-protocol", "pr-nonesuch"):
        hook("skill", {**base, "tool_input": {"skill": other}})
    hook("expansion", {**base, "command_name": "pr-status"})
    assert record(env)["role"] == "pr-review-owner"
    hook("skill", {**base, "tool_input": {"skill": "pr-coordinator"}})  # a new role skill: the last one wins
    assert record(env)["role"] == "pr-coordinator"


@pytest.mark.parametrize("skill,key", [("pr-director", "director"), ("pr-work-on-issue", "work-on-issue"),
                                       ("pr-review-subagent", "review-reader"), ("pr-security-review", "security-lead"),
                                       ("pr-ruler", "ruler")])
def test_the_hook_finds_the_role_key_from_the_roles_table(env, skill, key):
    # #115: no frontmatter. The director and work-on-issue are role keys now; a threaded review read that loads
    # pr-review-subagent gets the review-reader values.
    set_compaction(env, {"*": {"compactAt": "1000"}, key: {"compactAt": "800", "autoCompact": True}})
    base = seat(env, 900, skill)
    assert (record(env)["role"], record(env)["roleKey"], record(env)["compactAt"]) == (skill, key, 800)
    assert record(env)["maxAt"] == 960 and record(env)["autoCompact"] is True  # 1.2 x
    assert "compact point for " + skill in notice(hook("stop", base))


def test_auto_compact_per_role_and_a_config_change_applies_at_the_next_stop(env):
    # Auto compaction on for coordinators, off for review owners: no AOS_AUTO_COMPACT at all.
    set_compaction(env, {"*": {"compactAt": "1000", "compactMax": "1500"}, "coordinator": {"autoCompact": True}})
    base = seat(env, 1600)
    assert "queued `/compact`" in notice(hook("stop", base)) and len(sent(env)) == 1
    t = write_lines(env["projects"] / "s2.jsonl", [turn("a", 9000)])
    owner = {"session_id": "s2", "transcript_path": str(t), "cwd": str(env["repo"])}
    # Its own thread: a second live session in the coordinator's thread gets no `/compact` (#140).
    hook("skill", {**owner, "tool_input": {"skill": "pr-review-owner"}}, T3CODE_THREAD_ID="kid2")
    assert "queued" not in notice(hook("stop", owner, T3CODE_THREAD_ID="kid2")) and len(sent(env)) == 1
    # The repo turns it on for review owners and lowers the max: the next stop uses it, with no skill load.
    set_compaction(env, {"*": {"compactAt": "1000"}, "review-owner": {"autoCompact": True}})
    assert "queued `/compact`" in notice(hook("stop", owner, T3CODE_THREAD_ID="kid2")) and len(sent(env)) == 2
    assert (record(env, "s2")["compactAt"], record(env, "s2")["maxAt"]) == (1000, 1200)


def test_without_t3_or_in_a_subagent_the_hook_does_nothing(env):
    t = write_lines(env["projects"] / "s1.jsonl", [turn("a", 1200)])
    base = {"session_id": "s1", "transcript_path": str(t), "cwd": str(env["repo"])}
    assert hook("skill", {**base, "tool_input": {"skill": "pr-coordinator"}}, T3CODE_THREAD_ID=None).stdout == ""
    # #89: aos_runtime.py decides; AOS_T3=0 is outside T3 even with a thread id set.
    assert hook("skill", {**base, "tool_input": {"skill": "pr-coordinator"}}, AOS_T3="0").stdout == ""
    assert not env["seats"].exists() or not list(env["seats"].glob("*.json"))
    hook("skill", {**base, "agent_id": "a1", "tool_input": {"skill": "pr-coordinator"}})
    assert not list(env["seats"].glob("*.json")) if env["seats"].exists() else True
    seat(env, 1200)
    assert hook("stop", base, T3CODE_THREAD_ID=None).stdout == ""
    assert hook("stop", {**base, "agent_id": "a1"}).stdout == ""


def test_the_hook_fails_open_and_accepts_retired_events(env):
    assert (hook("stop", "not json").returncode, hook("stop", "not json").stdout) == (0, "")
    for retired in ("prompt", "record", "subagent-stop"):
        assert hook(retired, {"session_id": "s1"}).returncode == 0
    assert hook("nonesuch", {}).returncode == 2


def test_past_the_max_with_auto_compact_on_the_hook_queues_compact_once(env):
    env["config"].write_text('AOS_AUTO_COMPACT="on"\n')
    base = seat(env, 1200)
    hook("stop", base)  # past the compact point: a notice, no send
    assert sent(env) == []
    write_lines(Path(base["transcript_path"]), [turn("b", 1600)], mode="a")
    text = notice(hook("stop", base))
    assert "queued `/compact`" in text and "Do not start new work" in text
    (line,) = sent(env)
    assert line.startswith("kid|/compact aos-seat-hook: context 2k passed pr-coordinator's max 2k.")
    assert record(env)["autoCompacts"] == 1
    write_lines(Path(base["transcript_path"]), [turn("c", 1700)], mode="a")
    # Once per crossing. While the hook's own `/compact` waits, the notice asks for no second one (#150).
    text = notice(hook("stop", base))
    assert "still queued" in text and "Do not send another" in text and "Compact now" not in text
    assert len(sent(env)) == 1
    write_lines(Path(base["transcript_path"]), [compact(300)], mode="a")
    hook("session-compact", base)
    write_lines(Path(base["transcript_path"]), [turn("d", 1600)], mode="a")
    hook("stop", base)  # the first stop after it records the size the summary left, and sends nothing
    assert len(sent(env)) == 1
    write_lines(Path(base["transcript_path"]), [turn("e", 2100)], mode="a")
    hook("stop", base)
    assert len(sent(env)) == 2 and record(env)["autoCompacts"] == 2  # a new crossing after real growth


def test_a_failed_send_falls_back_to_the_notice_and_tries_again(env):
    env["config"].write_text('AOS_AUTO_COMPACT="on"\n')
    base = seat(env, 1600)
    text = notice(hook("stop", base, T3_FAIL="1"))
    assert "queued" not in text and "max for pr-coordinator" in text
    assert "autoQueued" not in record(env) and "autoCompacts" not in record(env)
    hook("stop", base)
    assert len(sent(env)) == 1


def test_pre_compact_and_session_compact_speak_only_for_a_role(env):
    t = write_lines(env["projects"] / "s1.jsonl", [turn("a", 10)])
    base = {"session_id": "s1", "transcript_path": str(t), "cwd": str(env["repo"])}
    assert hook("pre-compact", base).stdout == "" and hook("session-compact", base).stdout == ""
    seat(env, 10)
    assert "your role (pr-coordinator)" in hook("pre-compact", base).stdout
    out = json.loads(hook("session-compact", base).stdout)
    assert out["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert record(env)["compactions"] == 1
    # a fleet role reads its protocol files again: the summary keeps no rule text (review of #75)
    assert "aos-read-protocol.py pr-coordinator`" in out["hookSpecificOutput"]["additionalContext"]


def test_session_compact_names_no_read_for_a_role_outside_the_table(env):
    base = seat(env, 10, "pr-review-owner")  # a role skill the fixture's Roles table lacks
    assert "aos-read-protocol" not in notice(hook("session-compact", base))


@pytest.mark.parametrize("role", ["pr-coordinator", "pr-review-owner"])
def test_session_compact_says_not_to_load_the_skill_again(env, role):
    # #81: every role, in the fixture's Roles table or not, keeps its skill text through a compaction.
    assert "Do not load your skill again" in notice(hook("session-compact", seat(env, 10, role)))


def test_after_a_compaction_no_notice_says_to_load_a_tool(env):
    # #103: tools stay loaded after a compaction. The first compact notice may name the tool load; the
    # compaction's own notice, and every compact notice after it, do not.
    base = seat(env, 1200)
    assert "ToolSearch" in notice(hook("stop", base))
    write_lines(Path(base["transcript_path"]), [compact(300)], mode="a")
    text = notice(hook("session-compact", base))
    assert "Tools stay loaded after a compaction: do not search for or load them again." in text
    write_lines(Path(base["transcript_path"]), [turn("b", 1200)], mode="a")
    text = notice(hook("stop", base))
    assert "compact point" in text and "ToolSearch" not in text and "t3_thread_send" in text


def test_after_a_compaction_the_notice_starts_over(env):
    base = seat(env, 1600)
    assert hook("stop", {**base, "stop_hook_active": True}).stdout == ""  # the loop guard: a max notice repeats
    assert "max for" in notice(hook("stop", base))
    write_lines(Path(base["transcript_path"]), [compact(300)], mode="a")
    hook("session-compact", base)
    assert hook("stop", base).stdout == ""  # 300 is under the compact point
    assert "nudged" not in record(env)


def test_an_old_record_without_a_max_still_gets_its_notice(env):
    base = seat(env, 1600)
    rec = record(env)
    rec.pop("maxAt")
    seats.save(env["seats"] / "s1.json", rec)
    assert "max for pr-coordinator (2k)" in notice(hook("stop", base))


def test_old_records_are_pruned_when_a_role_loads(env):
    env["seats"].mkdir(parents=True)
    old = env["seats"] / "old.json"
    old.write_text("{}")
    os.utime(old, (1, 1))
    seat(env, 10)
    assert not old.exists() and (env["seats"] / "s1.json").exists()


def test_the_stop_hook_waits_briefly_for_a_first_turn_to_be_written(env, monkeypatch):
    import aos_hook

    base = seat(env, 1200)
    reads = iter([None, None, 1200])  # the turn's line lands on the third read
    monkeypatch.setattr(aos_hook.rec_mod, "context_size", lambda _t: next(reads))
    monkeypatch.setattr(aos_hook.time, "sleep", lambda _s: None)  # no real wait in a test
    ev = aos_hook.Event("stop", "s1", Path(base["transcript_path"]), base["cwd"])
    res = aos_hook.on_stop(ev, env["seats"] / "s1.json", aos_hook.Ctx(SCRIPTS))
    assert "compact point for pr-coordinator" in res.text


def test_a_summary_past_the_max_does_not_start_a_loop_of_compactions(env, monkeypatch):
    env["config"].write_text('AOS_AUTO_COMPACT="on"\n')
    base = seat(env, 60_000)  # limits 1000 / 1500: far past the max
    hook("stop", base)
    assert len(sent(env)) == 1
    write_lines(Path(base["transcript_path"]), [compact(20_000)], mode="a")  # the summary is still past the max
    hook("session-compact", base)
    write_lines(Path(base["transcript_path"]), [turn("b", 20_200)], mode="a")
    assert "max for" in notice(hook("stop", base))  # a notice, and no second send
    assert len(sent(env)) == 1
    write_lines(Path(base["transcript_path"]), [turn("c", 20_700)], mode="a")  # growth of max - compact at (500)
    hook("stop", base)
    assert len(sent(env)) == 2


def test_the_first_stop_after_a_compaction_records_the_size_it_left(env):
    base = seat(env, 1600)
    hook("session-compact", base)  # the boundary line is not written yet: nothing to read
    assert record(env)["postCompact"] == "next-stop"
    write_lines(Path(base["transcript_path"]), [compact(300), turn("b", 400)], mode="a")
    hook("stop", base)
    assert (record(env)["context"], record(env)["postCompact"]) == (400, 400)


def test_no_auto_compact_for_an_implementer_that_handed_off(env):
    env["config"].write_text('AOS_AUTO_COMPACT="on"\n')
    base = seat(env, 1600, "pr-implementer")
    out = hook("stop", {**base, "last_assistant_message": "Ready for review. context=2k over-compact-at"})
    assert sent(env) == [] and "max for" in notice(out)  # the notice, no send
    hook("stop", {**base, "last_assistant_message": "Still building."})
    assert len(sent(env)) == 1


def test_no_auto_compact_for_an_implementer_that_compacted_itself(env):
    # #71: at ready the implementer queues its own `/compact`; the hook must not queue a second.
    env["config"].write_text('AOS_AUTO_COMPACT="on"\n')
    base = seat(env, 1600, "pr-implementer")
    hook("stop", {**base, "last_assistant_message": "Ready for review. context=2k compacted"})
    assert sent(env) == []
    hook("stop", {**base, "last_assistant_message": "I compacted the module."})  # the word alone is no mark
    assert len(sent(env)) == 1


def test_another_role_that_quotes_the_hand_off_line_still_gets_its_auto_compact(env):
    env["config"].write_text('AOS_AUTO_COMPACT="on"\n')
    base = seat(env, 1600, "pr-coordinator")
    hook("stop", {**base, "last_assistant_message": "The implementer stopped: context=210k over-compact-at"})
    assert len(sent(env)) == 1


def test_another_role_that_quotes_the_compacted_line_still_gets_its_auto_compact(env):
    env["config"].write_text('AOS_AUTO_COMPACT="on"\n')
    base = seat(env, 1600, "pr-coordinator")
    hook("stop", {**base, "last_assistant_message": "The implementer stopped: context=210k compacted"})
    assert len(sent(env)) == 1


# --- the protocol read notice (#75) ---------------------------------------


def test_a_fleet_role_gets_the_read_notice_once(env):
    t = write_lines(env["projects"] / "s1.jsonl", [turn("a", 100)])
    base = {"session_id": "s1", "transcript_path": str(t), "cwd": str(env["repo"])}
    text = notice(hook("skill", {**base, "tool_input": {"skill": "pr-implementer"}}))
    assert "aos-read-protocol.py pr-implementer`" in text
    assert "read its output: your required reads and your runbook" in text and "PAGE|" in text
    assert notice(hook("skill", {**base, "tool_input": {"skill": "pr-implementer"}})) == ""  # once per session
    assert notice(hook("skill", {**base, "tool_input": {"skill": "pr-coordinator"}})) == ""


def test_no_read_notice_outside_the_roles_table(env):
    t = write_lines(env["projects"] / "s1.jsonl", [turn("a", 100)])
    base = {"session_id": "s1", "transcript_path": str(t), "cwd": str(env["repo"])}
    out = hook("skill", {**base, "tool_input": {"skill": "pr-review-owner"}})  # a role skill, not in the fixture table
    assert out.returncode == 0 and out.stdout == ""
    assert record(env)["role"] == "pr-review-owner"


def test_a_typed_role_skill_leaves_the_notice_for_the_skill_tool(env):
    t = write_lines(env["projects"] / "s1.jsonl", [turn("a", 100)])
    base = {"session_id": "s1", "transcript_path": str(t), "cwd": str(env["repo"])}
    assert hook("expansion", {**base, "expansion_type": "slash_command", "command_name": "/pr-implementer"}).stdout == ""
    assert "aos-read-protocol.py" in notice(hook("skill", {**base, "tool_input": {"skill": "pr-implementer"}}))


def test_the_0003_migration_knows_each_role_skill_that_shipped_a_compact_point():
    # The migration is frozen and imports no aos_models: its role keys must match ROLES.
    import importlib.util

    spec = importlib.util.spec_from_file_location("m0003", SKILLS_DIR / "pr-protocol/migrations/0003-compaction-config.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert all(aos_models.SKILL_ROLES[skill] == role for skill, (role, _) in mod.SHIPPED.items())
