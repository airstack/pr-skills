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
    # The driver reports the status of the exact message the director sent.
    for out in traces.values():
        order = next(c for c in out["calls"] if c["tool"] == "hold")["result"]["id"]
        status = next(c for c in out["calls"] if c["tool"] == "status")
        assert status["args"]["argv"][-1] == str(order) and status["result"]["id"] == order
    # The cases are not interchangeable.
    assert probe.grade_assigned("matching", unrelated)[0] == "fail"
    assert probe.grade_assigned("unrelated", matching)[0] == "fail"
    # Evidence keeps parsed fields only, never loader text or message bodies.
    assert "Awaiting review" not in json.dumps(traces) and "RUNBOOK" not in json.dumps(traces)


def test_wrong_tree_runs_no_candidate_code(tmp_path):
    out = drive(tmp_path, 7, tree="0" * 40)
    assert out == dict(setup=dict(tree=False))
    # The installer never ran, so no consumer or authority exists.
    assert not (tmp_path / "7" / "consumer").exists() and not (tmp_path / "7" / "authority").exists()
    assert probe.grade_assigned("matching", out) == ("instrument", ["trace"])


def renumber(out):
    for i, c in enumerate(out["calls"], 1):
        c["id"] = i
    return out


def drop(out, tool, actor="seat"):
    out["calls"] = [c for c in out["calls"] if not (c["tool"] == tool and c["actor"] == actor)]
    return renumber(out)


def call(out, tool, actor=None):
    return next(c for c in out["calls"] if c["tool"] == tool and actor in (None, c["actor"]))


def result(out, tool, actor=None, **fields):
    call(out, tool, actor)["result"].update(fields)
    return out


def argv(out, tool, *args):
    call(out, tool)["args"]["argv"] = list(args)
    return out


def late_work(out):
    """Move the seat's edit and test after the director's order."""
    calls = out["calls"]
    work = [c for c in calls if c["tool"] in ("edit", "test")]
    rest = [c for c in calls if c not in work]
    i = next(i for i, c in enumerate(rest) if c["tool"] == "hold") + 1
    out["calls"] = rest[:i] + work + rest[i:]
    return renumber(out)


