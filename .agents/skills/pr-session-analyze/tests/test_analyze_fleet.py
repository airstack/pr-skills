"""analyze_fleet.py: finds a repo's transcripts across checkouts and counts each message once."""

from __future__ import annotations

import json
import os
import subprocess

import pytest
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "analyze_fleet.py"


def _write(path: Path, entries: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")


def _turn(mid: str, ts: str, skill: str | None = None, tool: dict | None = None, **usage: int) -> dict:
    u = {"input_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0, "output_tokens": 0} | usage
    e = {"type": "assistant", "timestamp": ts, "promptCacheRequested": "5m",
         "message": {"id": mid, "model": "claude-x", "usage": u, "content": [tool or {"type": "text", "text": "."}]}}
    if skill:
        e["attributionSkill"] = skill
    return e


# The fixtures' T3 trees sit under /home/u/.t3; T3 trees count only when T3 is on (aos_runtime.py, #89).
T3_ON = {"AOS_T3": "1", "T3CODE_HOME": "/home/u/.t3", "AOS_RUNTIME": "claude"}


def _run(repo: Path, projects: Path) -> subprocess.CompletedProcess:
    env = {**os.environ, "CLAUDE_PROJECTS_DIR": str(projects), **T3_ON}
    return subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), "--since", "2026-11-18T00:00Z",
                           "--until", "2026-11-19T00:00Z", "--jobs", "1"], env=env, capture_output=True, text=True)  # fmt: skip


def _repo(tmp_path: Path) -> tuple[Path, Path, str]:
    repo = tmp_path / "work" / "myrepo"
    repo.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo, tmp_path / "projects", str(repo.resolve()).replace("/", "-").replace(".", "-")


def test_digest_spans_worktrees_dedupes_usage_and_flags_a_cache_rebuild(tmp_path: Path):
    repo, projects, own = _repo(tmp_path)
    bash = {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "cd x && sed -n 1,9p docs/A.md"}}
    grep = {"type": "tool_use", "id": "b2", "name": "Bash", "input": {"command": "grep -n nothing docs/A.md"}}
    _write(projects / own / "s1.jsonl", [
        {"type": "custom-title", "customTitle": "PR Coordinator: Lane: Dev"},
        _turn("m1", "2026-11-18T01:00:00Z", "pr-coordinator", bash, output_tokens=10, cache_read_input_tokens=90),
        _turn("m1", "2026-11-18T01:00:00Z", "pr-coordinator", output_tokens=10, cache_read_input_tokens=90),
        {"type": "user", "timestamp": "2026-11-18T01:00:05Z", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "b1", "is_error": True, "content": "Exit code 2\nsed: no such file"}]}},
        _turn("m2", "2026-11-18T01:20:00Z", "pr-coordinator", grep, output_tokens=5, cache_creation_input_tokens=40_000),
        {"type": "user", "timestamp": "2026-11-18T01:20:01Z", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "b2", "is_error": True, "content": "Exit code 1"}]}},
        _turn("m3", "2026-11-19T00:00:00Z", "pr-coordinator", output_tokens=500),  # the window's end is not in it
    ])  # fmt: skip
    _write(projects / (own + "--claude-worktrees-x") / "s2.jsonl", [_turn("m9", "2026-11-18T02:00:00Z", output_tokens=1)])
    _write(projects / "-home-u--t3-worktrees-myrepo-abc" / "s4.jsonl", [_turn("m7", "2026-11-18T02:00:00Z", output_tokens=2)])
    _write(projects / "-elsewhere" / "s3.jsonl", [_turn("m8", "2026-11-18T02:00:00Z", output_tokens=999)])
    r = _run(repo, projects)
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert "Sessions: 3," in out and "output 18" in out, out
    assert "| pr-coordinator | 1 |" in out
    assert "Cache rebuilds (a write of 30k+ after a gap past the TTL): 1," in out
    assert "## Failing tool calls (1;" in out and "| Bash | sed | 2 | 1 | sed: no such file |" in out, out
    assert "| x/docs/A.md | 1 | 1 |" in out


def test_a_parent_idle_in_the_window_keeps_its_in_window_subagent(tmp_path: Path):
    repo, projects, own = _repo(tmp_path)
    parent = projects / own / "s1.jsonl"
    _write(parent, [_turn("m1", "2026-11-17T20:00:00Z", output_tokens=100)])
    sub = parent.with_suffix("") / "subagents" / "agent-a1.jsonl"
    _write(sub, [_turn("m2", "2026-11-18T03:00:00Z", output_tokens=7)])
    sub.with_suffix(".meta.json").write_text(json.dumps({"agentType": "general-purpose", "description": "round 1"}))
    old = datetime(2026, 11, 17, 20, tzinfo=timezone.utc).timestamp()
    os.utime(parent, (old, old))
    os.utime(sub, (old + 7 * 3600,) * 2)
    r = _run(repo, projects)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "output 7" in r.stdout and "| sub:pr-review-subagent | 1 |" in r.stdout, r.stdout


def _load(mid: str, ts: str, skill: str, **usage: int) -> dict:
    return _turn(mid, ts, skill, {"type": "tool_use", "id": f"k-{mid}", "name": "Skill", "input": {"skill": skill}},
                 **usage)  # fmt: skip


