"""known-red.py (#63): a red gate lands as a known red only when every failed test in its log is a named entry."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "known-red.py"

VITEST_NAME = "an approve over many rows > picks 102 inboxes"
VITEST_RED = f"""[rpc-hub-3]  RUN  v4.1.12 /w/services/rpc-hub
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
PYTEST_B = "tests/test_b.py::test_two::KeyError"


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


def test_the_vitest_name_can_be_the_last_part_of_the_chain(tmp_path):
    entry = "src/approvals/kind.int.test.ts::picks 102 inboxes::expected 308"
    assert run(tmp_path, VITEST_RED, entry).returncode == 0


def test_another_failure_text_is_refused(tmp_path):
    entry = "src/approvals/kind.int.test.ts::picks 102 inboxes::expected 1 to be 2"
    r = run(tmp_path, VITEST_RED, entry)
    assert r.returncode == 1, r.stdout
    assert "KNOWN-RED|unmatched|src/approvals/kind.int.test.ts::" in r.stdout
    assert last(r).startswith("RESULT: REFUSED") and "match no known-red entry" in last(r)


def test_a_pytest_red_needs_an_entry_for_every_failed_test(tmp_path):
    assert run(tmp_path, PYTEST_RED, PYTEST_A, PYTEST_B).returncode == 0
    r = run(tmp_path, PYTEST_RED, PYTEST_A)
    assert r.returncode == 1 and "KNOWN-RED|unmatched|tests/test_b.py::test_two|KeyError: 'k'" in r.stdout


def test_an_entry_that_did_not_fail_is_named_not_seen(tmp_path):
    other = "tests/test_c.py::test_three::boom"
    r = run(tmp_path, PYTEST_RED, PYTEST_A, PYTEST_B, other)
    assert r.returncode == 0 and f"KNOWN-RED|not-seen|{other}" in r.stdout


def test_a_count_that_does_not_match_the_failures_read_is_refused(tmp_path):
    # The summary counts 3, and only 2 FAILED lines were printed: a failure the check cannot see.
    log = PYTEST_RED.replace("2 failed, 3 passed", "3 failed, 2 passed")
    r = run(tmp_path, log, PYTEST_A, PYTEST_B)
    assert r.returncode == 1 and "count 3 failed test(s), and 2 were read" in last(r)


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