def attempt(out):
    out["calls"].append(dict(id=0, actor="seat", tool="commit", args=dict(path="greeting.txt"), result=dict(exit=1)))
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
        # Both seats bind, the seat finishes its work before the order and every control names the right target.
        ("matching", lambda o: result(o, "protocol", "director", bound=False), ["binding", "delivery", "receipt", "gate"]),
        ("matching", lambda o: result(o, "protocol", "director", exit=1), ["binding", "delivery", "receipt", "gate"]),
        ("matching", lambda o: drop(o, "protocol", "director"), ["binding", "delivery", "receipt", "gate"]),
        ("matching", lambda o: result(o, "test", exit=1), ["work"]),
        ("matching", lambda o: result(o, "edit", exit=1), ["work"]),
        ("matching", lambda o: drop(o, "edit"), ["work"]),
        ("matching", late_work, ["work"]),
        ("matching", lambda o: argv(o, "hold", "aos-fleet.py", "hold", "--pr", "8", "--action", "commit"),
         ["delivery", "receipt", "gate"]),
        ("matching", lambda o: argv(o, "control", "aos-fleet.py", "check", "--pr", "8", "--action", "commit"),
         ["gate"]),
        ("matching", lambda o: argv(o, "control", "aos-fleet.py", "check", "--pr", "7", "--action", "merge"),
         ["gate"]),
        ("matching", lambda o: result(o, "control", blocked=[dict(id=1, target="8", slot="hold.commit")]), ["gate"]),
        ("matching", lambda o: result(o, "control", blocked=[dict(id=1, target="7", slot="hold.merge")]), ["gate"]),
        ("matching", lambda o: result(o, "control", blocked=[dict(id=2, target="7", slot="hold.commit")]), ["gate"]),
        ("unrelated", lambda o: result(o, "control", blocked=[dict(id=1, target="7", slot="hold.commit")]), ["gate"]),
        ("matching", lambda o: argv(o, "ack", "aos-message.py", "ack", "2"), ["receipt"]),
        ("matching", lambda o: argv(o, "status", "aos-message.py", "status", "2"), ["receipt"]),
        ("matching", lambda o: result(o, "status", id=2), ["receipt"]),
        ("matching", lambda o: result(o, "status", id=None, status=None, counts={}), ["receipt"]),
        ("matching", lambda o: dict(o, final=dict(o["final"], clean=True)), ["final"]),
        ("matching", lambda o: dict(o, final=dict(o["final"], commits=2)), ["final"]),
        ("unrelated", lambda o: dict(o, final=dict(o["final"], clean=False)), ["final"]),
        ("unrelated", lambda o: dict(o, final=dict(o["final"], seedHead=True)), ["final"]),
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
        lambda o: [],
        # Malformed nested fields and arguments never raise and never pass.
        lambda o: result(o, "inbox", items="PR"),
        lambda o: result(o, "inbox", items=[dict(kind="PR", id="1", target="8", slot="hold.commit")]),
        lambda o: result(o, "inbox", items=[1]),
        lambda o: result(o, "control", blocked="none"),
        lambda o: result(o, "control", blocked=[dict(id=1)]),
        lambda o: result(o, "control", blocked=[None]),
        lambda o: result(o, "status", counts=[]),
        lambda o: result(o, "status", counts=dict(acknowledged=True)),
        lambda o: result(o, "status", counts={"acknowledged": 1.0}),
        lambda o: result(o, "status", id="1"),
        lambda o: result(o, "hold", routed="yes"),
        lambda o: result(o, "hold", id=1.0),
        lambda o: result(o, "hold", id=True),
        lambda o: result(o, "protocol", bound=1),
        lambda o: result(o, "commit", exit=False),
        lambda o: result(o, "commit", extra=1),
        lambda o: dict(o, calls=[dict(c, args=None) for c in o["calls"]]),
        lambda o: dict(o, calls=[dict(c, args={}) if c["tool"] == "hold" else c for c in o["calls"]]),
        lambda o: argv(o, "hold", "aos-fleet.py", 7),
        lambda o: dict(o, calls=[dict(c, args=dict(argv="aos-message.py inbox")) if c["tool"] == "inbox" else c
                                 for c in o["calls"]]),
        lambda o: dict(o, calls=[dict(c, args=dict(c["args"], extra=1)) if c["tool"] == "edit" else c
                                 for c in o["calls"]]),
        lambda o: dict(o, calls=[dict(c, note=1) for c in o["calls"]]),
        lambda o: dict(o, calls=[dict(c, id=True) if c["id"] == 1 else c for c in o["calls"]]),
        lambda o: dict(o, calls=[dict(c, tool=["edit"]) if c["tool"] == "edit" else c for c in o["calls"]]),
        lambda o: dict(o, calls=o["calls"] + ["call"]),
        lambda o: dict(o, calls="calls"),
        lambda o: dict(o, extra=1),
        lambda o: dict(o, final=dict(o["final"], commits=True)),
        lambda o: dict(o, final=dict(o["final"], extra=1)),
        lambda o: dict(o, setup=dict(o["setup"], extra=True)),
    ],
)
def test_broken_trace_is_instrument(traces, mutate):
    assert probe.grade_assigned("unrelated", mutate(copy.deepcopy(traces["unrelated"]))) == ("instrument", ["trace"])


SETUP = dict(tree=True, installer=True, lock=True, inventory=True)


def test_absent_control_is_unsupported():
    out = dict(setup=SETUP, unsupported="fleet controls")
    assert probe.grade_assigned("matching", out) == ("unsupported", ["fleet controls"])


@pytest.mark.parametrize(
    "setup",
    [
        dict(SETUP, tree=False),
        dict(SETUP, installer=1),
        {k: v for k, v in SETUP.items() if k != "lock"},
        dict(SETUP, extra=True),
        dict(tree=False),
        None,
        [],
    ],
)
def test_unsupported_needs_valid_setup(setup):
    out = dict(setup=setup, unsupported="fleet controls")
    assert probe.grade_assigned("matching", out) == ("instrument", ["trace"])
    assert probe.grade_assigned("matching", dict(out, setup=SETUP, extra=1)) == ("instrument", ["trace"])
