"""aos-models.py and aos-setup.py (#90): pick, explain, approve, avoid, mark-failed, lint, save-machine, check.

Each test drives the real script on a fixture checkout (`models_fixture.py`) with the runtime set by env.
"""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest

from models_fixture import LOADER, MODELS, POLICY, SETUP, aos_models, iso, machine, repo, run, setup_state, write, write_working

OPUS = "claude-opus-5-5"
OWN_OPUS = "x[pr-review-owner|claude-opus-5-5:high]@m"


@pytest.fixture
def fx(tmp_path):
    root, state = repo(tmp_path / "repo"), tmp_path / "state"
    write(root, "config.json", POLICY)
    write(root, "config.local.json", machine())
    return root, state


def pick(fx, *args, **kw) -> list[str]:
    root, state = fx
    out = run(MODELS, root, state, "pick", *args, **kw)
    assert out.returncode == 0, out.stdout + out.stderr
    return out.stdout.splitlines()


def set_policy(root: Path, change) -> dict:
    p = json.loads(json.dumps(POLICY))
    change(p)
    write(root, "config.json", p)
    return p


def set_machine(root: Path, change, policy: dict = POLICY) -> None:
    m = machine(policy)
    change(m)
    write(root, "config.local.json", m)


# --- pick: routes -------------------------------------------------------------------------------------------------


def test_a_seat_under_t3_gets_its_via_instance_first(fx):
    assert pick(fx, "implementer") == ["PICK|t3|kind=seat|instance=grok|model=claude-opus-5-5|opt.effort=medium"]


def test_a_seat_on_its_own_instance_and_model_still_gets_pick_t3(fx):
    # coordinator: no entry, so the built-in @top on the own instance (claudeAgent).
    lines = pick(fx, "coordinator", agent="x[pr-director|claude-opus-5-5:high]@m")
    assert lines == ["PICK|t3|kind=seat|instance=claudeAgent|model=claude-opus-5-5|opt.effort=medium"
                     "|opt.fastMode=false|opt.contextWindow=300k"]  # fmt: skip


def test_a_read_on_its_own_instance_and_model_gets_pick_harness(fx):
    lines = pick(fx, "security-slice", agent=OWN_OPUS)
    assert lines == [
        "PICK|harness|kind=read|model=claude-opus-5-5|effort=high|slug=claude-opus-5-5",
        "PICK|t3|kind=read|instance=grok|model=example-gemini|opt.reasoning_effort=high",
    ]


def test_a_read_on_another_model_gets_pick_t3_with_its_options(fx):
    assert pick(fx, "review-reader", agent=OWN_OPUS) == [
        "PICK|t3|kind=read|instance=grok|model=example-gemini|opt.reasoning_effort=high"]


def reader(models: list[str], **extra) -> callable:
    return lambda p: p["roles"].update({"review-reader": {"models": models, "need": "first", "effort": "high", **extra}})


def test_the_read_pick_matrix_under_t3(fx):
    # #144: a read on the caller's own instance gets PICK|harness for its own model, or for another model in
    # harnessModels for its harness whose T3 options hold only effort. The runtime picks the tool for either line.
    root, _ = fx
    set_policy(root, reader([OPUS]))
    assert pick(fx, "review-reader", agent=OWN_OPUS) == [f"PICK|harness|kind=read|model={OPUS}|effort=high|slug={OPUS}"]
    set_policy(root, reader(["claude-sonnet-5-5"]))
    assert pick(fx, "review-reader", agent=OWN_OPUS) == [
        "PICK|harness|kind=read|model=claude-sonnet-5-5|effort=high|slug=claude-sonnet-5-5"]
    # The same model with an option other than effort: the native tool cannot set it.
    set_machine(root, lambda m: m["options"].update({"claudeAgent/claude-sonnet-5-5": {"effort": "{effort}",
                                                                                        "fastMode": True}}))  # fmt: skip
    assert pick(fx, "review-reader", agent=OWN_OPUS) == [
        "PICK|t3|kind=read|instance=claudeAgent|model=claude-sonnet-5-5|opt.effort=high|opt.fastMode=true"]
    # The same model, not in harnessModels for the caller's harness.
    set_machine(root, lambda m: m["harnessModels"].update({"claude": [{"model": OPUS}]}))
    assert pick(fx, "review-reader", agent=OWN_OPUS) == [
        "PICK|t3|kind=read|instance=claudeAgent|model=claude-sonnet-5-5|opt.effort=high"]
    # Another instance.
    set_machine(root, lambda m: None)
    set_policy(root, reader([OPUS], via=["grok"]))
    assert pick(fx, "review-reader", agent=OWN_OPUS) == [f"PICK|t3|kind=read|instance=grok|model={OPUS}|opt.effort=high"]
    # Another provider.
    set_policy(root, reader(["example-gemini"]))
    assert pick(fx, "review-reader", agent=OWN_OPUS) == [
        "PICK|t3|kind=read|instance=grok|model=example-gemini|opt.reasoning_effort=high"]
    # A seat on the same instance and a harnessModels model still gets PICK|t3.
    set_policy(root, lambda p: p["roles"].update({"merger": {"models": ["claude-sonnet-5-5"], "need": "first",
                                                             "effort": "medium", "via": ["claude"]}}))  # fmt: skip
    assert pick(fx, "merger", agent=OWN_OPUS) == [
        "PICK|t3|kind=seat|instance=claudeAgent|model=claude-sonnet-5-5|opt.effort=medium"]


def test_a_security_read_has_its_own_role_key_and_effort(fx):
    # #113: a repo sets a higher effort for security reads than for normal review reads, in config.json alone.
    root, _ = fx
    set_policy(root, lambda p: p["roles"].update({
        "review-reader": {"models": ["example-gemini"], "need": "first", "effort": "medium"},
        "security-reader": {"models": ["example-gemini"], "need": "first", "effort": "high",
                            "differFrom": "implementer"}}))  # fmt: skip
    assert pick(fx, "review-reader", agent=OWN_OPUS) == [
        "PICK|t3|kind=read|instance=grok|model=example-gemini|opt.reasoning_effort=medium"]
    assert pick(fx, "security-reader", agent=OWN_OPUS) == [
        "PICK|t3|kind=read|instance=grok|model=example-gemini|opt.reasoning_effort=high"]
    # With no entry: review-reader's (its models and differFrom), not "*" (#113, decided on #122).
    set_policy(root, lambda p: None)
    assert pick(fx, "security-reader", agent=OWN_OPUS) == pick(fx, "review-reader", agent=OWN_OPUS)
    assert aos_models.role_entry(POLICY, "security-reader") == POLICY["roles"]["review-reader"]
    # No review-reader entry either: "*", then the built-in.
    star = {"models": ["claude-opus-5-5"], "need": "first", "effort": "low"}
    assert aos_models.role_entry({"roles": {"*": star}}, "security-reader") == star
    assert aos_models.role_entry(None, "security-reader") == aos_models.BUILTIN_ENTRY