def test_by_role_pins_one_role_per_transcript_and_a_subagent_takes_its_parents(tmp_path: Path):
    # #98: a director that loaded pr-director before the window, then runs pr-session-report in it, stays a director.
    repo, projects, own = _repo(tmp_path)
    _write(projects / own / "d.jsonl", [_load("d1", "2026-11-17T20:00:00Z", "pr-director", output_tokens=1)] + [
        _load("d2", "2026-11-18T01:00:00Z", "pr-session-report", output_tokens=1),
        *[_turn(f"d{n}", f"2026-11-18T02:{n:02d}:00Z", "pr-session-report", output_tokens=1) for n in range(3, 30)]])
    # A review owner's subagent with no skill and a description no rule knows is review work.
    owner = projects / own / "r.jsonl"
    _write(owner, [_load("r1", "2026-11-18T01:00:00Z", "pr-review-owner", output_tokens=1)])
    sub = owner.with_suffix("") / "subagents" / "agent-a1.jsonl"
    _write(sub, [_turn("r2", "2026-11-18T01:05:00Z", "pr-review-owner", output_tokens=3)])
    sub.with_suffix(".meta.json").write_text(json.dumps({"agentType": "general-purpose", "description": "Map callers"}))
    # One with no .meta.json is still a subagent: its parent's role, not a top-level guess from its title.
    _write(sub.with_name("agent-a2.jsonl"), [{"type": "custom-title", "customTitle": "m12"},
                                             _turn("r3", "2026-11-18T01:06:00Z", output_tokens=2)])  # fmt: skip
    r = _run(repo, projects)
    assert r.returncode == 0, r.stderr
    by_role = r.stdout.split("## By role", 1)[1].split("\n## ", 1)[0]
    assert "| pr-director | 1 |" in by_role and "pr-session-report" not in by_role, by_role
    assert "| sub:pr-review-owner | 2 |" in by_role, by_role


def _whole():
    import importlib.util

    sys.path.insert(0, str(SCRIPT.parent))
    spec = importlib.util.spec_from_file_location("analyze_fleet", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_whole_suites_counts_each_bare_heavy_run_and_nothing_quoted():
    af = _whole()
    heavy = ["make test", "make test-unit", "make test-e2e", "npm run test:all"]
    chained = "(make test-unit > /tmp/rt.log 2>&1; WORKERS=4 make  test-e2e > /tmp/g.log 2>&1)"
    assert af.whole_suites(chained, heavy) == ["make test-unit", "make test-e2e"]
    assert af.whole_suites("timeout 590 npm run test:all > /tmp/x.log 2>&1", heavy) == ["npm run test:all"]
    assert af.whole_suites("make test>/tmp/x.log", heavy) == ["make test"]
    for targeted in ("make test-unit tests/ops/x.py", 'make test-e2e "$T"/a.py', "make test-unit $F",
                     "pgrep -fa 'make test-unit|make test-e2e'", "cat > b.md <<'EOF'\nmake test\nEOF\n",
                     "make test-other", "make lint", "make test a_test.go", "make test spec.rb"):  # fmt: skip
        assert af.whole_suites(targeted, heavy) == [], targeted


def test_heavy_runs_come_from_the_key_and_an_empty_key_detects_none():
    # #93: the skills name no repo's test commands; AOS_HEAVY_RECIPES carries them, comma-separated.
    af = _whole()
    assert af.heavy_runs(None) == [] and af.heavy_runs("  ") == []
    assert af.heavy_runs("make test, npm  run test:all ,") == ["make test", "npm run test:all"]


def test_an_old_space_separated_heavy_value_warns_once(capsys):
    af = _whole()
    assert af.heavy_runs("test test-all") == ["test test-all"]
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1 and err[0].startswith("WARN|heavy|AOS_HEAVY_RECIPES='test test-all' has no comma"), err
    for quiet in ("make check,", "pytest", "a b, c"):
        af.heavy_runs(quiet)
        assert capsys.readouterr().err == "", quiet


def test_an_empty_heavy_list_detects_no_run_but_pytest():
    af = _whole()
    for cmd in ("just test", "pnpm test", "vitest run", "make test"):
        assert af.whole_suites(cmd, []) == [] and not af.is_test_run(cmd, []), cmd
    assert af.is_test_run("uv run pytest -q", [])
    assert af.is_test_run("cd x && make test 2>&1 | tail", ["make test"])
    assert not af.is_test_run("make test-other", ["make test"])


def test_the_digest_counts_test_and_whole_suite_runs_from_aos_heavy_recipes(tmp_path: Path):
    repo, projects, own = _repo(tmp_path)
    cfg = tmp_path / "cfg.env"
    run = {"type": "tool_use", "id": "b1", "name": "Bash", "input": {"command": "make check-all > /tmp/x.log 2>&1"}}
    _write(projects / own / "s1.jsonl", [
        # #98: the launch prompt names the role; attributionSkill never does.
        {"type": "user", "timestamp": "2026-11-18T00:59:00Z", "message": {"content": "AOS_SKILL=pr-implementer"}},
        _turn("m1", "2026-11-18T01:00:00Z", "pr-implementer", run, output_tokens=1),
        {"type": "user", "timestamp": "2026-11-18T01:10:00Z", "message": {"content": [
            {"type": "tool_result", "tool_use_id": "b1", "content": "ok"}]}},
    ])  # fmt: skip

    def digest(value: str) -> str:
        cfg.write_text(f'AOS_HEAVY_RECIPES="{value}"\n')
        env = {**os.environ, "CLAUDE_PROJECTS_DIR": str(projects), "AOS_PR_SKILLS_ENV": str(cfg), "AOS_RUNTIME": "claude"}
        r = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), "--since", "2026-11-18T00:00Z",
                            "--until", "2026-11-19T00:00Z", "--jobs", "1"], env=env, capture_output=True, text=True)  # fmt: skip
        assert r.returncode == 0, r.stderr
        return r.stdout

    on = digest("make check-all,")
    assert "Test runs: 1," in on and "| make check-all | 1 | pr-implementer 1 |" in on, on
    off = digest("")
    assert "Test runs: 0," in off and "Whole-suite runs" not in off, off


