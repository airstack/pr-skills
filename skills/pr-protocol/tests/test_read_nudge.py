# ruff: noqa: F811 — the `env` fixture comes from test_aos_seats, and tests take it by name
"""The read nudge (#148): the seat hook counts single read-only batches and nudges once per gap."""

from __future__ import annotations

import json
import sys
from datetime import datetime, timedelta, timezone

import pytest

from test_aos_seats import SCRIPTS, env, hook, notice, record, seat, set_compaction  # noqa: F401

sys.path.insert(0, str(SCRIPTS))
import aos_env  # noqa: E402
import aos_hook  # noqa: E402
import aos_models  # noqa: E402

TEXT = f"Batch independent reads in one call: `{aos_env.launcher()} read-files a.ts:10-80 b.ts`, or parallel tool calls."


def call(tool: str, **inp) -> dict:
    return {"tool_name": tool, "tool_input": inp}


def batch(env: dict, base: dict, *calls: dict, **env_over) -> str:
    out = hook("tool-batch", {**base, "tool_calls": list(calls)}, **env_over)
    assert out.returncode == 0, out.stderr
    return notice(out)


def ago(minutes: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def test_three_single_reads_nudge_once_then_the_gap_holds(env):
    base = seat(env, 10)
    assert record(env)["readNudge"]["after"] == 3
    assert batch(env, base, call("Read", file_path="a")) == ""
    assert batch(env, base, call("Grep", pattern="x")) == ""
    assert batch(env, base, call("Bash", command="sed -n 1,20p b.py")) == TEXT
    for _ in range(3):  # three more: inside the gap, no second nudge
        assert batch(env, base, call("Read", file_path="c")) == ""
    rec = json.loads((env["seats"] / "s1.json").read_text())
    rec["lastNudge"] = ago(21)
    (env["seats"] / "s1.json").write_text(json.dumps(rec))
    assert batch(env, base, call("Read", file_path="d")) == TEXT  # the run went on; the gap passed


def test_a_parallel_batch_or_another_call_resets_the_run(env):
    base = seat(env, 10)
    batch(env, base, call("Read", file_path="a"))
    batch(env, base, call("Read", file_path="b"))
    assert batch(env, base, call("Read", file_path="c"), call("Read", file_path="d")) == ""  # parallel: the fix
    assert record(env)["readRun"] == 0
    batch(env, base, call("Read", file_path="e"))
    batch(env, base, call("Edit", file_path="e"))
    assert record(env)["readRun"] == 0


@pytest.mark.parametrize("cmd,read", [("cat f 2>/dev/null", True), ("grep x f 2>&1", True), ("cd d && cat f", True),
                                      ("type f >nul", True), ("cat f > g", False), ("grep x f | tee out", False),
                                      ("echo x && cat f", False), ("pytest -q", False), ("git diff HEAD", True),
                                      ("Get-Content f", True)])  # fmt: skip
def test_which_shell_commands_are_reads(cmd, read):
    cfg = aos_models.BUILTIN_NUDGES["read-batch"]
    assert aos_hook.is_read({"kind": "shell", "command": cmd}, cfg) is read


def test_off_or_null_gives_no_nudge(env):
    for setting in ({"off": True}, None):
        cfg = env["repo"] / ".aos-pr-skills" / "config" / "config.json"
        cfg.write_text(json.dumps({"schema": 1, "roles": {}, "nudges": {"read-batch": setting}}))
        base = seat(env, 10)
        assert record(env)["readNudge"] is None
        assert all(batch(env, base, call("Read", file_path=str(i))) == "" for i in range(4))


def test_a_repo_entry_changes_after_and_text(env):
    cfg = env["repo"] / ".aos-pr-skills" / "config" / "config.json"
    cfg.write_text(json.dumps({"schema": 1, "roles": {}, "nudges": {"read-batch": {"after": 2, "text": "Batch."}}}))
    base = seat(env, 10)
    batch(env, base, call("Read", file_path="a"))
    assert batch(env, base, call("Read", file_path="b")) == "Batch."


def test_the_nudge_needs_no_t3(env):
    base = seat(env, 10)  # registered under T3
    out = [batch(env, base, call("Read", file_path=str(i)), T3CODE_THREAD_ID=None) for i in range(3)]
    assert out[-1] == TEXT


def test_a_tool_event_never_nudges(env):
    base = seat(env, 10)
    for i in range(4):
        assert notice(hook("tool", {**base, "tool_name": "Read", "tool_input": {"file_path": str(i)}})) == ""
    assert "readRun" not in record(env)


def test_a_session_with_no_record_is_not_counted(env):
    out = hook("tool-batch", {"session_id": "none1", "tool_calls": [call("Read", file_path="a")]})
    assert (out.returncode, out.stdout) == (0, "") and not (env["seats"] / "none1.json").exists()


def test_lint_checks_the_nudges():
    errs = aos_models.lint_policy({"roles": {}, "nudges": {"read-batch": {"after": -1, "reads": {"kinds": ["x"]}}}})
    assert "nudges.read-batch: after must be a number, 0 or more" in errs
    assert any(e.startswith("nudges.read-batch: reads.kinds") for e in errs)
    assert aos_models.lint_policy({"roles": {}, "nudges": {"read-batch": None}}) == []


def test_the_digest_counts_read_chains():
    sys.path.insert(0, str(SCRIPTS.parents[1] / "pr-session-analyze" / "scripts"))
    import analyze_fleet

    r, edit, two = [("Read", "")], [("Edit", "")], [("Read", ""), ("Read", "")]
    turns = [r, r, r, r, edit, r, r, two, [("Bash", "cat f")], [("Bash", "cat f 2>/dev/null")], [("Grep", "")], []]
    # The first four single reads are a chain (4); the next two are too short; the last three are a chain (3).
    assert analyze_fleet.read_chain(turns) == [7, 12]