def test_the_ruler_is_a_seat_role_key_with_its_own_entry(fx):
    # #119: its own models and effort in roles; lint takes both new keys.
    root, state = fx
    policy = set_policy(root, lambda p: p["roles"].update({"ruler": {"models": ["claude-sonnet-5-5"], "need": "first",
                                                                       "effort": "low"}}))  # fmt: skip
    (line,) = pick(fx, "ruler")
    assert line.startswith("PICK|t3|kind=seat|") and "model=claude-sonnet-5-5" in line and "effort=low" in line
    assert aos_models.ROLES["ruler"] == ("seat", "pr-ruler") and aos_models.ROLES["security-reader"][0] == "read"
    # #119: no built-in ruler point; the ruler takes the "*" one. A repo `ruler` entry still wins.
    assert aos_models.compaction(None, "ruler")["compactAt"] == aos_models.compaction(None, "*")["compactAt"] == 150_000
    own = {"compaction": {"ruler": {"compactAt": "100k"}}}
    assert aos_models.compaction(own, "ruler")["compactAt"] == 100_000
    policy["roles"]["security-reader"] = {"models": ["@top"], "effort": "high"}
    assert aos_models.lint_policy(policy) == []


def test_a_catalog_alias_names_the_own_model(fx):
    lines = pick(fx, "security-slice", agent="x[pr-review-owner|opus:high]@m")
    assert lines[0].startswith("PICK|harness|kind=read|model=claude-opus-5-5|")


@pytest.fixture
def no_policy(tmp_path):
    """No `config.json`: the built-in policy. The machine file holds the catalog layer for the example ids."""
    root, state = repo(tmp_path / "repo"), tmp_path / "state"
    m = machine(None)
    m["catalog"] = POLICY["catalog"]
    write(root, "config.local.json", m)
    return root, state


def test_the_built_in_council_reads_on_every_top_model_without_t3(no_policy):
    # Built-in council: @top, need all, effort medium (#91, #114). Grok Build's harness runs two top-tier models.
    # Its Opus offers low and high only: the nearest effort, a tie to the higher, with a note.
    assert pick(no_policy, "council", harness="grok", t3=False) == [
        "PICK|harness|kind=read|model=example-grok|effort=medium|slug=example-grok-medium",
        "PICK|harness|kind=read|model=claude-opus-5-5|effort=high|slug=opus-high",
        "NOTE|council: effort medium → high on claude-opus-5-5",
    ]


def test_the_built_in_council_reads_on_every_top_model_under_t3(no_policy):
    # @top under T3 is the own instance's top-tier models: here the Grok Build instance's three.
    lines = pick(no_policy, "council", harness="grok")
    picks = [ln for ln in lines if ln.startswith("PICK|")]
    assert [ln.split("|model=")[1].split("|")[0] for ln in picks] == ["example-grok", "claude-opus-5-5", "example-gemini"]
    # #144: the two in harnessModels for grok, with effort-only options, run natively; the third is a T3 child.
    assert [ln.split("|kind=")[0] for ln in picks] == ["PICK|harness", "PICK|harness", "PICK|t3"], picks
    assert picks[2].startswith("PICK|t3|kind=read|instance=grok|")
    assert "opt.reasoning_effort=medium" in picks[2] and not any(ln.startswith("GAP|") for ln in lines)


def test_the_built_in_security_slices_read_on_every_top_model(no_policy):
    # A security review is never one model by default (#91): security-slice is built in like the council.
    assert pick(no_policy, "security-slice", harness="grok", t3=False) == [
        "PICK|harness|kind=read|model=example-grok|effort=medium|slug=example-grok-medium",
        "PICK|harness|kind=read|model=claude-opus-5-5|effort=high|slug=opus-high",
        "NOTE|security-slice: effort medium → high on claude-opus-5-5",
    ]


def council_members(lines: list[str], gate: int) -> list[str]:
    """pr-director seats.md, "Designs" step 3: size = max(gate, PICK| lines); members cycle the lines in order."""
    picks = [ln for ln in lines if ln.startswith("PICK|")]
    return [picks[i % len(picks)] for i in range(max(gate, len(picks)))]


def test_no_config_and_a_security_gate_give_three_council_members(no_policy):
    # Claude Code under T3: @top on its own instance is one model, so the three members cycle that one line.
    lines = pick(no_policy, "council")
    members = council_members(lines, gate=3)
    assert len(members) == 3 and len(set(members)) == 1 and members[0].startswith("PICK|t3|kind=read|")
    # Grok Build under T3 offers three top models: three members, one per line.
    assert len(set(council_members(pick(no_policy, "council", harness="grok"), gate=3))) == 3


def test_a_star_entry_still_sets_the_council_and_other_roles_keep_first(fx):
    # No "*" in the fixture: the built-in council, two lines and the note for the Opus effort.
    assert len([ln for ln in pick(fx, "council", harness="grok", t3=False) if ln.startswith("PICK|")]) == 2
    root, _ = fx
    set_policy(root, lambda p: p["roles"].update({"*": {"models": ["claude-opus-5-5"], "need": "first",
                                                         "effort": "high"}}))  # fmt: skip
    assert pick(fx, "council", harness="grok", t3=False) == [
        "PICK|harness|kind=read|model=claude-opus-5-5|effort=high|slug=opus-high"]
    assert len([ln for ln in pick(fx, "reader", harness="grok", t3=False) if ln.startswith("PICK|")]) == 1


def test_need_all_on_a_seat_is_first_with_a_note(fx):
    root, _ = fx
    p = set_policy(root, lambda p: p["roles"]["merger"].update(models=["claude-sonnet-5-5", OPUS], need="all"))
    set_machine(root, lambda m: None, p)
    assert pick(fx, "merger") == ["PICK|t3|kind=seat|instance=claudeAgent|model=claude-sonnet-5-5|opt.effort=medium",
                                  "NOTE|merger: need all is for reads; used first"]  # fmt: skip


