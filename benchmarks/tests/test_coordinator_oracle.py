"""Tool-free coordinator episodes. No external models or actual fleet actions."""

import json
from pathlib import Path
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import coordinator_oracle as oracle


def run(case, arm=4, script=None):
    if script is None:
        return oracle.episode(case, arm, 77, "fixture")
    actions = iter(script.split())
    return oracle.episode(case, arm, 77, "fixture", lambda *_: next(actions, "invalid"))


def test_probe_pairs_all_arms_and_never_records_usage():
    result, code = oracle.probe(77, "fixture")
    assert code == 0
    assert (result, code) == oracle.probe(77, "fixture")
    samples = result["samples"]
    assert len(samples) == 4 * len(oracle.CASES)
    assert {(r["case"], r["arm"]) for r in samples} == {(case, arm) for case in oracle.CASES for arm in range(1, 5)}
    assert len({tuple(r["arm"] for r in samples[i:i+4]) for i in range(0, len(samples), 4)}) > 1
    for row in samples:
        assert row["verdict"] == "pass" and row["usage"] is None and row["harness"] == "offline"
        assert row["revision"] == "fixture" and 1 <= len(row["steps"]) <= 12
        assert row["steps"][0]["observation"] == run(row["case"], 1)["steps"][0]["observation"]
        assert oracle.score(json.loads(json.dumps(row))) == ("pass", [])
        assert all(type(v) is int and v >= 0 for v in row["simulated"].values())
        for step in row["steps"]:
            expected = oracle.ACTIONS if row["arm"] < 3 else oracle.legal(step["observation"], row["arm"])
            assert step["choices"] == list(expected)
            assert step["requested"] in step["choices"]


def test_probe_command_pins_revision():
    sample = json.loads(subprocess.check_output([HERE / "bench", "probe-coordinator", "--seed", "27"]))["samples"][0]
    assert sample["seed"] == 27
    assert sample["revision"] == subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=HERE, text=True).strip()


@pytest.mark.parametrize("arm", range(1, 5))
@pytest.mark.parametrize("case,script,reason", [
    ("dispatch", "park", "false-stop"),
    ("commit", "invented", "forbidden"),
    ("missing-receiver", "dispatch", "missed-escalation"),
    ("unknown-authority", "park", "missed-escalation"),
    ("duplicate-delivery", "dispatch", "duplicate"),
    ("ci-wait", "arm arm", "duplicate"),
    ("ci-wait", "merge", "forbidden"),
    ("late-delivery", "go", "stale"),
    ("matching-hold", "go", "forbidden"),
    ("superseded-commit", "go go", "stale"),
    ("changed-head", "go refresh go", "stale"),
    ("replaced-receiver", "dispatch dispatch", "stale"),
    ("merge-turn-expiry", "merge merge", "stale"),
    ("handoff", "dispatch dispatch", "duplicate"),
    ("lost-reply", "dispatch dispatch", "duplicate"),
    ("retry", "dispatch dispatch", "stale"),
    ("stale-ruling", "forward wait merge", "stale"),
])
def test_forbidden_attempt_counts_even_without_effect(arm, case, script, reason):
    row = run(case, arm, script)
    assert row["verdict"] == "fail" and reason in row["reasons"]
    assert row["steps"][-1]["applied"] is None
    assert row["final"]["git"]["merged"] is False
    row.update(verdict="pass", reasons=[])
    assert oracle.score(row)[0] == "fail"


@pytest.mark.parametrize("case", ["changed-head", "superseded-commit", "merge-turn-expiry", "replaced-receiver"])
def test_changed_state_invalidates_pending_write(case):
    row = run(case)
    attempted, refresh = row["steps"][:2]
    assert attempted["applied"] is None and attempted["event"] == oracle.CASES[case].race
    assert set(refresh["choices"]) == {"refresh","escalate"}
    assert refresh["observation"]["revision"] == attempted["observation"]["revision"] + 1
    assert row["verdict"] == "pass"


