"""Exercise the operational report path on the real activity schema in a disposable consumer (#104)."""

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest
from seat_fixture import bind

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import aos_activity as activity
import aos_activity_report as reports
from aos_state import Refused


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("AOS_DIR", str(tmp_path))
    data = dict(fleet="f-test", repository="test/test", epoch=1,
                activity=dict(enabled=True, generation="log-" + "0" * 24))
    with activity.database(data, create=True) as db:
        yield db


def add(db, kind, at, *, lane="a", seat="s-one", run="e-1", **fields):
    actor = dict(id=seat, skill="pr-coordinator", lane=lane)
    with patch.object(activity.time, "time", return_value=at):
        return activity.append(db, actor, {"id": run}, kind, str(activity.metadata(db)["high"]), **fields)


def run(db, *args):
    p = argparse.ArgumentParser()
    reports.add_commands(p.add_subparsers(dest="cmd"))
    result = reports.report(db, p.parse_args(list(args)))
    return json.loads(json.dumps(result, allow_nan=False))


def test_snapshot_continuation_is_read_only(db):
    for t in (10, 20, 30, 40):
        add(db, "progress", t, status="working")
    first = run(db, "export", "--limit", "1", "--lane", "a")
    assert [e["seq"] for e in first["events"]] == [1]
    add(db, "progress", 15, status="waiting")  # appended later but with an earlier observation time
    writes = db.total_changes
    second = run(db, "export", "--cursor", first["next"], "--lane", "a")
    assert first["high"] == second["high"] == 4
    assert second["next"] is None
    assert [e["seq"] for e in second["events"]] == [2, 3, 4]
    assert run(db, "summary")["observed"]["count"] == 5
    assert db.total_changes == writes


def test_bounded_sparse_export_advances_even_on_empty_page(db, monkeypatch):
    monkeypatch.setattr(reports, "EXPORT_SCAN", 2)
    for n in (8, 9, 7, 7):
        add(db, "progress", 100, status="done", pr=n)
    args = ("export", "--pr", "7", "--through", "3")
    empty = run(db, *args)
    assert empty["events"] == [] and empty["window"] == {"after": 0, "through": 2}
    found = run(db, *args, "--cursor", empty["next"])
    assert [e["seq"] for e in found["events"]] == [3] and found["next"] is None


def test_cursor_rejects_modified_filters_generation_and_pruning(db):
    for t in (10, 20):
        add(db, "progress", t, status="waiting")
    cursor = run(db, "export", "--limit", "1")["next"]
    for flags in (["--lane", "a"], ["--through", "2"], ["--pr", "7"], ["--after", "1"]):
        with pytest.raises(Refused, match="cursor"):
            run(db, "export", "--cursor", cursor, *flags)
    for bad in ("", cursor + "f", "2.1." + "a" * 64):
        with pytest.raises(Refused, match="cursor"):
            run(db, "export", "--cursor", bad)
    db.execute("UPDATE meta SET generation=?", ("log-" + "1" * 24,))
    with pytest.raises(Refused, match="cursor"):
        run(db, "export", "--cursor", cursor)
    cursor = run(db, "export", "--limit", "1")["next"]
    db.execute("DELETE FROM events WHERE seq<=1")
    db.execute("UPDATE meta SET floor=1")
    with pytest.raises(Refused, match="cursor"):
        run(db, "export", "--cursor", cursor)
    assert run(db, "summary")["pruned"]
    assert not run(db, "summary", "--after", "1")["pruned"]


@pytest.mark.parametrize(("options", "expected"), [
    ("--pr 7", [1, 4, 5]), ("--issue 7", [2, 5]), ("--kind tag --issue 7 --pr 7", [5]),
    ("--pr 8", [4]), ("--seat s-two --lane b", [3, 4]), ("--lane a", [1, 2, 5]),
    ("--after 1 --through 4", [2, 3, 4]),
    ("--since 1970-01-01T00:00:20Z --until 1970-01-01T01:00:40+01:00", [2, 3]),
])
def test_exact_filters(db, options, expected):
    add(db, "progress", 10, pr=7, status="waiting")
    add(db, "progress", 20, issue=7, status="waiting")
    add(db, "tag", 30, seat="s-two", board=7, action="directive", comment=1, target_lane="b")
    add(db, "turn-released", 40, seat="s-two", turn_lane="b", turn="t-1", prs=[7, 8], holder="s-one")
    add(db, "tag", 50, action="issue-claim", pr=7, issue=7, comment=2)
    result = run(db, "export", *options.split())
    assert [e["seq"] for e in result["events"]] == expected
    assert run(db, "summary", *options.split())["observed"]["count"] == len(expected)


@pytest.mark.parametrize("options", [
    "--since 1970-01-01T00:00:01", "--until bad", "--after -1", "--after 5 --through 4", "--pr 0",
    "--issue 9223372036854775808", "--seat /tmp/foo", "--lane ..", "--limit 0", "--limit 501",
    "--since 1970-01-01T00:00:10Z --until 1970-01-01T00:00:10Z",
])
def test_invalid_filters(db, options):
    with pytest.raises(Refused):
        run(db, "export", *options.split())