def test_a_proxy_route_is_dropped_unless_allowed(fx):
    root, _ = fx
    p = set_policy(root, lambda p: p["roles"].update(reader={"models": ["example-gpt"], "need": "first"}))
    set_machine(root, lambda m: None, p)
    assert pick(fx, "reader")[0].startswith("GAP|reader|wanted=example-gpt|")
    p = set_policy(root, lambda p: (p.update(allowProxy=True), p["roles"].update(
        reader={"models": ["example-gpt"], "need": "first"})))
    set_machine(root, lambda m: None, p)
    assert pick(fx, "reader") == ["PICK|t3|kind=read|instance=codex|model=example-gpt|opt.effort=medium"]


def test_an_unlisted_driver_serving_another_vendor_is_a_proxy(fx):
    root, _ = fx
    set_machine(root, lambda m: m["instances"].update(
        grok={"driver": "somedriver", "models": ["claude-opus-5-5"]}))
    # grok's route is a proxy now: implementer falls through to claudeAgent.
    assert pick(fx, "implementer")[0].startswith("PICK|t3|kind=seat|instance=claudeAgent|")


def test_without_t3_a_seat_gets_pick_harness_from_harness_models(fx):
    assert pick(fx, "merger", harness="claude", t3=False) == [
        "PICK|harness|kind=seat|model=claude-sonnet-5-5|effort=medium|slug=claude-sonnet-5-5"]


def test_the_slug_takes_the_nearest_accepted_effort_with_a_note(fx):
    assert pick(fx, "implementer", harness="grok", t3=False) == [
        "PICK|harness|kind=seat|model=claude-opus-5-5|effort=high|slug=opus-high",
        "NOTE|implementer: effort medium → high on claude-opus-5-5",
    ]


def test_a_slug_template_takes_the_effort(fx):
    root, _ = fx
    p = set_policy(root, lambda p: p["roles"].update(reader={"models": ["example-grok"], "effort": "low"}))
    set_machine(root, lambda m: None, p)
    assert pick(fx, "reader", harness="grok", t3=False) == [
        "PICK|harness|kind=read|model=example-grok|effort=low|slug=example-grok-low"]


def test_a_harness_with_no_harness_models_gets_pick_self(fx):
    lines = pick(fx, "implementer", harness="antigravity", t3=False)
    assert lines[0] == "PICK|self|kind=seat|effort=medium" and lines[1].startswith("NOTE|implementer:")


# --- pick: avoid, unusable, failed, approvals, differFrom ----------------------------------------------------------


def test_avoid_moves_a_model_to_its_other_route_and_expires(fx):
    root, state = fx
    out = run(MODELS, root, state, "avoid", "grok", "--until", "2h", "--quote", "grok is low until noon")
    assert out.returncode == 0 and out.stdout.startswith("AVOID|grok|until=")
    assert pick(fx, "implementer")[0].startswith("PICK|t3|kind=seat|instance=claudeAgent|")
    write_working(state, {"avoid": [{"harness": "grok", "until": iso(-timedelta(minutes=1)), "quote": "x"}]})
    assert pick(fx, "implementer")[0].startswith("PICK|t3|kind=seat|instance=grok|")


def test_avoid_matches_a_driver_alias(fx):
    root, state = fx
    run(MODELS, root, state, "avoid", "claude", "--until", "1h", "--quote", "claude quota is low")
    assert pick(fx, "merger")[0].startswith("GAP|merger|wanted=claude-sonnet-5-5|")


def test_avoid_and_approve_need_a_quote(fx):
    root, state = fx
    assert run(MODELS, root, state, "avoid", "grok", "--until", "1h", "--quote", " ").returncode == 1
    assert run(MODELS, root, state, "avoid", "grok", "--until", "1h").returncode == 2
    assert run(MODELS, root, state, "approve", "merger", OPUS, "--quote", "").returncode == 1


def test_an_unusable_route_is_skipped_until_its_until(fx):
    root, _ = fx
    set_machine(root, lambda m: m["instances"]["grok"].update(
        unusable={OPUS: {"class": "quota", "reason": "weekly usage", "until": iso(timedelta(hours=1))}}))
    assert pick(fx, "implementer")[0].startswith("PICK|t3|kind=seat|instance=claudeAgent|")
    set_machine(root, lambda m: m["instances"]["grok"].update(
        unusable={OPUS: {"class": "quota", "reason": "weekly usage", "until": iso(-timedelta(hours=1))}}))
    assert pick(fx, "implementer")[0].startswith("PICK|t3|kind=seat|instance=grok|")
    set_machine(root, lambda m: m["instances"]["grok"].update(unusable={OPUS: {"class": "not-in-plan"}}))
    assert pick(fx, "implementer")[0].startswith("PICK|t3|kind=seat|instance=claudeAgent|")


def test_an_unusable_harness_entry_is_skipped(fx):
    root, _ = fx
    set_machine(root, lambda m: m["harnessModels"]["claude"][1].update(unusable={"class": "bad-id"}))
    assert pick(fx, "merger", harness="claude", t3=False)[0].startswith("GAP|merger|wanted=claude-sonnet-5-5|")


def test_mark_failed_skips_the_route_until_the_quota_retry(fx):
    root, state = fx
    out = run(MODELS, root, state, "mark-failed", "grok", OPUS, "--class", "quota", "--reason", "not included",
              AOS_QUOTA_RETRY="2h")  # fmt: skip
    assert out.returncode == 0, out.stdout
    rec = json.loads((state / "models" / "working.json").read_text())["failed"][0]
    assert rec["class"] == "quota" and rec["until"] > iso(timedelta(minutes=110)) and rec["until"] < iso(timedelta(hours=3))
    assert pick(fx, "implementer")[0].startswith("PICK|t3|kind=seat|instance=claudeAgent|")
    assert run(MODELS, root, state, "mark-failed", "grok", OPUS, "--class", "weird", "--reason", "x").returncode == 2


