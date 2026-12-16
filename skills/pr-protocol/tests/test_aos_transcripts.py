"""aos_transcripts.py: which project dirs are the repo's, what a session's role is, and what it read."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import aos_transcripts as tx  # noqa: E402


def _write(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")


def _turn(mid: str, ts: str, skill: str | None = None, tool: dict | None = None, **usage: int) -> dict:
    u = {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0} | usage
    e = {"type": "assistant", "timestamp": ts, "promptCacheRequested": "5m",
         "message": {"id": mid, "model": "claude-x", "usage": u, "content": [tool or {"type": "text", "text": "."}]}}
    if skill:
        e["attributionSkill"] = skill
    return e


def _skill(mid: str, ts: str, name: str, attribution: str | None = None) -> dict:
    return _turn(mid, ts, attribution, {"type": "tool_use", "id": f"t-{mid}", "name": "Skill", "input": {"skill": name}})


def test_a_director_that_runs_a_utility_skill_later_stays_director_in_any_window(tmp_path: Path):
    # #98: Claude Code tags the turns after a skill loads. A daily pr-session-report gave more tagged turns than
    # pr-director, so the old count made the director a pr-session-report session.
    f = tmp_path / "d.jsonl"
    turns = [_skill("a", "2026-11-18T01:00:00Z", "pr-director"), _turn("b", "2026-11-18T01:01:00Z", "pr-director")]
    turns += [_skill("c", "2026-11-19T01:00:00Z", "pr-session-report", "pr-session-report")]
    turns += [_turn(f"r{n}", f"2026-11-19T02:{n:02d}:00Z", "pr-session-report") for n in range(40)]
    _write(f, turns)
    assert tx.read_stats(f).role() == "pr-director"
    # A window after the director load: the role is pinned to the whole transcript.
    since = datetime(2026, 11, 19, tzinfo=timezone.utc)
    st = tx.read_stats(f, since=since)
    assert st.skills_loaded == ["pr-session-report"] and st.role() == "pr-director"


def test_a_launch_prompt_names_the_role_when_no_skill_loads(tmp_path: Path):
    # #98: a delegate_task seat gets its role in its launch prompt. No title rule matches `x7`.
    f = tmp_path / "m.jsonl"
    _write(f, [{"type": "custom-title", "customTitle": "x7"},
               {"type": "user", "isMeta": True, "message": {"content": "caveat"}},
               {"type": "user", "timestamp": "2026-11-18T01:00:00Z",
                "message": {"content": [{"type": "text", "text": "Run with AOS_SKILL=pr-merger set. Land PR 12."}]}},
               _turn("a", "2026-11-18T01:01:00Z")])  # fmt: skip
    assert tx.read_stats(f).role() == "pr-merger"
    for prompt, role in (("You are rev-12[pr-review-owner|opus].", "pr-review-owner"),
                         ("Act as the implementer (pr-implementer skill).", "pr-implementer"),
                         ("Read `/tmp/briefs/brief-pr-designer-40.md` and follow it.", "pr-designer"),
                         ("You are p1[probe|sonnet]: find why CI fails", tx.RESEARCH),
                         ("p1[probe|sonnet]: find why CI fails", tx.OTHER),  # not the seat's own (#121)
                         ("Run (pr-status skill), then report.", tx.OTHER),  # a utility skill sets no role
                         ("read brief-reprobe-fix.md and follow it", tx.OTHER)):  # fmt: skip
        assert tx.pick_role(prompt=prompt) == role, prompt
    # A seat brief opens with `Use the <role> skill.` (pr-protocol SKILL.md, "Seat briefs").
    brief = ("Use the pr-merger skill.\nYour first action: .agents/skills/pr-protocol/scripts/aos-read-protocol.py "
             "pr-merger --launched-by pr-director")  # fmt: skip
    assert tx.pick_role(prompt=brief, title="x7") == "pr-merger"
    assert tx.pick_role(prompt=".aos-pr-skills/aos protocol pr-owner --seat s-a") == "pr-owner"
    # A role named past the head of the prompt is someone else's: never a Director by a mention.
    later = "Land PR 12.\nCheck CI.\nReport back.\nYour director is d1[pr-director|opus:high]@m (pr-director skill)."
    assert tx.pick_role(prompt=later) == tx.OTHER
    assert tx.pick_role(prompt="Use the pr-implementer skill. Your director is d1[pr-director|opus].") == "pr-implementer"


PARENT = "c1[pr-coordinator|opus-5-5:high]@m"


def test_a_parents_signature_in_a_brief_never_gives_the_seat_the_parents_role():
    # #121: a brief names its parent's signature. Three implementer seats counted as coordinators.
    brief = f"A class seat for c1 ({PARENT}). Fix issue 12 in its worktree."
    assert tx.pick_role(prompt=brief) == tx.OTHER
    assert tx.pick_role(prompt=brief, title="i12") == "pr-implementer"
    # A fixed phrase ranks above any signature.
    assert tx.pick_role(prompt=f"Act as the implementation sub-agent for c1 ({PARENT}).") == "pr-implementer"
    assert tx.pick_role(prompt=f"Act as a review owner for {PARENT}.") == "pr-review-owner"
    assert tx.pick_role(prompt="You are pr-review-subagent. Read your skill first.") == "pr-review-subagent"
    # The seat's own signature: right after "You are", "I am" or "Sign as".
    for own in ("You are i4[pr-implementer|sonnet-5-5:medium]@m.", "Sign as `i4[pr-implementer|sonnet]@m`.",
                "I am i4[pr-implementer|sonnet]."):  # fmt: skip
        assert tx.pick_role(prompt=own) == "pr-implementer", own
    # Both: the seat's own wins, before or after the parent's, on the same line or not.
    assert tx.pick_role(prompt=f"Your coordinator is {PARENT}.\nSign as i4[pr-implementer|sonnet].") == "pr-implementer"
    assert tx.pick_role(prompt=f"You are i4[pr-implementer|sonnet], for {PARENT}.") == "pr-implementer"
    # "You are" must lead the signature: a "You are" line that names the parent is not the seat's own.
    assert tx.pick_role(prompt=f"You are a class seat for {PARENT}.") == tx.OTHER
    # The same name and role as the seat's first AOS_AGENT= counts; another seat's never does.
    assert tx.pick_role(prompt="Seat i4[pr-implementer|sonnet] for #12.", own_agent="i4[pr-implementer|") == (
        "pr-implementer")  # fmt: skip
    assert tx.pick_role(prompt=brief, own_agent="i4[pr-implementer|") == tx.OTHER


def test_the_seats_own_aos_agent_comes_from_its_first_shell_call(tmp_path: Path):
    f = tmp_path / "i.jsonl"
    bash = {"type": "tool_use", "id": "b1", "name": "Bash",
            "input": {"command": "AOS_AGENT='i4[pr-implementer|sonnet]@m' aos-tag.sh 12 status"}}  # fmt: skip
    later = {"type": "tool_use", "id": "b2", "name": "Bash", "input": {"command": f"AOS_AGENT='{PARENT}' true"}}
    _write(f, [{"type": "user", "timestamp": "2026-11-18T01:00:00Z",
                "message": {"content": "Seat i4[pr-implementer|sonnet], under c1[pr-coordinator|opus]. Fix #12."}},
               _turn("a", "2026-11-18T01:01:00Z", tool=bash), _turn("b", "2026-11-18T01:02:00Z", tool=later)])  # fmt: skip
    st = tx.read_stats(f, since=datetime(2026, 11, 19, tzinfo=timezone.utc))  # a window after the call: still pinned
    assert (st.own_agent, st.role()) == ("i4[pr-implementer|", "pr-implementer")


def test_titles_are_the_last_fallback_and_never_make_a_director():
    for title, role in (("des-auth", "pr-designer"), ("fix-flaky", "pr-implementer"), ("i336", "pr-implementer"),
                        ("merger-2", "pr-merger"), ("m343", "pr-merger"), ("ro12", "pr-review-owner"),
                        ("secrev 5", "pr-security-review"), ("PR 9 security round", "pr-security-review"),
                        ("probe ci", tx.RESEARCH), ("dbg-x", tx.RESEARCH), ("check-docs", tx.RESEARCH),
                        ("PR Coordinator: Lane: Dev", "pr-coordinator"), ("PR Director", tx.OTHER),
                        ("cG1 cause", tx.OTHER), ("diagram fixes", tx.OTHER), ("m1-mac setup", tx.OTHER),
                        ("i12-notes", tx.OTHER)):  # fmt: skip
        assert tx.pick_role(title=title) == role, title
    # A skill load or the prompt goes before the title.
    assert tx.pick_role(["pr-status", "pr-merger"], prompt="AOS_SKILL=pr-implementer", title="rev 1") == "pr-merger"
    assert tx.pick_role(prompt="AOS_SKILL=pr-implementer", title="rev 1") == "pr-implementer"


def test_a_subagent_takes_its_parents_role_unless_the_parent_does_fleet_work():
    # A review owner's subagent with no skill and a description no rule knows: Reviewer.
    assert tx.pick_role(agent_type="general-purpose", description="Map the call sites",
                        parent="pr-review-owner") == "pr-review-owner"  # fmt: skip
    # An implementer's "review round" helper is still implementer work.
    assert tx.pick_role(agent_type="general-purpose", description="review round 2",
                        parent="pr-implementer") == "pr-implementer"  # fmt: skip
    # A coordinator's subagents: the description, then the type, then the coordinator's own role.
    assert tx.pick_role(agent_type="Explore", description="Survey the lane", parent="pr-coordinator") == tx.RESEARCH
    assert tx.pick_role(agent_type="Plan", description="Plan it", parent="pr-director") == tx.PLAN
    assert tx.pick_role(agent_type="general-purpose", description="review round 1",
                        parent="pr-coordinator") == "pr-review-subagent"  # fmt: skip
    assert tx.pick_role(agent_type="general-purpose", description="tidy", parent="pr-coordinator") == "pr-coordinator"
    # A parent with no role, or none known.
    assert tx.pick_role(agent_type="Explore", parent=tx.OTHER) == tx.RESEARCH
    assert tx.pick_role(agent_type="general-purpose") == tx.OTHER
    # Its own role skill goes first; a utility skill never counts.
    assert tx.pick_role(["pr-protocol", "pr-security-review"], agent_type="general-purpose",
                        parent="pr-implementer") == "pr-security-review"  # fmt: skip
    # attributionSkill is the parent's skill: it never sets the role.
    sub = tx.Stats(agent_type="general-purpose", description="look around")
    sub.skill_usage["pr-coordinator"]["turns"] = 9
    assert sub.role("pr-merger") == "pr-merger"


def test_a_cache_write_after_a_gap_is_a_rebuild_only_past_the_ttl_it_asked_for(tmp_path: Path):
    for ttl, rebuilds in (("5m", 1), ("1h", 0)):
        f = tmp_path / f"{ttl}.jsonl"
        turns = [_turn("a", "2026-11-18T01:00:00Z"), _turn("b", "2026-11-18T01:30:00Z", cache_creation_input_tokens=40_000)]
        for e in turns:
            e["promptCacheRequested"] = ttl
        _write(f, turns)
        assert len(tx.read_stats(f).rebuilds) == rebuilds, ttl


def test_repo_rel_names_a_file_the_same_from_any_checkout(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AOS_T3", "1")
    monkeypatch.setenv("T3CODE_HOME", "/home/u/.t3")
    root = tmp_path / "myrepo"
    for read in (f"{root.resolve()}/docs/a.md", f"{root.resolve()}/.claude/worktrees/x/docs/a.md",
                 "/home/u/.t3/worktrees/myrepo/abc/docs/a.md"):  # fmt: skip
        assert tx.repo_rel(read, root) == "docs/a.md", read
    # A repo whose AOS_WORKTREE_ROOT is elsewhere.
    assert tx.repo_rel(f"{root.resolve()}/trees/x/docs/a.md", root, "trees") == "docs/a.md"


def test_repo_rel_anchors_the_worktree_root_at_the_checkout(tmp_path: Path):
    root = tmp_path / "myrepo"
    # `trees` is the worktree root; a `trees` directory inside the repo is an ordinary path.
    assert tx.repo_rel(f"{root.resolve()}/docs/trees/guide.md", root, "trees") == "docs/trees/guide.md"
    # And a tree of another checkout is no tree of this one.
    assert tx.repo_rel("/elsewhere/trees/x/docs/a.md", root, "trees") == "/elsewhere/trees/x/docs/a.md"


@pytest.mark.parametrize("t3", ["0", "1"])
def test_a_t3_tree_is_the_repos_in_or_out_of_t3(tmp_path: Path, monkeypatch, t3):
    # #89: the T3 worktree root comes from aos_runtime.py. Transcripts are history, so an analysis that runs outside
    # T3 still finds the sessions T3 ran.
    monkeypatch.setenv("AOS_T3", t3)
    monkeypatch.setenv("T3CODE_HOME", "/home/u/.t3")
    root = tmp_path / "myrepo"
    assert tx.repo_rel("/home/u/.t3/worktrees/myrepo/abc/docs/a.md", root) == "docs/a.md"
    assert tx.repo_rel("/elsewhere/.t3/worktrees/myrepo/abc/docs/a.md", root).startswith("/elsewhere/")
    projects = tmp_path / "p"
    (projects / "-home-u--t3-worktrees-myrepo-abc").mkdir(parents=True)
    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(projects))
    assert [d.name for d in tx.repo_project_dirs(root)] == ["-home-u--t3-worktrees-myrepo-abc"]


def test_repo_dirs_skip_a_sibling_and_bash_reads_skip_writes(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("AOS_T3", "1")
    monkeypatch.setenv("T3CODE_HOME", "/home/.t3")
    projects = tmp_path / "p"
    root = tmp_path / "w" / "repo"
    own = tx.slug(str(root.resolve()))
    for name in (own, own + "--claude-worktrees-x", own + "-old", own + "-docs", "-home--t3-worktrees-repo-t3-1"):
        (projects / name).mkdir(parents=True)
    # Same slug shape: the cwd each records tells a subdirectory from a sibling repo.
    _write(projects / (own + "-docs") / "a.jsonl", [{"type": "user", "cwd": f"{root.resolve()}/docs"}])
    _write(projects / (own + "-old") / "b.jsonl", [{"type": "user", "cwd": f"{root.resolve()}-old"}])
    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(projects))
    names = {d.name for d in tx.repo_project_dirs(root)}
    assert names == {own, own + "--claude-worktrees-x", own + "-docs", "-home--t3-worktrees-repo-t3-1"}, names
    assert tx.bash_reads("sed -i.bak 's/a/b/' docs/a.md; cat > docs/b.md; cat docs/c.md") == ["docs/c.md"]


def test_a_cache_write_with_no_ttl_breakdown_counts_as_5m(tmp_path):
    import json as _json
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import aos_transcripts as _tx
    path = tmp_path / "s.jsonl"
    path.write_text(_json.dumps({"type": "assistant", "timestamp": "2026-11-19T00:00:00Z", "message": {
        "id": "m1", "usage": {"input_tokens": 1, "cache_creation_input_tokens": 40, "output_tokens": 1}}}) + "\n")
    assert dict(_tx.read_stats(path).ttl) == {"5m": 1}