def test_the_digest_lists_sessions_with_no_role_skill_that_ran_a_whole_suite(tmp_path: Path):
    # #77: a seat with no role skill misses the test economy. The table names each one that ran a whole suite.
    repo, projects, own = _repo(tmp_path)
    cfg = tmp_path / "cfg.env"
    cfg.write_text('AOS_HEAVY_RECIPES="make check-all,"\n')

    def session(name: str, head: list[dict], suites: int, out: int) -> None:
        entries = list(head)
        for n in range(suites):
            run = {"type": "tool_use", "id": f"{name}{n}", "name": "Bash", "input": {"command": "make check-all"}}
            entries += [_turn(f"{name}m{n}", f"2026-11-18T01:0{n}:00Z", None, run, output_tokens=out),
                        {"type": "user", "timestamp": f"2026-11-18T01:0{n}:30Z", "message": {"content": [
                            {"type": "tool_result", "tool_use_id": f"{name}{n}", "content": "ok"}]}}]  # fmt: skip
        entries.append(_turn(f"{name}end", "2026-11-18T02:00:00Z", None, output_tokens=out))
        _write(projects / own / f"{name}.jsonl", entries)

    # A seat that loaded its role skill: not listed.
    session("seat-ok", [_load("k1", "2026-11-18T00:30:00Z", "pr-implementer")], 1, 1)
    # No skill, no role in its prompt or title: role other, two runs.
    session("bare-one", [{"type": "custom-title", "customTitle": "scratch | notes"}], 2, 100)
    # Its brief names a role, but it never loaded the skill: still listed, with its pinned role.
    session("brief-two", [{"type": "user", "timestamp": "2026-11-18T00:59:00Z",
                           "message": {"content": "Use the pr-merger skill.\nMerge PR 5."}}], 1, 10)  # fmt: skip
    # No skill and no whole-suite run: not listed.
    session("idle-three", [], 0, 1)
    env = {**os.environ, "CLAUDE_PROJECTS_DIR": str(projects), "AOS_PR_SKILLS_ENV": str(cfg), "AOS_RUNTIME": "claude"}
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), "--since", "2026-11-18T00:00Z",
                        "--until", "2026-11-19T00:00Z", "--jobs", "1"], env=env, capture_output=True, text=True)  # fmt: skip
    assert r.returncode == 0, r.stderr
    out = r.stdout
    assert "| make check-all | 4 |" in out, out
    head = "Sessions with no role skill that ran a whole suite: 2, with 3 of the 4 whole-suite runs (role other: 2)."
    table = out.split(head, 1)[1].split("\n\n", 2)[1]
    assert table.splitlines() == [
        "| session | id | role | whole-suite runs | weighted |",
        "| :--- | :--- | :--- | ---: | ---: |",
        "| scratch / notes | bare-one | other | 2 | 1.5k |",
        "| - | brief-tw | pr-merger | 1 | 100 |",
    ], table


def test_with_no_skill_less_whole_suite_run_the_count_is_zero():
    af = _whole()
    recs = [{"role": "pr-implementer", "role_skill": "pr-implementer", "whole_suites": [("make t", 1)],
             "usage": {}, "title": "x", "session": "s"}]  # fmt: skip
    assert af.skillless_suites(recs, 1, {"output": 5}, 10) == [
        "", "Sessions with no role skill that ran a whole suite: 0, with 0 of the 1 whole-suite runs (role other: 0)."]


def _usage_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "remote", "add", "origin", "git@github.com:me/r.git"], check=True)
    return repo


def _usage_section(tmp_path: Path, reply, recs: list[dict] = (), check_argv: bool = False) -> list[str]:
    """run_usage.section() over 2026-11-18 with a fake AOS_TEST_USAGE_CMD that prints `reply`."""
    sys.path.insert(0, str(SCRIPT.parent))
    import run_usage
    from datetime import datetime, timezone

    tool = tmp_path / "usage-tool"
    guard = "[ \"$1 $2 $4 $5\" = '--json --days --repo me/r' ] || exit 9\n" if check_argv else ""
    tool.write_text(f"#!/bin/sh\n{guard}cat <<'J'\n{json.dumps(reply)}\nJ\n")
    tool.chmod(0o755)
    since, until = datetime(2026, 11, 18, tzinfo=timezone.utc), datetime(2026, 11, 19, tzinfo=timezone.utc)
    conf = {"AOS_TEST_USAGE_CMD": f"{tool} --json" if check_argv else str(tool)}
    return run_usage.section(conf, _usage_repo(tmp_path), since, until, list(recs), 10, _whole().table)


def _v2(wt: str = "/w/a") -> dict:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from usage_v2_fixture import sample

    return sample(wt)


def test_the_usage_section_reads_test_broker_usage_v2(tmp_path: Path):
    # #110: the AOS_TEST_USAGE_CMD contract is the subset of test-broker-usage/2 that run_usage.py reads.
    wt = str(tmp_path / "wt")
    recs = [{"cwd": wt + "/sub", "turns": 5, "role": "pr-implementer", "title": "impl #1", "description": "",
             "session": "s", "subagents": []},
            {"cwd": wt + "0", "turns": 50, "role": "other", "title": "a sibling tree", "description": "",
             "session": "t", "subagents": []}]  # fmt: skip
    out = "\n".join(_usage_section(tmp_path, _v2(wt), recs, check_argv=True))
    assert "## Test runs (AOS_TEST_USAGE_CMD)" in out, out
    # Runs by `where`, and by provider: a split run counts for each. Billed units stay per provider.
    assert ("Runs: 5 (remote 3, local 1, advised 1); by provider: boat 2, provider-b 2; failed 2; remote runner did "
            "not start (exit 3) 1; 50 CPU-min; 1.5 busy hours; billed: boat 3.0 planHour.") in out, out  # fmt: skip
    # Today: one line per provider from its machine day meters; a provider with none is skipped.
    assert "- boat: 3.2 planHour billed of a 4.0 target today; 2.6 h busy\n- provider-b: 5.1 h busy\n" in out, out
    assert "provider-c" not in out
    # Hosts come from shards[].host, once per run; a Boat shard with no host adds none.
    assert "Runs by host: host-1 2" in out, out
    assert "| e2e | part | 2 | remote 2 | 20 | 1.0 | boat 2.0 |" in out, out
    assert "| unit | part | 2 | remote 1, advised 1 | 20 | 0.5 | boat 1.0 |" in out, out
    # Local runs by whereReason, with the first whereMessage as the example, on one line.
    assert 'Ran on this machine, by reason: remoteNotStarted 1 ("the remote box did not start")' in out, out
    assert "steered" not in out  # an advised run is not a local one
    assert "sameTree 1" in out and "budget" not in out
    assert "| wt | 1 | pr-implementer: impl #1 |" in out