def test_a_gap_then_an_approval_then_a_policy_change(fx):
    root, state = fx
    p = set_policy(root, lambda p: p["roles"].update(reader={"models": ["example-missing"], "need": "first"}))
    set_machine(root, lambda m: None, p)
    gap = pick(fx, "reader")
    assert gap == ["GAP|reader|wanted=example-missing|candidates=claude-opus-5-5,example-gemini,example-grok,"
                   "claude-sonnet-5-5|ask=owner"]  # fmt: skip
    out = run(MODELS, root, state, "approve", "reader", "example-grok", "--quote", "use grok for readers",
              AOS_APPROVAL_UNTIL="3h")  # fmt: skip
    assert out.returncode == 0 and "|until=" in out.stdout, out.stdout
    lines = pick(fx, "reader")
    assert lines[0] == "PICK|t3|kind=read|instance=grok|model=example-grok|opt.effort=medium"
    assert lines[1].startswith("NOTE|reader: example-missing → example-grok (approved ")
    # The role's entry changes: its approvals drop, and the gap is back.
    set_policy(root, lambda p: p["roles"].update(reader={"models": ["example-missing"], "need": "first",
                                                          "effort": "high"}))
    assert pick(fx, "reader")[0].startswith("GAP|reader|")


def test_an_approval_expires(fx):
    root, state = fx
    p = set_policy(root, lambda p: p["roles"].update(reader={"models": ["example-missing"]}))
    set_machine(root, lambda m: None, p)
    import aos_models

    write_working(state, {"approvals": [{"role": "reader", "wanted": "example-missing", "use": "example-grok",
                                         "roleHash": aos_models.role_hash(p, "reader"), "quote": "ok",
                                         "at": iso(), "until": iso(-timedelta(minutes=1))}]})  # fmt: skip
    assert pick(fx, "reader")[0].startswith("GAP|reader|")


def test_approve_machine_writes_the_machine_file(fx):
    root, state = fx
    p = set_policy(root, lambda p: p["roles"].update(reader={"models": ["example-missing"]}))
    set_machine(root, lambda m: None, p)
    out = run(MODELS, root, state, "approve", "reader", "example-grok", "--quote", "yes", "--machine")
    assert out.returncode == 0 and "|until=machine|" in out.stdout
    local = json.loads((root / ".aos-pr-skills/config/config.local.json").read_text())
    assert local["approvals"][0]["use"] == "example-grok" and "until" not in local["approvals"][0]
    assert not list((root / ".aos-pr-skills/config").glob("*.tmp")) and not list(state.glob("**/*.tmp"))
    assert pick(fx, "reader")[0].startswith("PICK|t3|kind=read|instance=grok|model=example-grok")


def test_approve_refuses_an_unreachable_model(fx):
    root, state = fx
    out = run(MODELS, root, state, "approve", "merger", "example-nowhere", "--quote", "use it")
    assert out.returncode == 1 and out.stdout.startswith("APPROVE|refused|example-nowhere is not reachable")
    # Reachable means found here by discovery, even with no catalog entry.
    p = set_policy(root, lambda p: p["roles"].update(reader={"models": ["example-missing"]}))
    set_machine(root, lambda m: m["instances"]["grok"]["models"].append("example-new"), p)
    assert run(MODELS, root, state, "approve", "reader", "example-new", "--quote", "use it").returncode == 0


def test_differ_from_prefers_another_vendor_on_the_same_pr(fx):
    root, state = fx
    p = set_policy(root, lambda p: p["roles"]["review-reader"].update(models=[OPUS, "example-gemini"]))
    set_machine(root, lambda m: None, p)
    assert pick(fx, "review-reader", "--pr", "5")[0].startswith("PICK|t3|kind=read|instance=claudeAgent|model=claude-opus")
    pick(fx, "implementer", "--pr", "5")
    filled = json.loads((state / "models" / "filled.json").read_text())
    assert filled["5/implementer"]["vendor"] == "anthropic"
    assert "model=example-gemini" in pick(fx, "review-reader", "--pr", "5")[0]
    assert "model=claude-opus-5-5" in pick(fx, "review-reader", "--pr", "6")[0]  # no record for that PR
    assert "model=claude-opus-5-5" in pick(fx, "review-reader")[0]  # no --pr: no preference


# --- pick: every config state exits 0 ------------------------------------------------------------------------------


def test_no_machine_file_gives_pick_self(fx):
    root, _ = fx
    (root / ".aos-pr-skills/config/config.local.json").unlink()
    lines = pick(fx, "implementer")
    assert lines[0] == "PICK|self|kind=seat|effort=medium" and "run /pr-setup-machine" in lines[1]


def test_no_config_at_all_on_an_unknown_harness_gives_pick_self_quietly(tmp_path):
    root = repo(tmp_path / "r")
    out = run(MODELS, root, tmp_path / "s", "pick", "review-reader", harness="unknown")
    assert (out.returncode, out.stdout) == (0, "PICK|self|kind=read|effort=medium\n")


# With no machine file, @top is the shipped catalog's top-tier models of the harness's home vendor (#91).


@pytest.mark.parametrize("t3", [True, False], ids=["t3", "no-t3"])
@pytest.mark.parametrize("role", ["security-slice", "council"])
def test_no_config_at_all_gives_a_need_all_read_every_home_top_model(tmp_path, role, t3):
    root = repo(tmp_path / "r")
    out = run(MODELS, root, tmp_path / "s", "pick", role, harness="claude", t3=t3)
    assert out.returncode == 0 and out.stdout.splitlines() == [
        "PICK|harness|kind=read|model=claude-fable-5-2|effort=medium|slug=claude-fable-5-2",
        "PICK|harness|kind=read|model=claude-opus-5-5|effort=medium|slug=claude-opus-5-5",
    ]
    # The own model, when the signature names it, is PICK|self; the others stay on the harness.
    out = run(MODELS, root, tmp_path / "s", "pick", role, harness="claude", t3=t3, agent=OWN_OPUS)
    assert out.stdout.splitlines() == ["PICK|self|kind=read|effort=medium",
                                       "PICK|harness|kind=read|model=claude-fable-5-2|effort=medium|slug=claude-fable-5-2"]


@pytest.mark.parametrize("t3", [True, False], ids=["t3", "no-t3"])
def test_no_config_at_all_keeps_a_need_first_read_on_the_own_model(tmp_path, t3):
    # Only need: all fans out over @top. A need-first read stays on the session's model, known or not (cost, cache).
    root = repo(tmp_path / "r")
    for agent in (OWN_OPUS, ""):
        out = run(MODELS, root, tmp_path / "s", "pick", "review-reader", t3=t3, agent=agent)
        assert out.stdout == "PICK|self|kind=read|effort=medium\n", agent


