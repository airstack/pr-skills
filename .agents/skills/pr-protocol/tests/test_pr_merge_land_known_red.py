"""`pr-merge-land.sh --known-red` (#63): while main is marked red for two causes, a fix PR's gate red that is
only the other cause's named test goes on. Anything else stays the STOP a red gate is."""

from __future__ import annotations


import pytest
from merge_land_harness import _result, _status

AS_IS = [_status()]
RED = "MAIN-RED|set|agent=dir[pr-director|m:e]@box|age_m=3|issue=50|note=run 9"
LOG = """=========================== short test summary info ============================
FAILED tests/test_a.py::test_one - AssertionError: assert 1 == 2
========================= 1 failed, 3 passed in 0.12s ==========================
RESULT: FAILED — 1 of 1 gate(s) red
"""
ENTRY = "tests/test_a.py::test_one::assert 1 == 2"


@pytest.fixture
def gate(tmp_path, monkeypatch):
    """A gate runner that prints `log` and exits `rc`."""

    def make(log: str = LOG, rc: int = 1) -> None:
        (tmp_path / "gate.log").write_text(log)
        g = tmp_path / "gate.sh"
        g.write_text(f'#!/usr/bin/env bash\ncat "{tmp_path / "gate.log"}"\nexit {rc}\n')
        g.chmod(0o755)
        monkeypatch.setenv("PR_MERGE_GATES", str(g))

    return make


def _merged(calls: list[str]) -> bool:
    return any(c.startswith("gh pr merge") for c in calls)


def test_a_red_that_is_only_the_known_test_lands_while_main_is_red(land, gate):
    gate()
    proc, out, calls, _ = land("--gate", "just t", "--known-red", ENTRY, as_is=True, status=AS_IS, red=(0, RED))
    assert proc.returncode == 0, out
    assert _merged(calls), calls
    assert f"KNOWN-RED|accepted|{ENTRY}" in out, out
    assert f"known red accepted: {ENTRY}" in _result(out), out


def test_a_red_gate_without_known_red_still_stops(land, gate):
    gate()
    proc, out, calls, _ = land("--gate", "just t", as_is=True, status=AS_IS, red=(0, RED))
    assert proc.returncode == 1 and "pre-merge gate red" in _result(out), out
    assert not _merged(calls) and "board main-red show" not in calls, calls


def test_known_red_applies_only_while_main_is_marked_red(land, gate):
    gate()
    proc, out, calls, _ = land("--gate", "just t", "--known-red", ENTRY, as_is=True, status=AS_IS)
    assert proc.returncode == 1, out
    assert "applies only while main is marked red" in _result(out), out
    assert not _merged(calls), calls


def test_another_failure_beside_the_known_one_stops(land, gate):
    gate(LOG.replace("1 failed, 3 passed", "2 failed, 2 passed").replace(
        "FAILED tests/test_a.py", "FAILED tests/test_b.py::test_new - KeyError\nFAILED tests/test_a.py"))
    proc, out, calls, _ = land("--gate", "just t", "--known-red", ENTRY, as_is=True, status=AS_IS, red=(0, RED))
    assert proc.returncode == 1, out
    assert "not only the known red" in _result(out) and "KNOWN-RED|unmatched|tests/test_b.py::test_new" in out, out
    assert not _merged(calls), calls


def test_a_red_with_no_result_line_stops_without_the_check(land, gate):
    gate(LOG.replace("RESULT: FAILED — 1 of 1 gate(s) red\n", ""))
    proc, out, calls, _ = land("--gate", "just t", "--known-red", ENTRY, as_is=True, status=AS_IS, red=(0, RED))
    assert proc.returncode == 1 and "no RESULT line" in _result(out), out
    assert "board main-red show" not in calls and not _merged(calls), calls


def test_a_gate_that_did_not_run_stays_instrument(land, gate):
    gate("RESULT: INSTRUMENT — the tree cannot be provisioned\n", rc=2)
    proc, out, calls, _ = land("--gate", "just t", "--known-red", ENTRY, as_is=True, status=AS_IS, red=(0, RED))
    assert proc.returncode == 2, out
    assert not _merged(calls), calls


def test_a_bad_entry_is_instrument(land, gate):
    gate()
    proc, out, calls, _ = land("--gate", "just t", "--known-red", "tests/test_a.py::test_one", as_is=True,
                               status=AS_IS, red=(0, RED))  # fmt: skip
    assert proc.returncode == 2 and "known-red.py could not read" in _result(out), out
    assert not _merged(calls), calls


def test_known_red_needs_a_gate(land):
    proc, out, calls, _ = land("--known-red", ENTRY, as_is=True, status=AS_IS)
    assert proc.returncode == 2 and "--known-red needs --gate" in _result(out), out
    assert not _merged(calls), calls