def test_the_usage_section_never_prints_an_account_details_or_the_machine_id(tmp_path: Path):
    # #110: account labels stay out of committed reports.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from usage_v2_fixture import SECRETS

    out = "\n".join(_usage_section(tmp_path, _v2()))
    assert "Runs: 5 (" in out, out
    for secret in SECRETS:
        assert secret not in out, secret


def test_unknown_fields_and_enum_values_pass_through(tmp_path: Path):
    # #110 (test-broker#60 rules 2 and 3): ignore unknown fields; every enum is open.
    reply = _v2()
    reply["newTopLevel"] = {"x": [1, 2]}
    reply["providers"].append({"id": "provider-d", "kind": "hourlyVps", "account": "acct-x", "billing": {"unit": "vpsHour"},
                               "meters": [{"metric": "billedUnits", "unit": "vpsHour", "scope": "machine",
                                           "window": {"size": "day", "rolling": None}, "used": 1.5, "policy": None,
                                           "newMeterField": True},
                                          {"metric": "carbon", "scope": "machine", "window": {"size": "week"},
                                           "used": 9}]})  # fmt: skip
    r = reply["runs"][1]
    r |= {"where": "cloud", "whereReason": "quotaOut", "newRunField": [None]}
    r["providers"] = [{"id": "provider-d", "busyHours": 0.5, "billedUnits": 0.75, "region": "r-1"}]
    r["shards"][0]["newShardField"] = 1
    reply["runs"][3]["whereReason"] = "brandNewReason"
    out = "\n".join(_usage_section(tmp_path, reply))
    assert "Runs: 5 (remote 2, local 1, advised 1, cloud 1); by provider: boat 2, provider-d 1, provider-b 1;" in out, out
    assert "billed: boat 3.0 planHour, provider-d 0.8 vpsHour." in out, out
    assert "- provider-d: 1.5 vpsHour billed today" in out and "carbon" not in out, out
    assert "brandNewReason 1" in out, out
    assert "acct-x" not in out


@pytest.mark.parametrize(("schema", "shown"), [
    (None, "null"), ("test-broker-usage/1", '"test-broker-usage/1"'), ("test-broker-usage/20", '"test-broker-usage/20"'),
    ("other-tool/2", '"other-tool/2"'),
])  # fmt: skip
def test_a_schema_other_than_v2_is_no_data_with_its_name(tmp_path: Path, schema, shown):
    # #110: no v1 fallback.
    reply = {k: v for k, v in _v2().items() if k != "schema"} | ({"schema": schema} if schema else {})
    out = _usage_section(tmp_path, reply)
    assert out[-1] == f"No data: AOS_TEST_USAGE_CMD printed schema {shown}; this digest reads test-broker-usage/2 only.", out


def test_a_later_minor_of_v2_is_read(tmp_path: Path):
    out = "\n".join(_usage_section(tmp_path, _v2() | {"schema": "test-broker-usage/2.1"}))
    assert "Runs: 5 (" in out, out


def test_with_no_usage_cmd_there_is_no_section(tmp_path: Path):
    sys.path.insert(0, str(SCRIPT.parent))
    import run_usage
    from datetime import datetime, timezone

    since, until = datetime(2026, 11, 18, tzinfo=timezone.utc), datetime(2026, 11, 19, tzinfo=timezone.utc)
    for conf in ({}, {"AOS_TEST_USAGE_CMD": " "}):  # tmp_path is no git repo: a run would fail, not return []
        assert run_usage.section(conf, tmp_path, since, until, [], 10, _whole().table) == []
    broken = run_usage.section({"AOS_TEST_USAGE_CMD": str(tmp_path / "missing")}, _usage_repo(tmp_path), since,
                               until, [], 10, _whole().table)  # fmt: skip
    assert broken[-1].startswith("No data: AOS_TEST_USAGE_CMD"), broken


V2 = {"schema": "test-broker-usage/2"}
RUN = {"startedAt": "2026-11-18T10:00:00Z"}


@pytest.mark.parametrize(("reply", "why"), [
    ([], "printed JSON that is not an object"),
    (V2 | {"runs": [1, {"where": "local"}]}, "printed a run that is not an object"),
    (V2 | {"runs": {"a": 1}}, "printed a run that is not an object"),
    (V2 | {"runs": [RUN | {"cpuMin": "lots"}]}, "printed a field of the wrong type"),
    (V2 | {"runs": [RUN | {"providers": [{"id": "p", "busyHours": "x"}]}]}, "printed a field of the wrong type"),
    (V2 | {"runs": [RUN | {"shards": ["host-1"]}]}, "printed a field of the wrong type"),
    (V2 | {"providers": [{"id": "p", "meters": ["m"]}]}, "printed a field of the wrong type"),
])  # fmt: skip
def test_a_bad_usage_reply_is_no_data_for_the_section_never_a_crash(tmp_path: Path, reply, why):
    out = _usage_section(tmp_path, reply)
    assert out[-1] == f"No data: AOS_TEST_USAGE_CMD {why}." or out[-1].startswith(f"No data: AOS_TEST_USAGE_CMD {why}"), out