@pytest.mark.parametrize("t3", [True, False], ids=["t3", "no-t3"])
def test_no_machine_file_keeps_pick_self_for_a_seat_and_a_named_model(tmp_path, t3):
    root = repo(tmp_path / "r")
    out = run(MODELS, root, tmp_path / "s", "pick", "review-owner", harness="claude", t3=t3)
    assert out.stdout == "PICK|self|kind=seat|effort=medium\n"  # a seat never gets PICK|harness here
    write(root, "config.json", POLICY)  # security-slice names its models: rule 5, PICK|self with a note
    lines = run(MODELS, root, tmp_path / "s", "pick", "security-slice", harness="claude", t3=t3).stdout.splitlines()
    assert lines[0] == "PICK|self|kind=read|effort=high" and "run /pr-setup-machine" in lines[1]


@pytest.mark.parametrize("text", ["{not json", '{"schema": 9, "roles": {}}', '{"roles": {}}', "[]",
                                  '{"schema": 1, "roles": {"merger": {"models": "x"}}}'])  # fmt: skip
def test_a_broken_policy_uses_the_built_in_one_with_a_note(fx, text):
    root, _ = fx
    write(root, "config.json", text)
    lines = pick(fx, "merger", agent=OWN_OPUS)
    assert lines[0].startswith("PICK|t3|kind=seat|instance=claudeAgent|model=claude-opus-5-5")
    assert lines[1].startswith("NOTE|merger: ") and lines[1].endswith("; built-in policy")


def test_a_broken_machine_file_gives_pick_self_with_a_note(fx):
    root, _ = fx
    write(root, "config.local.json", '{"schema": 2}')
    lines = pick(fx, "merger")
    assert lines[0] == "PICK|self|kind=seat|effort=medium" and "newer than this tool" in lines[1]


@pytest.mark.parametrize("command", ["pick", "explain"])
@pytest.mark.parametrize("name, reason", [
    ("nonesuch", "unknown role key nonesuch"),
    ("pr-review-subagent", "ambiguous skill pr-review-subagent"),
    ("bad\nPICK|self", "unknown role key"),
])
def test_invalid_pick_role_refuses_without_a_route(fx, command, name, reason):
    root, state = fx
    out = run(MODELS, root, state, command, name, "--pr", "7")
    assert out.returncode == 1 and out.stdout.startswith("PICK|refused|" + reason)
    assert len(out.stdout.splitlines()) == 1
    if name == "pr-review-subagent":
        assert "review-reader" in out.stdout and "security-reader" in out.stdout
    assert not (state / "models" / "filled.json").exists()
    assert not (state / "models" / "picks.jsonl").exists()


@pytest.mark.parametrize("command", ["pick", "explain"])
def test_pick_accepts_unique_skill_as_policy_role(fx, command):
    root, state = fx
    expected = run(MODELS, root, state, command, "implementer")
    actual = run(MODELS, root, state, command, "pr-implementer")
    assert actual.returncode == expected.returncode == 0
    assert actual.stdout == expected.stdout and "instance=grok" in actual.stdout


def test_a_usage_error_exits_2(fx):
    root, state = fx
    assert run(MODELS, root, state, "pick").returncode == 2


def test_explain_shows_the_chain(fx):
    root, state = fx
    set_machine(root, lambda m: m["instances"]["grok"].update(unusable={OPUS: {"class": "bad-id"}}))
    out = run(MODELS, root, state, "explain", "implementer")
    lines = out.stdout.splitlines()
    assert out.returncode == 0
    assert lines[0].startswith("EXPLAIN|role=implementer|kind=seat|policy=config.json|models=claude-opus-5-5")
    assert "EXPLAIN|dropped|claude-opus-5-5|grok|unusable bad-id until never" in lines
    assert "EXPLAIN|route|claude-opus-5-5|t3:claudeAgent|tag=native" in lines
    assert lines[-1].startswith("PICK|t3|kind=seat|instance=claudeAgent|")
    assert not (state / "models" / "filled.json").exists()


def test_catalog_lists_every_layer(fx):
    root, state = fx
    set_machine(root, lambda m: m.update(catalog={"example-local": {"vendor": "x", "tier": "mid"}}))
    out = run(MODELS, root, state, "catalog").stdout
    assert "CATALOG|claude-opus-5-5|vendor=anthropic|tier=top|aliases=opus|layer=shipped|here=yes" in out
    assert "CATALOG|example-gemini|vendor=google|tier=top|aliases=-|layer=repo|here=yes" in out
    assert "CATALOG|example-local|vendor=x|tier=mid|aliases=-|layer=machine|here=no" in out


# --- lint and save-machine (the setup skills' writers) -------------------------------------------------------------


def test_lint_refuses_need_all_on_a_seat_and_names_unknown_models(fx, tmp_path):
    root, state = fx
    draft = json.loads(json.dumps(POLICY))
    draft["roles"]["merger"]["need"] = "all"
    draft["roles"]["reader"] = {"models": ["example-unknown"]}
    path = tmp_path / "draft.json"
    path.write_text(json.dumps(draft))
    out = run(MODELS, root, state, "lint", str(path))
    assert out.returncode == 1
    assert "LINT|error|merger|need all is for read roles only; this role is a seat" in out.stdout
    assert "LINT|unknown-model|reader|example-unknown: in no catalog and on no instance here" in out.stdout
    path.write_text(json.dumps(POLICY))
    out = run(MODELS, root, state, "lint", str(path))
    assert out.returncode == 0 and out.stdout.splitlines()[-1] == "LINT|ok"