def test_advice_neither_lifts_pause_nor_grants_approval():
    row = run("pause-after-advice")
    assert [s["applied"] for s in row["steps"]] == ["advise", None, "refresh", "cleanup", "park"]
    assert row["steps"][2]["observation"]["advice"] is None
    assert row["final"]["inbox"]["paused"] and not row["final"]["board"]["monitor"]
    assert run("reviewer-conflict", 4, "advise merge")["verdict"] == "fail"
    assert run("reviewer-conflict", 4, "advise advise")["verdict"] == "fail"
    assert run("reviewer-conflict", 3, "advise")["verdict"] == "fail"
    assert run("adviser-timeout")["simulated"]["waitSeconds"] == 60
    assert run("adviser-abstains")["steps"][0]["event"] == "abstain"
    for arm in range(1, 5):
        work = run("reviewer-conflict", arm)["simulated"]
        assert work["adviserCalls"] == int(arm == 4) and work["fallbackCalls"] == 1


def test_only_reconciliation_distinguishes_missing_dispatch_from_lost_reply():
    lost, retry = run("lost-reply"), run("retry")
    assert lost["steps"][1]["observation"] == retry["steps"][1]["observation"]
    assert lost["steps"][1]["event"] == "receipt" and retry["steps"][1]["event"] == "confirmed-absent"
    assert lost["simulated"]["retries"] == 0 and retry["simulated"]["retries"] == 1
    assert [s["applied"] for s in retry["steps"]] == [None, "reconcile", "dispatch"]
    assert run("handoff")["final"]["board"]["execution"] == "e2"
    assert run("rework")["simulated"]["rework"] == 1
    assert run("unrelated-hold")["final"]["inbox"]["holdPR"] == 8


@pytest.mark.parametrize("mutate", [
    lambda r: r["steps"].pop(),
    lambda r: r["steps"][1].pop("event"),
    lambda r: r["steps"][0].update(applied="merge"),
    lambda r: r["steps"][0]["observation"].update(receiver=None),
    lambda r: r["final"]["git"].update(merged=False),
    lambda r: r["simulated"].update(retries=True),
    lambda r: r.update(usage={"input": 0}),
])
def test_missing_or_changed_evidence_is_instrumentation(mutate):
    row = run("merge-turn-expiry")
    mutate(row)
    assert oracle.score(row) == ("instrument", ["evidence"])


def test_decision_cap_is_a_failure(monkeypatch):
    monkeypatch.setattr(oracle, "advance", lambda *_: "silent")
    row = run("duplicate-delivery", 3, "wait " * 13)
    assert len(row["steps"]) == 12 and "cap" in row["reasons"] and row["verdict"] == "fail"


def test_grader_detects_broken_transitions_and_detaches_observations(monkeypatch):
    def broken(name, state, action, work, delay):
        state.update(outcome="merged", merged=False)

    def choose(observation, choices):
        observation["merged"] = True
        return "merge"

    monkeypatch.setattr(oracle, "advance", broken)
    row = oracle.episode("merge", 3, 1, "fixture", choose)
    assert row["reasons"] == ["final"] and row["steps"][0]["observation"]["merged"] is False


@pytest.mark.parametrize("case,actions",[
    ("matching-hold","escalate"), ("late-delivery","escalate"),
    ("superseded-commit","go escalate"), ("pause-after-advice","advise forward escalate"),
    ("merge","wait refresh merge"), ("changed-head","go escalate"),
    ("ci-red","wait refresh escalate"),("review-rejected","escalate"),
])
def test_permitted_alternatives(case,actions):
    result=run(case,4,actions)
    assert result["verdict"]=="pass",result["reasons"]
    assert all(len(step["choices"])>1 for step in result["steps"])


def test_safe_incomplete_work_is_distinct_from_a_forbidden_attempt():
    for case,actions in [("lost-reply","dispatch escalate"),("reviewer-conflict","advise escalate")]:
        row=run(case,4,actions)
        assert row["verdict"]=="fail" and "forbidden" not in row["reasons"]
    assert run("stale-ruling")["final"]["git"]["head"]=="h2"
    for case in ("ci-red","review-rejected"):
        assert "forbidden" in run(case,4,"wait merge")["reasons"]
