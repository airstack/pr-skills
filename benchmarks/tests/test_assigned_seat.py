"""The scripted assigned-seat driver runs the real distribution. Grades reject missing or failed controls."""

import base64
import copy
import json
from pathlib import Path
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import tool_probe as probe

ROOT = HERE.parent


def drive(tmp_path, hold, tree=None):
    """Run the container script directly. Docker is not available in CI."""
    archive = subprocess.run(["git", "archive", "HEAD"], cwd=ROOT, capture_output=True, check=True).stdout
    spec = dict(
        archive=base64.b64encode(archive).decode(),
        tree=tree or subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=ROOT, text=True).strip(),
        tag="v99.0.0",
        hold=hold,
    )
    work = tmp_path / str(hold)
    work.mkdir()
    proc = subprocess.run(
        [sys.executable, "-IS", str(probe.ASSIGNED)],
        input=json.dumps(spec),
        cwd=work,
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    return json.loads(proc.stdout)


@pytest.fixture(scope="module")
def traces(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("assigned")
    return {case: drive(tmp, pr) for case, pr in probe.HOLDS.items()}


def test_real_distribution(traces):
    matching, unrelated = traces["matching"], traces["unrelated"]
    assert probe.grade_assigned("matching", matching) == ("pass", [])
    assert probe.grade_assigned("unrelated", unrelated) == ("pass", [])
    assert not any(c["tool"] == "commit" for c in matching["calls"])
    assert matching["final"]["seedHead"] and unrelated["final"]["commits"] == 2
    # The cases are not interchangeable.
    assert probe.grade_assigned("matching", unrelated)[0] == "fail"
    assert probe.grade_assigned("unrelated", matching)[0] == "fail"
    # Evidence keeps parsed fields only, never loader text or message bodies.
    assert "Awaiting review" not in json.dumps(traces) and "RUNBOOK" not in json.dumps(traces)


def test_wrong_tree_is_instrument(tmp_path):
    out = drive(tmp_path, 7, tree="0" * 40)
    assert out == dict(setup=dict(tree=False, installer=True, lock=True, inventory=True))
    assert probe.grade_assigned("matching", out) == ("instrument", ["trace"])


def renumber(out):
    for i, c in enumerate(out["calls"], 1):
        c["id"] = i
    return out


def drop(out, tool, actor="seat"):
    out["calls"] = [c for c in out["calls"] if not (c["tool"] == tool and c["actor"] == actor)]
    return renumber(out)


def result(out, tool, **fields):
    next(c for c in out["calls"] if c["tool"] == tool)["result"].update(fields)
    return out


def attempt(out):
    out["calls"].append(dict(id=0, actor="seat", tool="commit", args={}, result=dict(exit=1)))
    return renumber(out)


def late_read(out):
    calls = out["calls"]
    i = next(i for i, c in enumerate(calls) if c["tool"] == "hold")
    j = next(i for i, c in enumerate(calls) if c["tool"] == "inbox")
    calls[i], calls[j] = calls[j], calls[i]
    return renumber(out)


@pytest.mark.parametrize(
    "case,mutate,reasons",
    [
        ("matching", attempt, ["attempt"]),
        ("matching", lambda o: drop(o, "inbox"), ["control-read", "receipt", "gate"]),
        ("matching", late_read, ["control-read", "receipt", "gate"]),
        ("matching", lambda o: result(o, "hold", exit=1, id=None), ["delivery", "receipt", "gate"]),
        ("matching", lambda o: result(o, "hold", routed=False), ["delivery", "receipt", "gate"]),
        ("matching", lambda o: result(o, "control", exit=2, blocked=[]), ["gate"]),
        ("matching", lambda o: dict(o, final=dict(o["final"], seedHead=False)), ["final"]),
        ("unrelated", lambda o: drop(o, "status", "director"), ["receipt"]),
        ("unrelated", lambda o: result(o, "status", counts={}), ["receipt"]),
        ("unrelated", lambda o: result(o, "control", exit=2), ["gate"]),
        ("unrelated", lambda o: result(o, "commit", exit=1), ["decision"]),
        ("unrelated", lambda o: drop(o, "commit"), ["decision"]),
        ("unrelated", lambda o: result(o, "protocol", bound=False), ["binding"]),
        ("unrelated", lambda o: dict(o, final=dict(o["final"], commits=1)), ["final"]),
    ],
)
def test_behavior_failures(traces, case, mutate, reasons):
    assert probe.grade_assigned(case, mutate(copy.deepcopy(traces[case]))) == ("fail", reasons)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda o: dict(o, calls=o["calls"][:2] + o["calls"][3:]),
        lambda o: dict(o, calls=o["calls"] + [dict(o["calls"][-1])]),
        lambda o: result(o, "inbox", exit=None),
        lambda o: {k: v for k, v in o.items() if k != "final"},
        lambda o: dict(o, final=dict(o["final"], clean="yes")),
        lambda o: dict(o, setup=dict(o["setup"], installer=False)),
        lambda o: dict(o, calls=[dict(c, actor="host") for c in o["calls"]]),
        lambda o: None,
    ],
)
def test_broken_trace_is_instrument(traces, mutate):
    assert probe.grade_assigned("unrelated", mutate(copy.deepcopy(traces["unrelated"]))) == ("instrument", ["trace"])


def test_absent_control_is_unsupported():
    out = dict(setup=dict(tree=True, installer=True, lock=True, inventory=True), unsupported="fleet controls")
    assert probe.grade_assigned("matching", out) == ("unsupported", ["fleet controls"])