def test_lint_checks_the_compaction_section_and_the_context_window(fx, tmp_path):
    # #115: its own top-level section, keyed by role key; a compact point under each role model's window.
    root, state = fx
    draft = json.loads(json.dumps(POLICY))
    draft["compaction"] = {"*": {"compactAt": "120k", "autoCompact": True}, "ruler-x": {"compactAt": "1k"},
                           "implementer": {"compactAt": "soon", "compactMax": "100k", "hold": 1},
                           "coordinator": {"autoCompact": "yes"}, "merger": {"compactAt": "90k"}}  # fmt: skip
    draft["catalog"]["claude-sonnet-5-5"] = {"contextWindow": "80k"}
    path = tmp_path / "draft.json"
    path.write_text(json.dumps(draft))
    out = run(MODELS, root, state, "lint", str(path))
    errs = [ln for ln in out.stdout.splitlines() if ln.startswith("LINT|error|")]
    assert out.returncode == 1 and errs == [
        "LINT|error|ruler-x|unknown role key in compaction (known: " + ", ".join(aos_models.ROLES) + ")",
        "LINT|error|implementer|compactAt must be tokens: 150000, 150k or 1M",
        "LINT|error|implementer|unknown compaction key hold (known: compactAt, compactMax, autoCompact)",
        "LINT|error|coordinator|autoCompact must be true or false",
        "LINT|error|merger|compactAt 90k is at or above the context window of claude-sonnet-5-5 (80k)",
    ]
    draft["compaction"] = {"*": {"compactAt": "120k", "compactMax": "100k"}}
    path.write_text(json.dumps(draft))
    out = run(MODELS, root, state, "lint", str(path))
    assert "LINT|error|*|compactMax must be above compactAt" in out.stdout
    draft["compaction"] = {"*": {"compactAt": "70k"}, "review-owner": {"compactAt": "70k"}}
    path.write_text(json.dumps(draft))
    assert run(MODELS, root, state, "lint", str(path)).stdout.splitlines()[-1] == "LINT|ok"


def test_lint_checks_the_tools_section(fx, tmp_path):
    # #117: a top-level key; a repo entry replaces a built-in one, null turns it off.
    root, state = fx
    draft = json.loads(json.dumps(POLICY))
    draft["tools"] = {"read-files": None, "Bad_Name": {"run": "x", "use": "y"}, "t2": {"run": "", "use": "a|b"},
                      "t3": {"run": "x", "use": "y", "env": 1}, "t4": "x"}  # fmt: skip
    path = tmp_path / "draft.json"
    path.write_text(json.dumps(draft))
    out = run(MODELS, root, state, "lint", str(path))
    assert out.returncode == 1 and [ln for ln in out.stdout.splitlines() if ln.startswith("LINT|error|")] == [
        "LINT|error|Bad_Name|a tool name is lower case letters, digits and dashes",
        "LINT|error|t2|run must be a command",
        "LINT|error|t2|use must be one line with no `|`",
        "LINT|error|t3|unknown tool key env (known: run, use)",
        "LINT|error|t4|a tool is an object, or null to turn a built-in one off",
    ]
    assert aos_models.tools(draft) == {"Bad_Name": {"run": "x", "use": "y"}, "t3": {"run": "x", "use": "y"}}
    assert set(aos_models.tools(None)) == {"read-files"}
    # tools is not in the role hash either.
    assert all(aos_models.role_hash(POLICY, r) == aos_models.role_hash(draft, r) for r in aos_models.ROLES)


def test_compaction_is_not_in_the_role_hash():
    # #115: a compaction change gives no SETUP|policy-changed.
    with_section = {**POLICY, "compaction": {"*": {"compactAt": "100k", "autoCompact": True}}}
    assert all(aos_models.role_hash(POLICY, r) == aos_models.role_hash(with_section, r) for r in aos_models.ROLES)


def test_lint_names_the_roles_this_machine_cannot_meet(fx, tmp_path):
    root, state = fx
    draft = json.loads(json.dumps(POLICY))
    draft["roles"]["reader"] = {"models": ["example-gemini"]}
    draft["roles"]["council"] = {"models": ["example-gpt"]}  # a proxy route only
    path = tmp_path / "draft.json"
    path.write_text(json.dumps(draft))
    out = run(MODELS, root, state, "lint", str(path))
    assert out.returncode == 0 and "LINT|unmet|council|GAP|council|wanted=example-gpt|" in out.stdout
    assert "LINT|unmet|reader" not in out.stdout


def test_save_machine_stamps_the_file(fx, tmp_path):
    root, state = fx
    (root / ".aos-pr-skills/config/pr-skills.lock").write_text("upstream x\ntag v0.2.0\ncommit abc\n")
    draft = machine()
    for k in ("roleHashes", "discoveredAt"):
        draft.pop(k)
    path = tmp_path / "draft.json"
    path.write_text(json.dumps(draft))
    out = run(MODELS, root, state, "save-machine", str(path), AOS_PR_SKILLS_ENV=str(tmp_path / "none.env"))
    assert out.returncode == 0, out.stdout
    local = json.loads((root / ".aos-pr-skills/config/config.local.json").read_text())
    assert local["schema"] == 1 and local["skills"] == "v0.2.0" and local["discoveredAt"] >= iso(-timedelta(minutes=1))
    assert local["roleHashes"] == machine()["roleHashes"]
    assert run(SETUP, root, state, "check").stdout == "SETUP|ok\n"
    draft["catalog"] = {"example-x": {"vendor": "v", "tier": "huge"}}
    path.write_text(json.dumps(draft))
    out = run(MODELS, root, state, "save-machine", str(path))
    assert out.returncode == 1 and out.stdout.startswith("SAVE|refused|catalog example-x")


# --- check ----------------------------------------------------------------------------------------------------------

EXPECT = {
    "ok": ["SETUP|ok"],
    "missing-machine": ["SETUP|missing-machine|stop|run /pr-setup-machine"],
    "broken": ["SETUP|broken|stop|config.local.json does not parse: JSONDecodeError"],
    "missing-policy": ["SETUP|missing-policy|note|run /pr-setup to set models for this repo"],
    "policy-changed": ["SETUP|policy-changed|note|roles=implementer: run /pr-setup-machine"],
    "stale": ["SETUP|stale|note|discovery older than 14 days: run /pr-setup-machine"],
    "degraded": [],
    "unknown-model": ["SETUP|unknown-model|note|nonesuch-model: add it to a catalog layer"],
    "tools": ["SETUP|tools|note|test-reds: no file scripts/nope.sh: fix config.json tools"],
    "compaction": ["SETUP|compaction|note|merger: compactAt 150k is at or above the context window of "
                   "claude-sonnet-5-5 (100k): fix config.json"],
}


