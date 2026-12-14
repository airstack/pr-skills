"""`pick --use` (#125): pick gives the default; a recorded deviation within the source's limits; the pick log."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from models_fixture import MODELS, POLICY, aos_models, iso, machine, repo, run, write, write_working

OPUS, SONNET, GEMINI = "claude-opus-5-5", "claude-sonnet-5-5", "example-gemini"
COORD = "c1[pr-coordinator|claude-opus-5-5:high]@m"
OWNER_WORDS = "owner: use sonnet for the implementers today"


@pytest.fixture
def fx(tmp_path):
    root, state = repo(tmp_path / "repo"), tmp_path / "state"
    write(root, "config.json", POLICY)
    write(root, "config.local.json", machine())
    return root, state


def use(fx, role: str, *args: str, agent: str = COORD, **kw):
    root, state = fx
    return run(MODELS, root, state, "pick", role, *args, agent=agent, **kw)


def lines(out) -> list[str]:
    return out.stdout.splitlines()


def log(fx) -> list[dict]:
    path = fx[1] / "models" / "picks.jsonl"
    return [json.loads(ln) for ln in path.read_text().splitlines()] if path.exists() else []


def test_without_use_pick_prints_the_default_and_logs_it_as_policy(fx):
    out = use(fx, "implementer")
    assert lines(out) == [f"PICK|t3|kind=seat|instance=grok|model={OPUS}|opt.effort=medium"]
    (rec,) = log(fx)
    assert (rec["role"], rec["kind"], rec["seat"], rec["lane"], rec["pr"]) == ("implementer", "policy", COORD, "-", "-")
    assert rec["lines"] == lines(out)


def test_skill_override_uses_one_role_for_history_and_later_picks(fx):
    args = ("--pr", "7", "--use", f"model={SONNET}", "--why", OWNER_WORDS,
            "--source", "owner", "--scope", "fleet", "--for", "sitting")
    refused = use(fx, "reviewer", *args)
    assert refused.returncode == 1 and refused.stdout.startswith("PICK|refused|unknown role key reviewer")
    assert not log(fx) and not (fx[1] / "models" / "working.json").exists()
    out = use(fx, "pr-implementer", *args)
    assert out.returncode == 0 and "role=implementer|" in out.stdout
    assert set(json.loads((fx[1] / "models" / "filled.json").read_text())) == {"7/implementer"}
    for name in ("implementer", "pr-implementer"):
        assert f"model={SONNET}" in use(fx, name).stdout
    assert [r["role"] for r in log(fx)] == ["implementer"] * 3


def test_an_owner_model_change_prints_the_override_and_the_deviation_note(fx):
    out = use(fx, "implementer", "--pr", "7", "--use", f"model={SONNET}", "--why", OWNER_WORDS, "--source", "owner")
    assert out.returncode == 0, out.stdout + out.stderr
    assert lines(out)[0].startswith(f"PICK|t3|kind=seat|instance=claudeAgent|model={SONNET}|")
    assert lines(out)[-1] == (f"NOTE|deviation|role=implementer|default={OPUS}:medium|used={SONNET}:medium"
                              "|source=owner")  # fmt: skip
    # filled.json records the used route, so a later differFrom compares with the model that ran.
    filled = json.loads((fx[1] / "models" / "filled.json").read_text())
    assert filled["7/implementer"]["model"] == SONNET
    rec = log(fx)[-1]
    assert (rec["kind"], rec["default"], rec["used"], rec["source"], rec["why"], rec["pr"]) == (
        "deviation", f"{OPUS}:medium", f"{SONNET}:medium", "owner", OWNER_WORDS, "7")


def test_an_effort_and_a_harness_override(fx):
    out = use(fx, "implementer", "--use", "effort=high", "--why", "owner: run it at high", "--source", "owner")
    assert lines(out)[0] == f"PICK|t3|kind=seat|instance=grok|model={OPUS}|opt.effort=high"
    out = use(fx, "implementer", "--use", "harness=claudeAgent", "--why", "owner: on Claude", "--source", "owner")
    assert lines(out)[0].startswith(f"PICK|t3|kind=seat|instance=claudeAgent|model={OPUS}|")
    # A harness with no route to the model: a GAP, as for any model this machine cannot run.
    out = use(fx, "implementer", "--use", "harness=codex", "--why", "owner: on codex", "--source", "owner")
    assert lines(out)[0] == f"GAP|implementer|wanted={OPUS}|candidates=none|ask=owner|harness=codex"


def test_a_model_this_machine_cannot_run_still_gives_a_gap(fx):
    out = use(fx, "implementer", "--use", "model=example-nowhere", "--why", "owner asked", "--source", "owner")
    assert out.returncode == 0 and lines(out)[0].startswith("GAP|implementer|wanted=example-nowhere|")
    assert lines(out)[-1].startswith("NOTE|deviation|role=implementer|")


def test_a_seats_own_reason_lowers_anything_or_raises_effort_one_step_for_one_dispatch(fx):
    why = ("--why", "a long design read")
    assert use(fx, "implementer", "--use", "effort=low", *why, "--source", "seat").returncode == 0
    assert use(fx, "implementer", "--use", "effort=high", *why, "--source", "seat").returncode == 0  # medium → high
    for args, want in (
        (("--use", "effort=xhigh"), "a seat may raise the effort one step (medium → high)"),
        (("--use", f"model={SONNET}"), "a model or harness change needs the owner"),
        (("--use", "harness=claudeAgent"), "a model or harness change needs the owner"),
        (("--use", "effort=low", "--for", "sitting"), "a seat's own reason covers one dispatch"),
        (("--use", "effort=low", "--scope", "fleet"), "a seat's own reason covers one dispatch"),
    ):
        out = use(fx, "implementer", *args, *why, "--source", "seat")
        assert out.returncode == 1 and lines(out)[0].startswith("PICK|refused|" + want), (args, out.stdout)
    # No signature: the log could not tie the raise to a seat.
    out = use(fx, "implementer", "--use", "effort=high", *why, "--source", "seat", agent="")
    assert out.returncode == 1 and "needs your signature" in out.stdout
    out = use(fx, "implementer", "--use", "effort=high", "--why", "owner said so", "--source", "owner", agent="")
    assert out.returncode == 0 and log(fx)[-1]["seat"] == "-"


def test_usage_errors_exit_2(fx):
    w = ("--why", "x", "--source", "owner")
    for args in (("--use", "model=a,colour=red", *w), ("--use", "speed=fast", *w), ("--use", "effort=huge", *w),
                 ("--use", "effort=high"), ("--use", "effort=high", "--why", "x"),
                 ("--use", "effort=high", "--why", "x", "--source", "owner-relayed"),
                 ("--use", "effort=high", *w, "--for", "forever"), ("--use", "effort=high", *w, "--scope", "moon"),
                 ("--why", "x"), ("--use", "replace=a", *w)):  # fmt: skip
        out = use(fx, "implementer", *args)
        assert out.returncode == 2 and out.stdout == "", args


def test_owner_relayed_names_the_relaying_seat(fx):
    out = use(fx, "implementer", "--use", "effort=high", "--why", "owner (via d1): high today",
              "--source", "owner-relayed", "--from", "d1[pr-director|opus:high]@m")  # fmt: skip
    assert lines(out)[-1].endswith("|source=owner-relayed|from=d1[pr-director|opus:high]@m")
    assert (log(fx)[-1]["source"], log(fx)[-1]["from"]) == ("owner-relayed", "d1[pr-director|opus:high]@m")


def test_a_kept_override_holds_for_later_picks_in_its_lane_until_it_expires(fx):
    sit = ("--use", f"model={SONNET}", "--why", OWNER_WORDS, "--source", "owner", "--for", "sitting")
    # No lane: a kept lane-scoped override is refused; one dispatch still works.
    out = use(fx, "implementer", *sit)
    assert out.returncode == 1 and "no lane for this seat" in out.stdout
    out = use(fx, "implementer", *sit, AOS_LANE="dev")
    assert out.returncode == 0 and lines(out)[-1].endswith("|source=owner|for=sitting|scope=lane")
    later = use(fx, "implementer", AOS_LANE="dev")
    assert f"model={SONNET}" in lines(later)[0] and lines(later)[-1].startswith("NOTE|deviation|role=implementer|")
    assert log(fx)[-1]["kind"] == "deviation"
    assert f"model={OPUS}" in use(fx, "implementer", AOS_LANE="ops").stdout  # another lane: the default
    assert f"model={OPUS}" in use(fx, "merger" if False else "implementer").stdout  # no lane: the default
    # The fleet scope covers every lane.
    use(fx, "review-owner", "--use", "effort=high", "--why", "owner: high", "--source", "owner", "--for", "until=2h",
        "--scope", "fleet")  # fmt: skip
    assert "opt.effort=high" in use(fx, "review-owner", AOS_LANE="ops").stdout
    # A policy change for the role ends it, as for an approval.
    root, _ = fx
    p = json.loads(json.dumps(POLICY))
    p["roles"]["implementer"]["effort"] = "low"
    write(root, "config.json", p)
    assert f"model={OPUS}" in use(fx, "implementer", AOS_LANE="dev").stdout
    # An expired one is gone.
    write(root, "config.json", POLICY)
    working = json.loads((fx[1] / "models" / "working.json").read_text())
    for o in working["overrides"]:
        o["until"] = iso(-timedelta(minutes=1))
    write_working(fx[1], working)
    assert f"model={OPUS}" in use(fx, "implementer", AOS_LANE="dev").stdout


def test_the_lane_comes_from_the_identity_record(fx, monkeypatch, tmp_path):
    import sys

    sys.path.insert(0, str(MODELS.parent))
    import aos_picks

    rec = {"agent": COORD, "skill": "pr-coordinator", "lane": "dev"}
    monkeypatch.setattr("aos_seats.identity", lambda env=None: rec)
    assert aos_picks.asker({}) == (COORD, "dev")
    assert aos_picks.asker({"AOS_AGENT": "x[pr-merger|m:low]@h", "AOS_LANE": "ops"}) == ("x[pr-merger|m:low]@h", "dev")
    monkeypatch.setattr("aos_seats.identity", lambda env=None: {})
    assert aos_picks.asker({"AOS_LANE": "ops"}) == ("", "ops")


def test_need_all_effort_applies_to_every_line_and_a_model_change_names_its_line(fx):
    base = ("--why", "owner: security at xhigh", "--source", "owner")
    out = use(fx, "security-slice", "--use", "effort=low", *base)
    picks = [ln for ln in lines(out) if ln.startswith("PICK|")]
    assert len(picks) == 2 and all("effort=low" in ln for ln in picks), picks
    assert use(fx, "security-slice", "--use", f"model={SONNET}", *base).returncode == 2  # which line?
    assert use(fx, "security-slice", "--use", f"model={SONNET},replace=example-nowhere", *base).returncode == 2
    out = use(fx, "security-slice", "--use", f"model={SONNET},replace={GEMINI}", *base)
    models = [ln.split("model=")[1].split("|")[0] for ln in lines(out) if ln.startswith("PICK|") and "model=" in ln]
    assert SONNET in models and GEMINI not in models
    # Fewer distinct models than the policy lines: a note for the owner (a seat cannot change a model at all).
    out = use(fx, "security-slice", "--use", f"model={OPUS},replace={GEMINI}", *base)
    assert "NOTE|security-slice: need: all now runs 1 distinct models, not 2 (#91)" in lines(out)


def test_breaking_differ_from_is_a_note_for_the_owner(fx):
    root, state = fx
    (state / "models").mkdir(parents=True, exist_ok=True)
    (state / "models" / "filled.json").write_text(json.dumps({"7/implementer": {
        "route": "t3:grok", "model": OPUS, "vendor": "anthropic", "at": iso()}}))  # fmt: skip
    default = use(fx, "review-reader", "--pr", "7")
    assert f"model={GEMINI}" in default.stdout
    out = use(fx, "review-reader", "--pr", "7", "--use", f"model={OPUS}", "--why", "owner: opus", "--source", "owner")
    assert "NOTE|differ-broken|role=review-reader|differFrom=implementer|pr=7|vendor=anthropic" in lines(out)
    assert f"model={OPUS}" in lines(out)[0]


def test_the_log_tells_a_fallback_and_an_approval_from_a_deviation(fx):
    root, state = fx
    write_working(state, {"failed": [{"instance": "grok", "model": GEMINI, "class": "quota", "reason": "x",
                                      "at": iso(), "until": iso(timedelta(hours=1))}]})  # fmt: skip
    out = use(fx, "review-reader")
    assert f"model={OPUS}" in out.stdout and log(fx)[-1]["kind"] == "fallback"


def test_no_skill_text_keeps_the_old_absolute_rule():
    # #125: one rule, in models.md; every other copy points to it. Found by grep, not by a list.
    import re
    from pathlib import Path

    skills = Path(__file__).resolve().parents[2]
    old = re.compile(r"(?i)exactly its fields|never choose a model|do not raise the effort")
    # Whole files, line breaks as spaces: a copy split across two lines still counts.
    hits = [str(p.relative_to(skills)) for p in skills.glob("pr-*/**/*.md")
            if old.search(" ".join(p.read_text(encoding="utf-8").split()))]  # fmt: skip
    assert hits == []
    rule = " ".join((skills / "pr-protocol/references/models.md").read_text(encoding="utf-8").split())
    assert "`pick` gives the default (#125)." in rule and "run `pick` again with `--use`" in rule


def test_kept_overrides_survive_the_prune_of_other_entries(fx):
    root, state = fx
    use(fx, "implementer", "--use", "effort=high", "--why", "owner", "--source", "owner", "--for", "until=1h",
        AOS_LANE="dev")  # fmt: skip
    run(MODELS, root, state, "avoid", "grok", "--until", "1h", "--quote", "grok is low")
    assert json.loads((state / "models" / "working.json").read_text())["overrides"]
    assert aos_models.ROLES  # the module loads beside the fixture


def test_a_fallback_pair_does_not_take_the_record(monkeypatch):
    # #143: a session that fits no record pairs with the newest one, but that record did not start it. A later session
    # that fits the record still takes it.
    import sys
    from datetime import datetime, timezone

    sys.path.insert(0, str(MODELS.parent))
    import aos_picks

    def rec(at: str) -> dict:
        return {"at": at, "role": "review-reader", "kind": "policy",
                "lines": ["PICK|t3|kind=read|instance=a|model=claude-opus-5-5|opt.effort=high"]}  # fmt: skip

    old, new = rec("2026-11-18T01:00:00Z"), rec("2026-11-18T01:00:05Z")
    t = datetime(2026, 11, 18, 1, 1, tzinfo=timezone.utc)
    pairs = aos_picks.match_picks([old, new], [("a", "pr-review-subagent", t, "claude-opus-5-5", "low"),
                                               ("b", "pr-review-subagent", t.replace(minute=2), "claude-opus-5-5",
                                                "high")])  # fmt: skip
    assert pairs["a"] is new and pairs["b"] is new