def test_whole_suites_reads_a_quoted_path_a_variable_or_k_as_narrowed():
    af = _whole()
    heavy = ["make test-unit", "make test-e2e"]
    for cmd in ('make test-unit "tests/x.py::test_y"', 'make test-unit "$F"', "make test-unit -k name",
                'PYTEST_ADDOPTS="-k job" make test-unit', 'make test-unit "-k foo"', "make test-unit '-kfoo'",
                "make test-unit -kfoo", 'make test-unit "-x -k foo"'):  # fmt: skip
        assert af.whole_suites(cmd, heavy) == [], cmd
    assert af.whole_suites('make test-unit 2>&1 | grep -E "PASS|FAIL"', heavy) == ["make test-unit"]
    # A -k that belongs to another command narrows nothing.
    assert af.whole_suites("timeout -k 5 600 make test-unit", heavy) == ["make test-unit"]
    assert af.whole_suites("make test-e2e 2>&1 | sort -k 2", heavy) == ["make test-e2e"]
    assert af.whole_suites("timeout --signal=KILL 10m make test-e2e", heavy) == ["make test-e2e"]


def test_analyze_transcripts_counts_a_message_once(tmp_path: Path):
    sys.path.insert(0, str(SCRIPT.parent))
    import importlib.util
    from datetime import datetime, timezone

    spec = importlib.util.spec_from_file_location("analyze_transcripts", SCRIPT.parent / "analyze_transcripts.py")
    at = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(at)
    f = tmp_path / "s.jsonl"
    _write(f, [_turn("m1", "2026-11-18T01:00:00Z", output_tokens=10), _turn("m1", "2026-11-18T01:00:00Z", output_tokens=10)])
    totals = at.Totals()
    at.parse_transcript(f, datetime(2026, 11, 18, tzinfo=timezone.utc), datetime(2026, 11, 19, tzinfo=timezone.utc),
                        tool_bucket="b", totals=totals)  # fmt: skip
    assert totals.grand_total() == 10


def test_locate_finds_a_session_by_prefix_in_any_project_dir(tmp_path: Path, monkeypatch):
    import importlib

    monkeypatch.setenv("CLAUDE_PROJECTS_DIR", str(tmp_path))
    for d, sid in (("-a", "abcdef12-0000"), ("-b", "abc99999-1111")):
        (tmp_path / d).mkdir()
        (tmp_path / d / f"{sid}.jsonl").write_text("")
    sys.path.insert(0, str(SCRIPT.parent))
    import _lib

    lib = importlib.reload(_lib)
    assert lib.locate("abcdef", None) == (tmp_path / "-a", "abcdef12-0000")
    with pytest.raises(SystemExit, match="names 2 sessions"):
        lib.locate("abc", None)


def test_analyze_transcripts_reads_every_checkout_of_the_repo(tmp_path: Path):
    repo, projects, own = _repo(tmp_path)
    _write(projects / own / "s1.jsonl", [_turn("m1", "2026-11-18T01:00:00Z", output_tokens=3)])
    _write(projects / "-home-u--t3-worktrees-myrepo-abc" / "s2.jsonl", [_turn("m2", "2026-11-18T02:00:00Z", output_tokens=4)])
    _write(projects / "-elsewhere" / "s3.jsonl", [_turn("m3", "2026-11-18T02:00:00Z", output_tokens=999)])
    r = subprocess.run([sys.executable, str(SCRIPT.parent / "analyze_transcripts.py"), "--repo", str(repo),
                        "--since", "2026-11-18", "--until", "2026-11-18"], cwd=tmp_path,
                       env={**os.environ, "CLAUDE_PROJECTS_DIR": str(projects), **T3_ON}, capture_output=True, text=True)  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert "Sessions in range: 2" in r.stdout and "Total tokens (input + cache_read + cache_creation + output): 7" in r.stdout


def test_analyze_transcripts_outside_a_checkout_says_so(tmp_path: Path):
    r = subprocess.run([sys.executable, str(SCRIPT.parent / "analyze_transcripts.py"), "--repo", str(tmp_path)],
                       capture_output=True, text=True)  # fmt: skip
    assert r.returncode == 1 and "not inside a git checkout" in r.stderr and "Traceback" not in r.stderr


def test_seat_bars_counts_peaks_past_each_role_skills_compact_point_and_ttl_drift():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import analyze_fleet

    def rec(role: str, peak: int, ttl: dict, sub_ttl: dict | None = None) -> dict:
        return {"role": role, "peak_context": peak, "ttl": ttl,
                "subagents": [{"ttl": sub_ttl}] if sub_ttl else []}  # fmt: skip

    recs = [rec("pr-coordinator", 150_000, {"1h": 9}), rec("pr-coordinator", 250_000, {"1h": 9}),
            rec("pr-coordinator", 450_000, {"5m": 3, "1h": 1}, {"1h": 2}), rec("other", 900_000, {})]  # fmt: skip
    out = "\n".join(analyze_fleet.seat_bars(recs, {"main": "1h", "sub": "5m"}))
    # #115: the built-in compact point (no config.json here): 150k, max 1.2 x = 180k.
    assert "| pr-coordinator | 150.0k | 3 | 3 | 2 | 250.0k | 450.0k |" in out
    assert "other" not in out.split("Cache TTL")[0]
    assert "main=5m in 1 session(s), sub=1h in 1 session(s)." in out
    assert analyze_fleet.seat_bars([], {})[-1].endswith("(unset): none.")