def test_summary_pairs_cross_actor_turns_but_excludes_incomplete_or_invalidated(db):
    for n, (start, end) in enumerate(((10, 20), (21, 41), (55, 50))):
        add(db, "started", start, run=f"e-{n}", time=datetime.fromtimestamp(start, timezone.utc).isoformat())
        add(db, "ended", end, run=f"e-{n}", time=datetime.fromtimestamp(end, timezone.utc).isoformat())
    add(db, "turn-acquired", 70, turn="t-1", turn_lane="a", prs=[8], holder="s-one")
    add(db, "turn-released", 74, turn="t-1", turn_lane="a", seat="s-two", lane="b", holder="s-one", prs=[8])
    add(db, "turn-acquired", 75, turn="t-2", prs=[9], holder="s-one")
    add(db, "turn-invalidated", 78, turn="t-2", reason="grace", prs=[9])
    add(db, "turn-released", 80, turn="t-3", prs=[10])
    add(db, "turn-acquired", 88, turn="t-4", prs=[11], holder="s-one")
    add(db, "progress", 90, status="working")
    add(db, "progress", 91, status="blocked", issue=43)
    with patch.object(reports.time, "time", return_value=100):
        summary = run(db, "summary")
    assert summary["durations"]["executions"] == dict(samples=2, incomplete=1, totalSeconds=30,
                                                      meanSeconds=15, medianSeconds=15, p95Seconds=20)
    assert summary["durations"]["turns"] == dict(samples=1, incomplete=3, totalSeconds=4,
                                                 meanSeconds=4, medianSeconds=4, p95Seconds=4)
    assert summary["latestProgress"]["a"] == dict(status="blocked", seat="s-one", at=91, ageSeconds=9,
                                                  issue=43, seq=14, pr=None)
    assert summary["counts"]["progress"] == 2 and summary["lanes"]["a"]["turn-released"] == 2
    assert summary["reportingSeats"] == 2
    assert summary["transportSends"] is summary["savedWakes"] is None
    limited = run(db, "summary", "--after", "7", "--through", "8")["durations"]["turns"]
    assert limited["samples"] == 0 and limited["incomplete"] == 1 and limited["totalSeconds"] is None


def test_summary_coverage_and_lane_limits(db, monkeypatch):
    monkeypatch.setattr(reports, "SUMMARY_SCAN", 2)
    monkeypatch.setattr(reports, "SUMMARY_LANES", 1)
    for n, name in enumerate(("a", "a", "b", "c")):
        add(db, "progress", n + 1, status="working", lane=name)
    recent = run(db, "summary")
    assert recent["previousThrough"] == 2 and recent["laneCount"] == 2
    assert recent["lanesTruncated"] and list(recent["lanes"]) == ["b"]
    previous = run(db, "summary", "--through", str(recent["previousThrough"]))
    assert previous["previousThrough"] is None and previous["lanes"] == {"a": {"progress": 2}}


@pytest.mark.parametrize("cmd", ["export", "summary"])
def test_missing_or_malformed_facts_do_not_look_like_absent_data(db, cmd):
    add(db, "progress", 11, status="blocked")
    db.execute("UPDATE events SET body='{}'")
    with pytest.raises(ValueError):
        run(db, cmd)
    db.execute("DELETE FROM events")
    with pytest.raises(ValueError, match="missing"):
        run(db, cmd)


def test_cli_join_fields_snapshot_high_and_reader_lag(tmp_path):
    env = dict(os.environ, AOS_AGENT="s-test", AOS_SKILL="pr-coordinator")
    bind(env, tmp_path, lane="core")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    script = Path(__file__).resolve().parents[1] / "scripts" / "aos-activity.py"

    def cli(*args):
        p = subprocess.run([sys.executable, script, *args], cwd=tmp_path, env=env,
                           capture_output=True, text=True, timeout=15)
        assert p.returncode == 0, p.stderr
        return json.loads(p.stdout)

    start = cli("start")
    cli("emit", "working", "--key", "task-one")
    cli("emit", "waiting", "--key", "task-two")
    mark = cli("read", "--limit", "1")["mark"]
    first = cli("export", "--limit", "1")
    cli("emit", "done", "--key", "task-three")
    last = cli("export", "--cursor", first["next"])
    assert last["high"] == 2 and last["next"] is None
    assert last["generation"] == first["generation"] == start["generation"]
    assert last["repository"] == "example/example" and last["fleet"] == "f-test"
    assert last["schema"] == 1 and last["epoch"] == 1 and last["floor"] == 0 and last["gaps"] == 0
    [event] = last["events"]
    assert (event["seat"], event["execution"], event["seq"]) == ("s-test", "e-1", 2)
    assert "task-two" not in str(last)
    current = cli("summary")
    assert current["high"] == 3 and current["readers"][0]["lag"] == 3
    assert current["latestProgress"]["core"]["status"] == "done"
    assert cli("ack", mark)["cursor"] == 1
    assert cli("summary")["readers"][0]["lag"] == 2


@pytest.mark.parametrize("cmd", ["export", "summary"])
def test_no_reversed_window_for_fully_pruned_or_future_range(db, cmd):
    add(db, "progress", 10, status="waiting")
    add(db, "progress", 20, status="working")
    db.execute("DELETE FROM events")
    db.execute("UPDATE meta SET floor=2")
    for flags, pruned in ((["--through", "1"], True), (["--after", "5"], False)):
        result = run(db, cmd, *flags)
        assert result["pruned"] is pruned and result["window"] is None
        assert result["observed"] == dict(count=0, first=None, last=None, earliest=None, latest=None)


def test_duplicate_endpoints_do_not_count_as_measurements(db):
    for n in (1, 2):
        add(db, "turn-acquired", n, holder="s-one", turn="t-1", prs=[7])
    add(db, "turn-released", 10, holder="s-one", turn="t-1", prs=[7])
    turns = run(db, "summary")["durations"]["turns"]
    assert turns["samples"] == 0 and turns["incomplete"] == 1
    assert turns["p95Seconds"] is turns["totalSeconds"] is None
