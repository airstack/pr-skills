"""known-red.py (#63): a red gate lands as a known red only when the runner's GATE-PART lines and every failed
test in its log agree that the red is only the named entries."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "known-red.py"

VITEST_NAME = "an approve over many rows > picks 102 inboxes"
VITEST_BODY = f"""[rpc-hub-3]  RUN  v4.1.12 /w/services/rpc-hub
[rpc-hub-2]  RUN  v4.1.12 /w/services/rpc-hub
[rpc-hub-3]  \x1b[31m❯\x1b[39m |shared| src/approvals/kind.int.test.ts (97 tests | 1 failed) 16945ms
[rpc-hub-2]  ✓ |shared| src/webhooks/push.int.test.ts (7 tests) 204ms
[rpc-hub-3] ⎯⎯⎯⎯⎯⎯⎯ Failed Tests 1 ⎯⎯⎯⎯⎯⎯⎯
[rpc-hub-3]
[rpc-hub-2] AssertionError: a line from another shard
[rpc-hub-3]  FAIL  |shared| src/approvals/kind.int.test.ts > {VITEST_NAME}
[rpc-hub-3] AssertionError: the approve statements: expected 308 to be less than or equal to 306
[rpc-hub-3]  ❯ src/approvals/kind.int.test.ts:1841:81
[rpc-hub-3]
[rpc-hub-3]  Test Files  1 failed | 153 passed (154)
[rpc-hub-3]       Tests  1 failed | 3928 passed (3929)
[rpc-hub-2]  Test Files  36 passed (36)
[rpc-hub-2]       Tests  1281 passed | 1 skipped (1282)
"""
# The runner's own lines, after every part's output (#68): the plan, then one result per planned part.
VITEST_PARTS = "GATE-PARTS|rpc-hub-3,rpc-hub-2\nGATE-PART|rpc-hub-3|fail\nGATE-PART|rpc-hub-2|pass\n"


def vt(extra: str = "", parts: str = VITEST_PARTS) -> str:
    """The vitest gate log: the parts' output, `extra` after it, then the runner's part lines."""
    return VITEST_BODY + extra + parts


VITEST_RED = vt()
VITEST_ENTRY = f"services/rpc-hub/src/approvals/kind.int.test.ts::{VITEST_NAME}::expected 308 to be less than or equal to 306"

PYTEST_RED = """============================= test session starts ==============================
F.F..
=========================== short test summary info ============================
FAILED tests/test_a.py::TestX::test_one - AssertionError: assert 1 == 2
FAILED tests/test_b.py::test_two - KeyError: 'k'
========================= 2 failed, 3 passed in 0.12s ==========================
GATE-PARTS|-
GATE-PART|-|fail
RESULT: FAILED — 1 of 1 gate(s) red
"""
PYTEST_A = "tests/test_a.py::TestX::test_one::assert 1 == 2"
PYTEST_B = "tests/test_b.py::test_two::KeyError: 'k'"


def run(tmp_path: Path, log: str, *entries: str) -> subprocess.CompletedProcess:
    f = tmp_path / "gates.log"
    f.write_text(log)
    args = [a for e in entries for a in ("--entry", e)]
    return subprocess.run([sys.executable, str(SCRIPT), "--log", str(f), *args], capture_output=True, text=True)


def last(r: subprocess.CompletedProcess) -> str:
    return r.stdout.strip().splitlines()[-1]


def refused(r: subprocess.CompletedProcess, why: str) -> bool:
    return r.returncode == 1 and last(r).startswith("RESULT: REFUSED") and why in last(r)


# ── the tests: what matches an entry ──
def test_a_vitest_red_that_is_only_the_known_test_is_accepted(tmp_path):
    # The entry's path is from the repo root; the log's is from the package. Shards interleave in one log.
    r = run(tmp_path, VITEST_RED, VITEST_ENTRY)
    assert r.returncode == 0, r.stdout
    assert f"KNOWN-RED|accepted|{VITEST_ENTRY}" in r.stdout.splitlines()
    assert last(r).startswith("RESULT: OK")


def test_another_failure_text_is_refused(tmp_path):
    entry = f"services/rpc-hub/src/approvals/kind.int.test.ts::{VITEST_NAME}::expected 1 to be 2"
    r = run(tmp_path, VITEST_RED, entry)
    assert refused(r, "match no known-red entry"), r.stdout
    assert "KNOWN-RED|unmatched|/w/services/rpc-hub/src/approvals/kind.int.test.ts::" in r.stdout


def test_a_name_or_file_that_only_ends_the_same_is_another_test(tmp_path):
    # Review of #66, item 5: the last part of the chain, or a short path, can name another suite's test.
    for entry in (
        "services/rpc-hub/src/approvals/kind.int.test.ts::picks 102 inboxes::expected 308 to be",
        f"kind.int.test.ts::{VITEST_NAME}::expected 308 to be",
        f"services/other/src/approvals/kind.int.test.ts::{VITEST_NAME}::expected 308 to be",
    ):
        assert refused(run(tmp_path, VITEST_RED, entry), "match no known-red entry"), entry


def test_a_failure_text_shorter_than_ten_characters_is_instrument(tmp_path):
    r = run(tmp_path, VITEST_RED, f"services/rpc-hub/src/approvals/kind.int.test.ts::{VITEST_NAME}::expected")
    assert r.returncode == 2 and "at least 10 characters" in last(r)


def test_grouped_vitest_failures_share_the_error_after_them(tmp_path):
    # Review of #66, nit 6: vitest prints one error under the FAIL lines of tests that fail the same way.
    grouped = VITEST_RED.replace(
        f"[rpc-hub-3]  FAIL  |shared| src/approvals/kind.int.test.ts > {VITEST_NAME}\n",
        f"[rpc-hub-3]  FAIL  |shared| src/approvals/kind.int.test.ts > {VITEST_NAME}\n"
        "[rpc-hub-3]  FAIL  |shared| src/approvals/kind.int.test.ts > an approve over many rows > picks 103\n",
    ).replace("Failed Tests 1", "Failed Tests 2").replace("Tests  1 failed | 3928", "Tests  2 failed | 3927")
    second = "services/rpc-hub/src/approvals/kind.int.test.ts::an approve over many rows > picks 103::expected 308 to be"
    r = run(tmp_path, grouped, VITEST_ENTRY, second)
    assert r.returncode == 0, r.stdout
    assert f"KNOWN-RED|accepted|{second}" in r.stdout


def test_a_pytest_red_needs_an_entry_for_every_failed_test(tmp_path):
    assert run(tmp_path, PYTEST_RED, PYTEST_A, PYTEST_B).returncode == 0
    r = run(tmp_path, PYTEST_RED, PYTEST_A)
    assert r.returncode == 1 and "KNOWN-RED|unmatched|tests/test_b.py::test_two|KeyError: 'k'" in r.stdout


def test_an_entry_that_did_not_fail_is_named_not_seen(tmp_path):
    other = "tests/test_c.py::test_three::boom: no such row"
    r = run(tmp_path, PYTEST_RED, PYTEST_A, PYTEST_B, other)
    assert r.returncode == 0 and f"KNOWN-RED|not-seen|{other}" in r.stdout


def test_pytest_q_and_rootdir_are_read(tmp_path):
    log = (
        "rootdir: /w/svc, configfile: pyproject.toml\n"
        "FAILED tests/test_a.py::TestX::test_one - AssertionError: assert 1 == 2\n"
        "1 failed, 3 passed in 0.12s\nGATE-PARTS|-\nGATE-PART|-|fail\n"
    )
    assert run(tmp_path, log, "svc/tests/test_a.py::TestX::test_one::assert 1 == 2").returncode == 0
    assert run(tmp_path, log, "other/tests/test_a.py::TestX::test_one::assert 1 == 2").returncode == 1


# ── the parts: the runner's GATE-PART lines ──
def test_a_log_with_no_gate_part_line_is_refused(tmp_path):
    r = run(tmp_path, vt(parts="GATE-PARTS|rpc-hub-3,rpc-hub-2\n"), VITEST_ENTRY)
    assert refused(r, "no GATE-PART line"), r.stdout
    r = run(tmp_path, vt(parts="GATE-PART|rpc-hub-3|fail\nGATE-PART|rpc-hub-2|pass\n"), VITEST_ENTRY)
    assert refused(r, "0 GATE-PARTS line(s)"), r.stdout


def test_a_part_that_died_before_its_tests_is_refused(tmp_path):
    # Fourth review of #66: a shard prints only its setup lines, then is killed. Its runner says it failed.
    extra = "[unit-2] === [2s] install\n[unit-2] === [40s] test\n"
    parts = VITEST_PARTS.replace("rpc-hub-2\n", "rpc-hub-2,unit-2\n", 1) + "GATE-PART|unit-2|fail\n"
    assert refused(run(tmp_path, vt(extra, parts), VITEST_ENTRY), "part unit-2 failed, and no failed test"), extra
    # A failed part that printed nothing at all.
    parts = VITEST_PARTS.replace("rpc-hub-2\n", "rpc-hub-2,unit-3\n", 1) + "GATE-PART|unit-3|fail\n"
    r = run(tmp_path, vt(parts=parts), VITEST_ENTRY)
    assert refused(r, "part unit-3 failed, and the log has no lines of it"), r.stdout


def test_a_part_that_did_not_run_is_refused(tmp_path):
    parts = VITEST_PARTS.replace("rpc-hub-2\n", "rpc-hub-2,unit-2\n", 1) + "GATE-PART|unit-2|not-run\n"
    r = run(tmp_path, vt(parts=parts), VITEST_ENTRY)
    assert refused(r, "part unit-2 did not run"), r.stdout


def test_a_gate_part_line_inside_a_part_does_not_count(tmp_path):
    # Only the runner speaks for a part: a tagged GATE-PART line is a test's output.
    log = vt(parts="GATE-PARTS|rpc-hub-3,rpc-hub-2\n[rpc-hub-3] GATE-PART|rpc-hub-3|fail\n")
    assert refused(run(tmp_path, log, VITEST_ENTRY), "GATE-PART")


def test_console_lines_from_tools_and_tests_are_not_read_as_parts(tmp_path):
    # Review of #66, item 10, and a package manager's own line when a test script fails: no part, so no red to read.
    extra = "[svc] token verify failed: bad sig\n[ELIFECYCLE] Test failed. See above for more details.\n"
    extra += "[test-runner] 4 CPU(s) granted: vitest --maxWorkers=4\nshard s9 timed out after 1800s\n"
    assert run(tmp_path, vt(extra), VITEST_ENTRY).returncode == 0


# ── the runs: each must end with its summary, and count what it read ──
def test_a_count_that_does_not_match_the_failures_read_is_refused(tmp_path):
    # The summary counts 3, and only 2 FAILED lines were printed: a failure the check cannot see.
    log = PYTEST_RED.replace("2 failed, 3 passed", "3 failed, 2 passed")
    assert refused(run(tmp_path, log, PYTEST_A, PYTEST_B), "counts 3 failed test(s), and 2 were read")


def test_a_summary_must_count_the_failures_of_its_own_run(tmp_path):
    # Two runs in one shard: the first's count is short by one, the second's long by one. The totals agree.
    two = vt("[rpc-hub-3]  RUN  v4.1.12 /w/services/approval\n[rpc-hub-3]       Tests  1 failed | 3 passed (4)\n").replace(
        "Tests  1 failed | 3928", "Tests  0 failed | 3929"
    )
    assert refused(run(tmp_path, two, VITEST_ENTRY), "were read in its run")


def test_a_red_with_no_test_summary_is_refused(tmp_path):
    # A build or lint red prints no test summary: the check cannot read it as a known red.
    log = "error TS2322: Type 'string' is not assignable\nGATE-PARTS|-\nGATE-PART|-|fail\nRESULT: FAILED — 1 gate red\n"
    assert refused(run(tmp_path, log, PYTEST_A), "part - failed, and no failed test")


def test_a_run_killed_before_its_summary_is_refused(tmp_path):
    extra = "[rpc-hub-3]  RUN  v4.1.12 /w/services/approval\n[rpc-hub-3]  ✓ src/a.test.ts\n"
    assert refused(run(tmp_path, vt(extra), VITEST_ENTRY), "a test run ended with no summary")


def test_a_pytest_q_run_killed_before_its_summary_is_refused(tmp_path):
    # Second review of #66, item 9: the second -q run prints progress, then dies.
    log = (
        "FAILED tests/test_a.py::TestX::test_one - AssertionError: assert 1 == 2\n1 failed, 3 passed in 0.12s\n"
        "..F\nGATE-PARTS|-\nGATE-PART|-|fail\n"
    )
    assert refused(run(tmp_path, log, PYTEST_A), "a test run ended with no summary")
    assert "Killed" in run(tmp_path, log + "Killed\n", PYTEST_A).stdout


def test_a_vitest_run_with_no_test_files_ends_at_that_line(tmp_path):
    none0 = "[rpc-hub-2]  RUN  v4.1.12 /w/services/empty\n[rpc-hub-2] No test files found, exiting with code 0\n"
    assert run(tmp_path, vt(none0), VITEST_ENTRY).returncode == 0
    r = run(tmp_path, vt(none0.replace("code 0", "code 1")), VITEST_ENTRY)
    assert refused(r, "found no test files and exited 1"), r.stdout


# ── what is never a test failure ──
def test_a_suite_that_failed_to_load_is_refused(tmp_path):
    log = vt("[rpc-hub-3] ⎯⎯⎯ Failed Suites 1 ⎯⎯⎯\n[rpc-hub-3]  FAIL  src/x.test.ts [ src/x.test.ts ]\n")
    assert refused(run(tmp_path, log, VITEST_ENTRY), "failed to load")


def test_a_pytest_error_is_refused(tmp_path):
    log = PYTEST_RED.replace("2 failed, 3 passed", "2 failed, 3 passed, 1 error")
    assert refused(run(tmp_path, log + "ERROR tests/test_c.py - ImportError\n", PYTEST_A, PYTEST_B), "error")


def test_a_vitest_unhandled_error_is_refused(tmp_path):
    # Review of #66, item 3.
    for extra in (
        "[rpc-hub-3] ⎯⎯⎯⎯ Unhandled Errors ⎯⎯⎯⎯\n",
        "[rpc-hub-3] Vitest caught 1 unhandled error during the test run.\n",
        "[rpc-hub-3]       Errors  1 error\n",
    ):
        assert refused(run(tmp_path, vt(extra), VITEST_ENTRY), "unhandled error"), extra
    # A passing test's name that says "unhandled error" is no error.
    log = VITEST_RED.replace("✓ |shared| src/webhooks/push", "✓ logs an unhandled error once; src/webhooks/push")
    assert run(tmp_path, log, VITEST_ENTRY).returncode == 0


# ── recaps: a wrapper's repeat after the runs ──
def test_a_wrappers_recap_after_the_runs_is_not_counted_twice(tmp_path):
    recap = (
        "vitest: Tests 1 failed | 3928 passed (3929)\n      Tests  1 failed | 3928 passed (3929)\n"
        f" FAIL  src/approvals/kind.int.test.ts > {VITEST_NAME}\nError: Test timed out in 5000ms.\n"
    )
    assert run(tmp_path, vt(recap), VITEST_ENTRY).returncode == 0


def test_a_recap_that_names_a_failure_no_run_read_is_refused(tmp_path):
    # Second review of #66, item 8: after the run, a block with no RUN line names another failure.
    extra = (
        "[rpc-hub-3] ⎯⎯⎯ Failed Tests 1 ⎯⎯⎯\n[rpc-hub-3]  FAIL  src/z.unit.test.ts > other\n"
        "[rpc-hub-3] AssertionError: boom\n[rpc-hub-3]       Tests  1 failed (1)\n"
    )
    assert refused(run(tmp_path, vt(extra), VITEST_ENTRY), "never read in one: src/z.unit.test.ts > other")
    r = run(tmp_path, vt("      Tests  2 failed | 3927 passed (3929)\n"), VITEST_ENTRY)
    assert refused(r, "outside every run counts 2"), r.stdout


# ── usage ──
def test_a_bad_entry_or_log_is_instrument(tmp_path):
    for entry in ("tests/test_a.py::test_one", "::test_one::text is long", "tests/test_a.py::test_one::  "):
        r = run(tmp_path, PYTEST_RED, entry)
        assert r.returncode == 2 and last(r).startswith("RESULT: INSTRUMENT"), (entry, r.stdout)
    r = subprocess.run(
        [sys.executable, str(SCRIPT), "--log", str(tmp_path / "none"), "--entry", PYTEST_A],
        capture_output=True,
        text=True,
    )
    assert r.returncode == 2 and "cannot read the gate log" in r.stdout


# ── the plan (#68): GATE-PARTS names every part, from the gate's plan, not from its results ──
def test_a_planned_part_with_no_result_line_is_refused(tmp_path):
    # F1: the bridge drops the line of the part that died. The plan still names it.
    extra = "[s2] === install\n"
    parts = "GATE-PARTS|rpc-hub-3,rpc-hub-2,s2\nGATE-PART|rpc-hub-3|fail\nGATE-PART|rpc-hub-2|pass\n"
    r = run(tmp_path, vt(extra, parts), VITEST_ENTRY)
    assert refused(r, "part s2 is planned, and the gate printed 0 GATE-PART line(s) for it"), r.stdout


def test_a_result_line_for_a_part_not_planned_is_refused(tmp_path):
    r = run(tmp_path, vt(parts=VITEST_PARTS + "GATE-PART|s9|pass\n"), VITEST_ENTRY)
    assert refused(r, "part s9 has a GATE-PART line, and GATE-PARTS does not plan it"), r.stdout
    r = run(tmp_path, vt(parts=VITEST_PARTS + "GATE-PART|rpc-hub-2|pass\n"), VITEST_ENTRY)
    assert refused(r, "part rpc-hub-2 is planned, and the gate printed 2"), r.stdout


def test_a_test_run_in_a_part_not_planned_is_refused(tmp_path):
    # The plan and the results both leave out s2, but s2's output holds a test run.
    extra = "[s2]  RUN  v4.1.12 /w/services/x\n[s2]       Tests  3 passed (3)\n"
    assert refused(run(tmp_path, vt(extra), VITEST_ENTRY), "the output of part s2 holds a test run")


def test_part_lines_count_only_after_every_parts_output(tmp_path):
    # F2: an untagged test run prints its own GATE-PART lines. They come before the end of the run, so they do
    # not count; the gate printed none after it.
    log = (
        "============================= test session starts ==============================\n"
        "GATE-PARTS|-\nGATE-PART|-|pass\n"
        "FAILED tests/test_a.py::TestX::test_one - AssertionError: assert 1 == 2\n"
        "========================= 1 failed, 3 passed in 0.12s ==========================\n"
    )
    r = run(tmp_path, log, PYTEST_A)
    assert refused(r, "came before the end of the parts' output"), r.stdout
    assert run(tmp_path, log + "GATE-PARTS|-\nGATE-PART|-|fail\n", PYTEST_A).returncode == 0
    # A part's lines after the runner's: the runner's lines no longer come after every part.
    r = run(tmp_path, VITEST_RED + "[rpc-hub-2] late output\n", VITEST_ENTRY)
    assert refused(r, "came before the end of the parts' output"), r.stdout
