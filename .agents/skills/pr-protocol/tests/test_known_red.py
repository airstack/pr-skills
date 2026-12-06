"""known-red.py (#63): a red gate lands as a known red only when every failed test in its log is a named entry."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "known-red.py"

VITEST_NAME = "an approve over many rows > picks 102 inboxes"
VITEST_RED = f"""[rpc-hub-3]  RUN  v4.1.12 /w/services/rpc-hub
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
VITEST_ENTRY = f"services/rpc-hub/src/approvals/kind.int.test.ts::{VITEST_NAME}::expected 308 to be less than or equal to 306"

PYTEST_RED = """============================= test session starts ==============================
F.F..
=========================== short test summary info ============================
FAILED tests/test_a.py::TestX::test_one - AssertionError: assert 1 == 2
FAILED tests/test_b.py::test_two - KeyError: 'k'
========================= 2 failed, 3 passed in 0.12s ==========================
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


def test_a_vitest_red_that_is_only_the_known_test_is_accepted(tmp_path):
    # The entry's path is from the repo root; the log's is from the package. Shards interleave in one log.
    r = run(tmp_path, VITEST_RED, VITEST_ENTRY)
    assert r.returncode == 0, r.stdout
    assert f"KNOWN-RED|accepted|{VITEST_ENTRY}" in r.stdout.splitlines()
    assert last(r).startswith("RESULT: OK")


def test_a_name_or_file_that_only_ends_the_same_is_another_test(tmp_path):
    # Review of #66, item 5: the last part of the chain, or a short path, can name another suite's test.
    for entry in ("services/rpc-hub/src/approvals/kind.int.test.ts::picks 102 inboxes::expected 308 to be",
                  f"kind.int.test.ts::{VITEST_NAME}::expected 308 to be",
                  f"services/other/src/approvals/kind.int.test.ts::{VITEST_NAME}::expected 308 to be"):
        r = run(tmp_path, VITEST_RED, entry)
        assert r.returncode == 1 and "match no known-red entry" in last(r), (entry, r.stdout)


def test_a_failure_text_shorter_than_ten_characters_is_instrument(tmp_path):
    r = run(tmp_path, VITEST_RED, f"services/rpc-hub/src/approvals/kind.int.test.ts::{VITEST_NAME}::expected")
    assert r.returncode == 2 and "at least 10 characters" in last(r)


def test_another_failure_text_is_refused(tmp_path):
    entry = "src/approvals/kind.int.test.ts::picks 102 inboxes::expected 1 to be 2"
    r = run(tmp_path, VITEST_RED, entry)
    assert r.returncode == 1, r.stdout
    assert "KNOWN-RED|unmatched|/w/services/rpc-hub/src/approvals/kind.int.test.ts::" in r.stdout
    assert last(r).startswith("RESULT: REFUSED") and "match no known-red entry" in last(r)


def test_a_pytest_red_needs_an_entry_for_every_failed_test(tmp_path):
    assert run(tmp_path, PYTEST_RED, PYTEST_A, PYTEST_B).returncode == 0
    r = run(tmp_path, PYTEST_RED, PYTEST_A)
    assert r.returncode == 1 and "KNOWN-RED|unmatched|tests/test_b.py::test_two|KeyError: 'k'" in r.stdout


def test_an_entry_that_did_not_fail_is_named_not_seen(tmp_path):
    other = "tests/test_c.py::test_three::boom: no such row"
    r = run(tmp_path, PYTEST_RED, PYTEST_A, PYTEST_B, other)
    assert r.returncode == 0 and f"KNOWN-RED|not-seen|{other}" in r.stdout


def test_a_count_that_does_not_match_the_failures_read_is_refused(tmp_path):
    # The summary counts 3, and only 2 FAILED lines were printed: a failure the check cannot see.
    log = PYTEST_RED.replace("2 failed, 3 passed", "3 failed, 2 passed")
    r = run(tmp_path, log, PYTEST_A, PYTEST_B)
    assert r.returncode == 1 and "counts 3 failed test(s), and 2 were read" in last(r)


def test_a_red_with_no_test_summary_is_refused(tmp_path):
    # A build or lint red prints no test summary: the check cannot read it as a known red.
    r = run(tmp_path, "error TS2322: Type 'string' is not assignable\nRESULT: FAILED — 1 gate red\n", PYTEST_A)
    assert r.returncode == 1 and "no test summary" in last(r)


def test_a_suite_that_failed_to_load_is_refused(tmp_path):
    log = VITEST_RED + " ⎯⎯⎯ Failed Suites 1 ⎯⎯⎯\n FAIL  src/x.test.ts [ src/x.test.ts ]\nError: Cannot find module\n"
    r = run(tmp_path, log, VITEST_ENTRY)
    assert r.returncode == 1 and "failed to load" in last(r)


def test_a_pytest_error_is_refused(tmp_path):
    log = PYTEST_RED.replace("2 failed, 3 passed", "2 failed, 3 passed, 1 error")
    r = run(tmp_path, log + "ERROR tests/test_c.py - ImportError\n", PYTEST_A, PYTEST_B)
    assert r.returncode == 1 and "error" in last(r)


def test_a_bad_entry_or_log_is_instrument(tmp_path):
    for entry in ("tests/test_a.py::test_one", "::test_one::text", "tests/test_a.py::test_one::  "):
        r = run(tmp_path, PYTEST_RED, entry)
        assert r.returncode == 2 and last(r).startswith("RESULT: INSTRUMENT"), (entry, r.stdout)
    r = subprocess.run([sys.executable, str(SCRIPT), "--log", str(tmp_path / "none"), "--entry", PYTEST_A],
                       capture_output=True, text=True)  # fmt: skip
    assert r.returncode == 2 and "cannot read the gate log" in r.stdout


def test_a_shard_with_no_summary_is_refused(tmp_path):
    # Review of #66, item 2, input B: one shard holds the known red, another died before its summary.
    r = run(tmp_path, VITEST_RED + "[rpc-hub-4] Error: worker exited unexpectedly\n", VITEST_ENTRY)
    assert r.returncode == 1 and "stream [rpc-hub-4]: an error and no test run" in last(r), r.stdout


def test_a_run_killed_before_its_summary_is_refused(tmp_path):
    # A second run in the shard starts and never prints its summary: a killed worker.
    r = run(tmp_path, VITEST_RED + "[rpc-hub-3]  RUN  v4.1.12 /w/services/approval\n[rpc-hub-3]  ✓ src/a.test.ts\n",
            VITEST_ENTRY)
    assert r.returncode == 1 and "a test run ended with no summary" in last(r), r.stdout


def test_a_vitest_unhandled_error_is_refused(tmp_path):
    # Review of #66, item 3.
    for extra in ("[rpc-hub-3] ⎯⎯⎯⎯ Unhandled Errors ⎯⎯⎯⎯\n", "[rpc-hub-3] Vitest caught 1 unhandled error during the test run.\n",
                  "[rpc-hub-3]       Errors  1 error\n"):
        r = run(tmp_path, VITEST_RED + extra, VITEST_ENTRY)
        assert r.returncode == 1 and "unhandled error" in last(r), (extra, r.stdout)
    # A passing test's name that says "unhandled error" is no error.
    log = VITEST_RED.replace("✓ |shared| src/webhooks/push", "✓ logs an unhandled error once; src/webhooks/push")
    assert run(tmp_path, log, VITEST_ENTRY).returncode == 0


def test_a_summary_must_count_the_failures_of_its_own_run(tmp_path):
    # Two runs in one shard: the first's count is short by one, the second's long by one. The totals agree.
    two = VITEST_RED.replace("Tests  1 failed | 3928", "Tests  0 failed | 3929") + (
        "[rpc-hub-3]  RUN  v4.1.12 /w/services/approval\n[rpc-hub-3]       Tests  1 failed | 3 passed (4)\n")
    r = run(tmp_path, two, VITEST_ENTRY)
    assert r.returncode == 1 and "were read in its run" in last(r), r.stdout


def test_pytest_q_and_rootdir_are_read(tmp_path):
    log = ("rootdir: /w/svc, configfile: pyproject.toml\nFAILED tests/test_a.py::TestX::test_one - AssertionError: assert 1 == 2\n"
           "1 failed, 3 passed in 0.12s\n")
    assert run(tmp_path, log, "svc/tests/test_a.py::TestX::test_one::assert 1 == 2").returncode == 0
    assert run(tmp_path, log, "other/tests/test_a.py::TestX::test_one::assert 1 == 2").returncode == 1


def test_a_wrappers_recap_after_the_runs_is_not_counted_twice(tmp_path):
    # The test-broker repeats the vitest summary and the FAIL line, untagged, after the shards end.
    recap = (f"vitest: Tests 1 failed | 3928 passed (3929)\n      Tests  1 failed | 3928 passed (3929)\n"
             f" FAIL  src/approvals/kind.int.test.ts > {VITEST_NAME}\n")
    assert run(tmp_path, VITEST_RED + recap, VITEST_ENTRY).returncode == 0


def test_a_recap_that_names_a_failure_no_run_read_is_refused(tmp_path):
    # Second review of #66, item 8: after the run, a block with no RUN line names another failure.
    extra = ("[rpc-hub-3] ⎯⎯⎯ Failed Tests 1 ⎯⎯⎯\n[rpc-hub-3]  FAIL  src/z.unit.test.ts > other\n"
             "[rpc-hub-3] AssertionError: boom\n[rpc-hub-3]       Tests  1 failed (1)\n")
    r = run(tmp_path, VITEST_RED + extra, VITEST_ENTRY)
    assert r.returncode == 1 and "never read in one: src/z.unit.test.ts > other" in r.stdout, r.stdout
    # A recap that counts more failures than the runs read.
    r = run(tmp_path, VITEST_RED + "      Tests  2 failed | 3927 passed (3929)\n", VITEST_ENTRY)
    assert r.returncode == 1 and "outside every run counts 2" in last(r), r.stdout


def test_a_pytest_q_run_killed_before_its_summary_is_refused(tmp_path):
    # Second review of #66, item 9: the second -q run prints progress, then dies.
    log = ("FAILED tests/test_a.py::TestX::test_one - AssertionError: assert 1 == 2\n1 failed, 3 passed in 0.12s\n"
           "..F\n")
    r = run(tmp_path, log, PYTEST_A)
    assert r.returncode == 1 and "a test run ended with no summary" in last(r), r.stdout
    r = run(tmp_path, log + "Killed\n", PYTEST_A)
    assert r.returncode == 1 and "Killed" in r.stdout, r.stdout


def test_a_tagged_console_line_with_no_run_is_not_a_shard(tmp_path):
    # Second review of #66, item 10: `[svc] warn …` is console output, not a shard that died.
    assert run(tmp_path, VITEST_RED + "[svc] warn slow request 1200ms\n", VITEST_ENTRY).returncode == 0


def test_a_shard_that_timed_out_before_its_run_is_refused(tmp_path):
    # Third review of #66, item A: the shard's own lines show no error; the runner names the timeout, untagged.
    extra = "[s2] provisioning shard 2 of 2\n[s2] pnpm install done\nshard s2 timed out after 1800s\n"
    r = run(tmp_path, VITEST_RED + extra, VITEST_ENTRY)
    assert r.returncode == 1 and "a run was stopped: shard s2 timed out" in last(r), r.stdout
    # The same shard with its own timeout line is a stream with no run that shows an error.
    r = run(tmp_path, VITEST_RED + "[s2] provisioning shard 2 of 2\n[s2] timed out after 1800s\n", VITEST_ENTRY)
    assert r.returncode == 1 and "stream [s2]: an error and no test run" in last(r), r.stdout


def test_a_recap_of_a_tests_own_timeout_text_is_no_stopped_run(tmp_path):
    # The test-broker's recap repeats a failure's text, untagged: `Error: Test timed out in 5000ms.`
    assert run(tmp_path, VITEST_RED + "Error: Test timed out in 5000ms.\n", VITEST_ENTRY).returncode == 0


def test_a_vitest_run_with_no_test_files_ends_at_that_line(tmp_path):
    none0 = "[rpc-hub-2]  RUN  v4.1.12 /w/services/empty\n[rpc-hub-2] No test files found, exiting with code 0\n"
    assert run(tmp_path, VITEST_RED + none0, VITEST_ENTRY).returncode == 0
    r = run(tmp_path, VITEST_RED + none0.replace("code 0", "code 1"), VITEST_ENTRY)
    assert r.returncode == 1 and "found no test files and exited 1" in last(r), r.stdout