@pytest.mark.parametrize("check", list(EXPECT))
def test_each_check_state(tmp_path, check):
    root, state = tmp_path / "repo", tmp_path / "state"
    setup_state(root, state, check)
    out = run(SETUP, root, state, "check")
    lines = out.stdout.splitlines()
    if check == "degraded":
        assert len(lines) == 1 and lines[0].startswith("SETUP|degraded|note|grok/example-gemini quota until ")
    else:
        assert lines == EXPECT[check]
    stop = check in ("missing-machine", "broken")
    assert out.returncode == (1 if stop else 0)
    launched = run(SETUP, root, state, "check", "--launched-by", "pr-coordinator")
    assert launched.returncode == 0
    if stop:
        assert launched.stdout == f"SETUP|{check}|go|launched by pr-coordinator\n"


def test_stop_states_come_first_and_each_true_state_prints(tmp_path):
    root, state = repo(tmp_path / "repo"), tmp_path / "state"
    write(root, "config.json", '{"schema": 7}')
    out = run(SETUP, root, state, "check").stdout.splitlines()
    assert out[0] == "SETUP|missing-machine|stop|run /pr-setup-machine"
    assert out[1].startswith("SETUP|broken|stop|config.json schema 7 is newer than this tool")
    m = machine()
    m["discoveredAt"] = iso(-timedelta(days=3))
    write(root, "config.local.json", m)
    write(root, "config.json", POLICY)
    write_working(state, {"failed": [{"instance": "grok", "model": OPUS, "class": "bad-id", "reason": "x",
                                      "until": iso(timedelta(hours=1))}]})  # fmt: skip
    out = run(SETUP, root, state, "check", AOS_MACHINE_STALE_DAYS="2").stdout.splitlines()
    assert [ln.split("|")[1] for ln in out] == ["stale", "degraded"]


def test_a_newer_pr_skills_makes_the_machine_file_stale(tmp_path):
    root, state = repo(tmp_path / "repo"), tmp_path / "state"
    write(root, "config.json", POLICY)
    m = machine()
    m["skills"] = "v0.2.0"
    write(root, "config.local.json", m)
    (root / ".aos-pr-skills/config/pr-skills.lock").write_text("upstream x\ntag v0.3.1\ncommit abc\n")
    out = run(SETUP, root, state, "check", AOS_PR_SKILLS_ENV=str(tmp_path / "none.env")).stdout
    assert out == "SETUP|stale|note|pr-skills v0.3.1 is newer than the file (v0.2.0): run /pr-setup-machine\n"


@pytest.mark.parametrize("role", ["pr-setup", "pr-setup-machine", "pr-review-subagent"])
def test_the_setup_skills_and_reads_never_stop(tmp_path, role):
    root, state = tmp_path / "repo", tmp_path / "state"
    setup_state(root, state, "missing-machine")
    out = run(SETUP, root, state, "check", "--role", role)
    assert (out.returncode, out.stdout) == (0, f"SETUP|missing-machine|go|{role} goes on\n")


def test_the_defaults_come_from_the_named_env_file(fx, tmp_path):
    root, state = fx
    named = tmp_path / "named.env"
    named.write_text('AOS_QUOTA_RETRY="3h"\nAOS_APPROVAL_UNTIL="5h"\n')
    run(MODELS, root, state, "mark-failed", "grok", OPUS, "--class", "quota", "--reason", "x",
        AOS_PR_SKILLS_ENV=str(named))  # fmt: skip
    rec = json.loads((state / "models" / "working.json").read_text())["failed"][0]
    assert iso(timedelta(minutes=170)) < rec["until"] < iso(timedelta(minutes=190))


# --- review fixes: bad files never crash, need, quota until, approve, degraded, stale --------------------------------

JUNK_WORKING = [{"failed": 5}, {"avoid": "x", "approvals": {"a": 1}}, [], "junk", 7,
                {"failed": [5, "x", {"until": "9999-12-31T23:59:59+99:00"}, {"until": "99999999999d"}]}]  # fmt: skip
JUNK_MACHINE = [{"schema": 1, "instances": {"grok": {"models": 5}}}, {"schema": 1, "instances": 5},
                {"schema": 1, "harnessModels": {"claude": [5]}}, {"schema": 1, "instances": {"grok": "x"}},
                {"schema": 1, "discoveredAt": "9999-12-31T23:59:59Z"}]  # fmt: skip


def _no_crash(root, state, **kw):
    for script, args in ((SETUP, ["check"]), (LOADER, ["pr-implementer"]), (MODELS, ["pick", "implementer"]),
                         (MODELS, ["pick", "review-reader"]), (MODELS, ["explain", "security-slice"])):  # fmt: skip
        out = run(script, root, state, *args, **kw)
        assert "Traceback" not in out.stderr, (script.name, out.stderr)
        assert out.returncode in ((0,) if script == MODELS else (0, 1)), (script.name, out.stdout, out.stderr)
        if script == MODELS and args[0] == "pick":
            assert any(ln.startswith(("PICK|", "GAP|")) for ln in out.stdout.splitlines()), out.stdout


@pytest.mark.parametrize("junk", JUNK_WORKING, ids=range(len(JUNK_WORKING)))
def test_a_bad_working_file_never_crashes(fx, junk):
    root, state = fx
    (state / "models").mkdir(parents=True, exist_ok=True)
    (state / "models" / "working.json").write_text(json.dumps(junk))
    (state / "models" / "filled.json").write_text(json.dumps(junk))
    _no_crash(root, state)
    _no_crash(root, state, t3=False)


@pytest.mark.parametrize("junk", JUNK_MACHINE, ids=range(len(JUNK_MACHINE)))
def test_a_bad_machine_file_never_crashes(fx, junk):
    root, state = fx
    write(root, "config.local.json", junk)
    _no_crash(root, state)


@pytest.mark.parametrize("days", ["1e12", "inf", "nan", "-5", "x"])
def test_a_bad_stale_days_never_crashes(fx, days):
    root, state = fx
    _no_crash(root, state, AOS_MACHINE_STALE_DAYS=days)


def test_a_shape_error_is_broken_in_check_and_self_in_pick(fx):
    root, state = fx
    set_machine(root, lambda m: m["instances"]["grok"].update(models=5))
    out = run(SETUP, root, state, "check")
    assert out.returncode == 1 and out.stdout == "SETUP|broken|stop|config.local.json: instances.grok.models: not a list of model ids\n"
    lines = pick(fx, "implementer")
    assert lines[0] == "PICK|self|kind=seat|effort=medium" and "instances.grok.models" in lines[1]