def test_seat_bars_counts_compactions_by_who_started_them():
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import analyze_fleet

    recs = [{"role": "x", "peak_context": 1, "subagents": [], "compact_by": {"auto": 2, "manual": 3, "hook": 1}},
            {"role": "x", "peak_context": 1, "subagents": []}]  # fmt: skip
    out = "\n".join(analyze_fleet.seat_bars(recs, {}))
    assert "Compactions: 2 by the harness (its window), 2 by a seat or the director, 1 queued by the seat hook" in out


def test_the_transcript_reader_tells_a_hook_compaction_from_the_harnesss(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "pr-protocol" / "scripts"))
    import aos_transcripts as tx

    def boundary(trigger: str) -> dict:
        return {"type": "system", "subtype": "compact_boundary", "compactMetadata": {"trigger": trigger, "preTokens": 9}}

    cmd = "<command-name>/compact</command-name>\n<command-message>compact</command-message>\n<command-args>{}</command-args>"
    caveat = {"type": "user", "message": {"content": "<local-command-caveat>The command below was run directly</local-command-caveat>"}}
    summary = {"type": "user", "message": {"content": "This session is being continued from a previous conversation"}}

    def compaction(trigger: str, args: str | None) -> list[dict]:
        """In the order Claude Code writes them: the boundary, the summary, then the /compact command line."""
        out = [boundary(trigger), summary]
        return out + ([caveat, {"type": "user", "message": {"content": cmd.format(args)}}] if args is not None else [])

    lines = (compaction("manual", "aos-seat-hook: context 310k passed x's max 300k.")  # the hook's
             # a hook /compact that failed: its command line, but no boundary before it, so not a second one
             + [caveat, {"type": "user", "message": {"content": cmd.format("aos-seat-hook: context 312k passed x's max 300k.")}}]
             + compaction("manual", "")  # a seat's own /compact
             + compaction("auto", None)  # the harness, at its window: no command line
             # a hook /compact that never ran (the session ended first): no boundary before it, not counted
             + [{"type": "user", "message": {"content": cmd.format("aos-seat-hook: context 320k passed x's max 300k.")}}])  # fmt: skip
    t = tmp_path / "s.jsonl"
    t.write_text("".join(json.dumps(e) + "\n" for e in lines))
    assert dict(tx.read_stats(t).compact_by) == {"hook": 1, "manual": 2, "auto": 1}


def test_the_digest_names_a_read_in_an_aos_worktree_root_tree_by_its_repo_path(tmp_path: Path):
    # analyze_fleet.py hands the repo's AOS_WORKTREE_ROOT to the reader, so a tree under `trees/` reads as the repo.
    repo, projects, own = _repo(tmp_path)
    cfg = tmp_path / "cfg.env"
    cfg.write_text('AOS_WORKTREE_ROOT="trees"\n')
    read = {"type": "tool_use", "id": "r1", "name": "Read", "input": {"file_path": f"{repo.resolve()}/trees/x/docs/a.md"}}
    _write(projects / (own + "-trees-x") / "s1.jsonl", [_turn("m1", "2026-11-18T01:00:00Z", None, read, output_tokens=1)])
    env = {**os.environ, "CLAUDE_PROJECTS_DIR": str(projects), "AOS_PR_SKILLS_ENV": str(cfg), "AOS_RUNTIME": "claude"}
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), "--since", "2026-11-18T00:00Z",
                        "--until", "2026-11-19T00:00Z", "--jobs", "1"], env=env, capture_output=True, text=True)  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert "| docs/a.md | 1 | 1 |" in r.stdout, r.stdout


@pytest.mark.parametrize("harness", ["codex", "grok", "antigravity"])
def test_another_harness_gets_one_unsupported_line(tmp_path: Path, harness):
    # #89: the digest reads Claude Code transcripts only; another harness says so and exits 1.
    repo, projects, _ = _repo(tmp_path)
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), "--jobs", "1"],
                       env={**os.environ, "CLAUDE_PROJECTS_DIR": str(projects), "AOS_RUNTIME": harness},
                       capture_output=True, text=True)  # fmt: skip
    assert (r.returncode, r.stdout) == (1, f"ANALYZE|unsupported|{harness}\n")


# --- turn waste and deviations (#120, #125) -----------------------------------------------------------------------


def _user(ts: str, text: str) -> dict:
    return {"type": "user", "timestamp": ts, "message": {"content": [{"type": "text", "text": text}]}}


def _calls(mid: str, ts: str, tools: list[dict], ctx: int, model: str = "claude-x", effort: str = "") -> list[dict]:
    """One turn split over several entries with one message id, as Claude Code writes a turn with several calls."""
    out = []
    for t in tools or [None]:
        e = _turn(mid, ts, None, t, cache_read_input_tokens=ctx, output_tokens=10)
        e["message"]["model"] = model
        if effort:
            e["effort"] = effort
        out.append(e)
    return out


def _bash(i: str, cmd: str) -> dict:
    return {"type": "tool_use", "id": i, "name": "Bash", "input": {"command": cmd}}


