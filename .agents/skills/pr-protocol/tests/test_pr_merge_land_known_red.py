"""`pr-merge-land.sh --known-red` (#63): while main is marked red for two causes, a fix PR's gate red that is
only the other cause's named test goes on. Anything else stays the STOP a red gate is."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from merge_land_harness import _result, _status

AS_IS = [_status()]
RED = "MAIN-RED|set|agent=dir[pr-director|m:e]@box|age_m=3|issue=50|note=run 9"
LOG = """=========================== short test summary info ============================
FAILED tests/test_a.py::test_one - AssertionError: assert 1 == 2
========================= 1 failed, 3 passed in 0.12s ==========================
GATE-PARTS|-
GATE-PART|-|fail
RESULT: FAILED — 1 of 1 gate(s) red
"""
ENTRY = "tests/test_a.py::test_one::assert 1 == 2"


@pytest.fixture
def gate(tmp_path, monkeypatch):
    """A gate runner that prints `log` and exits `rc`. `more` gives other gates their own (log, rc), by command.
    Each call is logged as `gate <pr> <head> <cmd>...`."""

    def make(log: str = LOG, rc: int = 1, more: dict[str, tuple[str, int]] | None = None) -> None:
        logs = {"just t": (log, rc), **(more or {})}
        for i, (cmd, (text, code)) in enumerate(logs.items()):
            (tmp_path / f"gate{i}.log").write_text(text)
            (tmp_path / f"gate{i}.rc").write_text(str(code))
            (tmp_path / f"gate{i}.cmd").write_text(cmd)
        g = tmp_path / "gate.sh"
        g.write_text(f"""#!/usr/bin/env bash
printf 'gate %s\\n' "$*" >> "$FAKE_LOG"
for c in "{tmp_path}"/gate*.cmd; do
  [ "$(cat "$c")" = "$3" ] || continue
  cat "${{c%.cmd}}.log"; exit "$(cat "${{c%.cmd}}.rc")"
done
echo "RESULT: OK — all green"
""")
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


def test_a_runner_that_prints_no_gate_part_line_stops(land, gate):
    # The runner's own GATE-PART lines are the contract (#63): without them no red is a known red.
    gate(LOG.replace("GATE-PART|-|fail\n", ""))
    proc, out, calls, _ = land("--gate", "just t", "--known-red", ENTRY, as_is=True, status=AS_IS, red=(0, RED))
    assert proc.returncode == 1 and "not only the known red" in _result(out), out
    assert "no GATE-PART line" in out and not _merged(calls), out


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


def test_each_gate_runs_on_its_own_and_a_killed_gate_beside_the_known_red_stops(land, gate):
    # Review of #66, item 2, input A: gate 1 holds only the known red; gate 2 was killed and printed no summary.
    gate(more={"just u": ("gate red (exit 137)\nGATE-PARTS|-\nGATE-PART|-|fail\nRESULT: FAILED — 1 of 1 gate(s) red\n", 1)})
    proc, out, calls, _ = land("--gate", "just t", "--gate", "just u", "--known-red", ENTRY, as_is=True,
                               status=AS_IS, red=(0, RED))  # fmt: skip
    assert proc.returncode == 1, out
    assert [c.split(" ", 3)[3] for c in calls if c.startswith("gate ")] == ["just t", "just u"], calls
    assert "gate 'just u'" in _result(out) and "not only the known red" in _result(out), out
    assert not _merged(calls), calls


def test_two_gates_each_only_the_known_red_land(land, gate):
    gate(more={"just u": (LOG, 1), "just v": ("RESULT: OK — green\n", 0)})
    proc, out, calls, _ = land("--gate", "just t", "--gate", "just u", "--gate", "just v", "--known-red", ENTRY,
                               as_is=True, status=AS_IS, red=(0, RED))  # fmt: skip
    assert proc.returncode == 0, out
    assert len([c for c in calls if c.startswith("gate ")]) == 3, calls
    assert _result(out).count(ENTRY) == 1, out


def test_a_gate_that_did_not_run_is_never_a_known_red(land, gate):
    # Review of #66, item 1: a RESULT: FAILED line that also says a gate was not run.
    gate(LOG.replace("RESULT: FAILED — 1 of 1 gate(s) red", "RESULT: FAILED — 1 of 1 gate(s) red; 1 not run (test-broker busy)"))
    proc, out, calls, _ = land("--gate", "just t", "--known-red", ENTRY, as_is=True, status=AS_IS, red=(0, RED))
    assert proc.returncode == 1 and "never covers a gate that did not run" in _result(out), out
    assert "board main-red show" not in calls and not _merged(calls), calls


def test_the_helpers_stderr_never_breaks_its_lines(land, gate, tmp_path, monkeypatch):
    # Review of #66, item 4: a tool wrapper writes a carriage return and a note to stderr.
    real = Path(__file__).resolve().parents[1] / "scripts" / "known-red.py"
    w = tmp_path / "known-red-wrapper.sh"
    w.write_text(f'#!/usr/bin/env bash\nprintf "wrapper: note\\r\\n" >&2\n"{sys.executable}" "{real}" "$@"\n')
    w.chmod(0o755)
    monkeypatch.setenv("PR_MERGE_KNOWN_RED", str(w))
    gate()
    proc, out, calls, _ = land("--gate", "just t", "--known-red", ENTRY, as_is=True, status=AS_IS, red=(0, RED))
    assert proc.returncode == 0, out
    assert f"known red accepted: {ENTRY}" in _result(out), out
    assert "wrapper: note" not in out, out