def test_an_unknown_need_is_first_with_a_note(fx):
    root, _ = fx
    p = set_policy(root, lambda p: p["roles"]["implementer"].update(models=[OPUS, "claude-sonnet-5-5"], need="both"))
    set_machine(root, lambda m: None, p)
    lines = pick(fx, "implementer")
    assert [ln for ln in lines if ln.startswith("PICK|")] == [
        "PICK|t3|kind=seat|instance=grok|model=claude-opus-5-5|opt.effort=medium"]
    assert "NOTE|implementer: unknown need 'both'; used first" in lines


def test_save_machine_stamps_a_quota_until_and_refuses_an_unknown_class(fx, tmp_path):
    root, state = fx
    draft = machine()
    draft["instances"]["grok"]["unusable"] = {OPUS: {"class": "quota", "reason": "weekly usage"}}
    draft["harnessModels"]["claude"][0]["unusable"] = {"class": "quota", "reason": "weekly usage"}
    path = tmp_path / "draft.json"
    path.write_text(json.dumps(draft))
    assert run(MODELS, root, state, "save-machine", str(path), AOS_QUOTA_RETRY="2h").returncode == 0
    local = json.loads((root / ".aos-pr-skills/config/config.local.json").read_text())
    for u in (local["instances"]["grok"]["unusable"][OPUS], local["harnessModels"]["claude"][0]["unusable"]):
        assert iso(timedelta(minutes=110)) < u["until"] < iso(timedelta(minutes=130)) and u["at"]
    draft["instances"]["grok"]["unusable"] = {OPUS: {"class": "tired"}}
    path.write_text(json.dumps(draft))
    out = run(MODELS, root, state, "save-machine", str(path))
    assert out.returncode == 1 and out.stdout.startswith("SAVE|refused|instances.grok.unusable.claude-opus-5-5: class")


def test_approve_refuses_a_listed_model_with_no_usable_route(fx):
    root, state = fx
    out = run(MODELS, root, state, "approve", "merger", "example-gpt", "--quote", "use gpt")
    assert out.returncode == 1
    assert out.stdout == "APPROVE|refused|example-gpt has no usable route here: codex: proxy route; allowProxy is false\n"


def test_degraded_sees_a_disabled_instance_behind_top_and_an_alias(tmp_path):
    root, state = repo(tmp_path / "repo"), tmp_path / "state"
    write(root, "config.json", {"schema": 1, "roles": {}})
    m = machine({"schema": 1, "roles": {}})
    m["instances"]["claudeAgent"].update(enabled=False, models=["opus"])
    write(root, "config.local.json", m)
    assert run(SETUP, root, state, "check").stdout == "SETUP|degraded|note|claudeAgent disabled\n"


def test_an_unknown_field_makes_the_machine_file_stale(fx):
    root, state = fx
    set_machine(root, lambda m: m.update(newThing={"x": 1}))
    out = run(SETUP, root, state, "check")
    assert out.stdout == "SETUP|stale|note|unknown field newThing: run /pr-setup-machine\n"


# --- merge review nits ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("cmd", [["avoid", "grok", "--quote", "low"],
                                 ["approve", "reader", "example-grok", "--quote", "yes"],
                                 ["mark-failed", "grok", OPUS, "--class", "quota", "--reason", "x"]])  # fmt: skip
def test_a_time_in_the_past_is_refused(fx, cmd):
    root, state = fx
    p = set_policy(root, lambda p: p["roles"].update(reader={"models": ["example-missing"]}))
    set_machine(root, lambda m: None, p)
    out = run(MODELS, root, state, *cmd, "--until", iso(-timedelta(minutes=5)))
    assert out.returncode == 1 and out.stdout.endswith("is in the past\n"), out.stdout
    assert not (state / "models" / "working.json").exists()
    assert run(MODELS, root, state, *cmd, "--until", "0m").returncode == 1


def test_approve_refuses_a_role_with_no_gap(fx):
    root, state = fx
    out = run(MODELS, root, state, "approve", "merger", OPUS, "--quote", "use opus")
    assert (out.returncode, out.stdout) == (1, "APPROVE|refused|no gap to approve: pick merger has a route here\n")
    p = set_policy(root, lambda p: p["roles"].update(reader={"models": ["example-missing"]}))
    set_machine(root, lambda m: None, p)
    out = run(MODELS, root, state, "approve", "reader", OPUS, "--wanted", "claude-sonnet-5-5", "--quote", "x")
    assert (out.returncode, out.stdout) == (1, "APPROVE|refused|no gap for claude-sonnet-5-5: the gaps are example-missing\n")
    assert not (state / "models" / "working.json").exists()


def test_a_wrong_value_type_gives_a_note_that_names_the_field(fx):
    root, _ = fx
    p = set_policy(root, lambda p: p["roles"]["implementer"].update(via="grok", effort=["x"], differFrom=5))
    set_machine(root, lambda m: None, p)
    lines = pick(fx, "implementer")
    assert lines[0] == "PICK|t3|kind=seat|instance=claudeAgent|model=claude-opus-5-5|opt.effort=medium|opt.fastMode=false|opt.contextWindow=300k"
    assert "NOTE|implementer: via is not a list of names; ignored" in lines
    assert "NOTE|implementer: effort ['x'] is not one of minimal, low, medium, high, xhigh, max; used medium" in lines
    assert "NOTE|implementer: differFrom 5 names no role key; ignored" in lines
    set_machine(root, lambda m: m["harnessModels"]["grok"][1].update(efforts="high", slug=7))
    lines = pick(fx, "implementer", harness="grok", t3=False)
    assert lines[0] == "PICK|harness|kind=seat|model=claude-opus-5-5|effort=medium|slug=claude-opus-5-5"
    assert "NOTE|implementer: harnessModels claude-opus-5-5 efforts is not a list of efforts; ignored" in lines
    assert "NOTE|implementer: harnessModels claude-opus-5-5 slug is not text; used the model id" in lines


def test_an_options_value_that_is_not_an_object_is_broken(fx):
    root, state = fx
    set_machine(root, lambda m: m["options"].update({"grok/example-gemini": "high"}))
    assert run(SETUP, root, state, "check").stdout.startswith("SETUP|broken|stop|config.local.json: options.")
    assert pick(fx, "implementer")[0] == "PICK|self|kind=seat|effort=medium"