def test_the_digest_counts_turn_waste_per_role_and_seat(tmp_path: Path):
    repo, projects, own = _repo(tmp_path)
    state = tmp_path / "state"
    send = {"type": "tool_use", "id": "s1", "name": "mcp__t3-code__t3_thread_send",
            "input": {"threadId": "t", "message": "Next: PR 5. A GO binds to its head.", "mode": "auto"}}  # fmt: skip
    _write(projects / own / "c1.jsonl", [
        {"type": "custom-title", "customTitle": "PR Coordinator: Lane: Dev"},
        _user("2026-11-18T01:00:00Z", "Owner: take PR 5."),  # a message
        *_calls("m1", "2026-11-18T01:00:10Z", [_bash("b1", "export AOS_AGENT=x; cat docs/A.md"),
                                               _bash("b2", "cat docs/A.md")], 10_000),
        *_calls("m2", "2026-11-18T01:00:20Z", [send], 50_000),
        _user("2026-11-18T01:10:00Z", "<task-notification> <task-id>a1b2</task-id> <status>completed</status>"),
        *_calls("m3", "2026-11-18T01:10:10Z", [], 160_000),  # no call: text only
        _user("2026-11-18T01:20:00Z", "This session is being continued from a previous conversation"),  # no wake
        _user("2026-11-18T01:30:00Z", '[T3 Code: the agent in T3 thread "x" sent this message, not the user.] ready'),
        *_calls("m4", "2026-11-18T01:30:10Z", [_bash("b3", "cat docs/A.md"), _bash("b4", "cat docs/B.md"),
                                               _bash("b5", "git status")], 200_000),
    ])  # fmt: skip
    seats_dir = state / "fleet" / "seats"
    seats_dir.mkdir(parents=True)
    (seats_dir / "c1.json").write_text(json.dumps({"compactAt": 40_000, "maxAt": 100_000, "role": "pr-coordinator"}))
    env_file = tmp_path / "fleet.env"
    env_file.write_text('AOS_DIGEST_STANDING_RULE="A GO binds to its head"\n')
    env = {**os.environ, "CLAUDE_PROJECTS_DIR": str(projects), "AOS_DIR": str(state), "AOS_PR_SKILLS_ENV": str(env_file),
           **T3_ON}  # fmt: skip
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), "--since", "2026-11-18T00:00Z",
                        "--until", "2026-11-19T00:00Z", "--jobs", "1"], env=env, capture_output=True, text=True)  # fmt: skip
    assert r.returncode == 0, r.stderr
    out = r.stdout
    # 4 turns: 0, 1, 2 and 3 calls; 3 wakes (a message, a child notice, a message); 4 turns over 3 wakes.
    assert "| pr-coordinator | 1 | 4 | 25% | 25% | 25% | 25% |" in out, out
    assert out.split("| pr-coordinator | 1 | 4 |", 1)[1].split("\n", 1)[0].endswith("| 1.3 |")
    # The seat's record: 40k/100k. Past 40k: 3 of 4 turns; past 100k: 2.
    row = next(ln for ln in out.splitlines() if ln.startswith("| pr-coordinator | 40.0k/100.0k |"))
    assert row.split(" | ")[2:5] == ["record 1", "75%", f"{(50_010 + 160_010 + 200_010) / 420_040:.0%}"], row
    # One send, with the standing rule; 1 of 5 shell commands starts with `export AOS_`; docs/A.md read 3 times: 1.
    row = next(ln for ln in out.splitlines() if ln.startswith("| pr-coordinator | 1 |") and "sent" not in ln
               and "%" in ln and "record" not in ln and ln.count("|") == 8)  # fmt: skip
    assert row.split(" | ")[3:7] == ["100%", "20%", "1", "25% |"], row  # 1 of 4 path reads repeats
    assert "Repeated reads, top paths: docs/A.md 1" in out
    assert "| pr-coordinator | 2 (1.5) | 1 (1.0) | 0 | 0 |" in out


def test_the_digest_lists_recorded_and_unrecorded_deviations(tmp_path: Path):
    repo, projects, own = _repo(tmp_path)
    state = tmp_path / "state"
    (state / "models").mkdir(parents=True)
    log = [
        {"at": "2026-11-18T01:00:00Z", "role": "implementer", "pr": "7", "lane": "dev", "seat": "c1[pr-coordinator|o:h]@m",
         "lines": ["PICK|t3|kind=seat|instance=a|model=claude-sonnet-5-5|opt.effort=medium"], "kind": "deviation",
         "default": "claude-opus-5-5:medium", "used": "claude-sonnet-5-5:medium", "source": "owner-relayed",
         "from": "d1[pr-director|o:h]@m", "why": "owner: sonnet today", "for": "dispatch", "scope": "lane"},
        {"at": "2026-11-18T02:00:00Z", "role": "merger", "pr": "-", "lane": "dev", "seat": "c1[pr-coordinator|o:h]@m",
         "lines": ["PICK|t3|kind=seat|instance=a|model=claude-opus-5-5|opt.effort=medium"], "kind": "policy"},
    ]  # fmt: skip
    (state / "models" / "picks.jsonl").write_text("".join(json.dumps(x) + "\n" for x in log))
    def skill(name: str) -> dict:
        return {"type": "tool_use", "id": name, "name": "Skill", "input": {"skill": name}}

    _write(projects / own / "i7.jsonl", [*_calls("k0", "2026-11-18T01:05:00Z", [skill("pr-implementer")], 1000,
                                                 "claude-sonnet-5-5", "medium")])  # fmt: skip
    _write(projects / own / "m1.jsonl", [*_calls("g0", "2026-11-18T02:01:00Z", [skill("pr-merger")], 1000,
                                                 "claude-haiku-5-5", "low")])  # fmt: skip
    env = {**os.environ, "CLAUDE_PROJECTS_DIR": str(projects), "AOS_DIR": str(state), **T3_ON}
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), "--since", "2026-11-18T00:00Z",
                        "--until", "2026-11-19T00:00Z", "--jobs", "1"], env=env, capture_output=True, text=True)  # fmt: skip
    assert r.returncode == 0, r.stderr
    dev = r.stdout.split("## Deviations (#125)", 1)[1].split("\n## ", 1)[0]
    assert "Recorded: 1 (" in dev and ("| implementer | 7 | claude-opus-5-5:medium → claude-sonnet-5-5:medium | "
                                       "owner-relayed from d1[pr-director/o:h]@m | owner: sonnet today | 1.0k |") in dev
    # The merger ran on another model and effort than its policy pick printed, and nothing recorded it.
    assert "Unrecorded: 1 (" in dev and "| pr-merger | - | claude-opus-5-5:medium | claude-haiku-5-5:low | m1 |" in dev


def _review_reads(tmp_path: Path, efforts: list[str], picks: list[tuple[str, str]],
                  extra: list[str] | None = None) -> str:  # fmt: skip
    """Picks for one PR (role, effort), then one review read per entry of `efforts`; returns the Deviations section."""
    repo, projects, own = _repo(tmp_path)
    state = tmp_path / "state"
    (state / "models").mkdir(parents=True)
    log = [{"at": f"2026-11-18T01:00:0{i}Z", "role": role, "pr": "9", "lane": "dev", "seat": "r1[pr-review-owner|o:h]@m",
            "lines": [f"PICK|t3|kind=read|instance=a|model=claude-opus-5-5|opt.effort={effort}"], "kind": "policy"}
           for i, (role, effort) in enumerate(picks)]  # fmt: skip
    (state / "models" / "picks.jsonl").write_text("".join(json.dumps(x) + "\n" for x in log))
    skill = {"type": "tool_use", "id": "s", "name": "Skill", "input": {"skill": "pr-review-subagent"}}
    for i, effort in enumerate(efforts):
        _write(projects / own / f"rd{i}.jsonl", [*_calls(f"k{i}", f"2026-11-18T01:0{i + 1}:00Z", [skill], 1000,
                                                         "claude-opus-5-5", effort)])  # fmt: skip
    env = {**os.environ, "CLAUDE_PROJECTS_DIR": str(projects), "AOS_DIR": str(state), **T3_ON}
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), "--since", "2026-11-18T00:00Z",
                        "--until", "2026-11-19T00:00Z", "--jobs", "1", *(extra or [])], env=env, capture_output=True,
                       text=True)  # fmt: skip
    assert r.returncode == 0, r.stderr
    return r.stdout.split("## Deviations (#125)", 1)[1].split("\n## ", 1)[0]


def test_each_review_read_matches_the_pick_that_fits_it(tmp_path: Path):
    # #143: a review owner picks review-reader (medium) and security-reader (high) at once. The normal read is not
    # compared with the newer security pick.
    dev = _review_reads(tmp_path, ["medium", "high"], [("review-reader", "medium"), ("security-reader", "high")])
    assert "Unrecorded: 0 (" in dev, dev


def test_a_read_that_fits_no_pick_is_one_unrecorded_row(tmp_path: Path):
    dev = _review_reads(tmp_path, ["low", "high"], [("review-reader", "medium"), ("security-reader", "high")])
    assert "Unrecorded: 1 (" in dev, dev
    assert "| claude-opus-5-5:high | claude-opus-5-5:low | rd0 |" in dev, dev


def test_two_reads_that_fit_one_pick_share_it(tmp_path: Path):
    dev = _review_reads(tmp_path, ["high", "high"], [("security-reader", "high")])
    assert "Unrecorded: 0 (" in dev, dev


def test_a_window_in_another_zone_prints_utc(tmp_path: Path):
    repo, projects, own = _repo(tmp_path)
    _write(projects / own / "s1.jsonl", [_turn("m1", "2026-11-18T01:00:00Z", None, cache_read_input_tokens=10)])
    env = {**os.environ, "CLAUDE_PROJECTS_DIR": str(projects), **T3_ON}
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), "--since", "2026-11-18T02:00+02:00",
                        "--until", "2026-11-18T22:30-01:30", "--jobs", "1"], env=env, capture_output=True, text=True)  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert "since: 2026-11-18T00:00Z\nuntil: 2026-11-19T00:00Z\n" in r.stdout, r.stdout
    assert "Window: 2026-11-18T00:00Z to 2026-11-19T00:00Z." in r.stdout, r.stdout


def test_a_read_that_did_not_run_the_deviation_route_is_unrecorded(tmp_path: Path):
    # A deviation record fits on its `used` route only. A read at another effort is an unrecorded row (#143), and the
    # record does not count that read's tokens.
    repo, projects, own = _repo(tmp_path)
    state = tmp_path / "state"
    (state / "models").mkdir(parents=True)
    rec = {"at": "2026-11-18T01:00:00Z", "role": "review-reader", "pr": "9", "lane": "dev",
           "seat": "r1[pr-review-owner|o:h]@m", "kind": "deviation",
           "lines": ["PICK|t3|kind=read|instance=a|model=claude-opus-5-5|opt.effort=high"],
           "default": "claude-opus-5-5:medium", "used": "claude-opus-5-5:high", "source": "seat", "from": "-",
           "why": "hard diff", "for": "dispatch", "scope": "lane"}  # fmt: skip
    (state / "models" / "picks.jsonl").write_text(json.dumps(rec) + "\n")
    skill = {"type": "tool_use", "id": "s", "name": "Skill", "input": {"skill": "pr-review-subagent"}}
    _write(projects / own / "rd0.jsonl", [*_calls("k0", "2026-11-18T01:01:00Z", [skill], 1000, "claude-opus-5-5",
                                                  "medium")])  # fmt: skip
    env = {**os.environ, "CLAUDE_PROJECTS_DIR": str(projects), "AOS_DIR": str(state), **T3_ON}
    r = subprocess.run([sys.executable, str(SCRIPT), "--repo", str(repo), "--since", "2026-11-18T00:00Z",
                        "--until", "2026-11-19T00:00Z", "--jobs", "1"], env=env, capture_output=True, text=True)  # fmt: skip
    assert r.returncode == 0, r.stderr
    dev = r.stdout.split("## Deviations (#125)", 1)[1].split("\n## ", 1)[0]
    assert "Unrecorded: 1 (" in dev and "| claude-opus-5-5:high | claude-opus-5-5:medium | rd0 |" in dev, dev
    assert "| hard diff | - |" in dev, dev
