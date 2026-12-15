"""Operational turn facts come from the real board writer in a disposable fleet (#104)."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_board import NOW, SCRIPT, World, migrated_lane  # noqa: E402


class Turns:
    def __init__(self, tmp_path):
        self.world = World(tmp_path)
        self.env = migrated_lane(self.world)
        self.db = self.world.home / "activity.sqlite"
        subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
        self.path = self.world.home / "board" / "merge-turn.json"
        self.state = self.world.home / "fleet.json"
        self.data = json.loads(self.state.read_text())
        orig = self.data["seats"]["lane-a"]
        orig.update(parent=None, mode="board", scope={}, status="active", fleet=self.data["fleet"])
        for sid, lane, skill in [
            ("lane-b", "b", "pr-coordinator"),
            ("merger-a", "a", "pr-merger"),
            ("director", None, "pr-director"),
        ]:
            self.data["seats"][sid] = dict(
                orig, id=sid, lane=lane, skill=skill, executions=[dict(orig["executions"][-1], id=f"e-{sid}")]
            )
        self.state.write_text(json.dumps(self.data))

    def activity(self, command):
        p = subprocess.run(
            [sys.executable, SCRIPT.with_name("aos-activity.py"), command],
            env={**os.environ, **self.env},
            capture_output=True,
            text=True,
            cwd=self.world.tmp,
            timeout=10,
        )
        assert p.returncode == 0, p.stdout + p.stderr
        return json.loads(p.stdout)

    def start(self):
        assert self.activity("start")["mode"] == "capture"

    def events(self):
        return self.activity("export")["events"]

    def run(self, sid, op, *extra, now=NOW, rc=0):
        seat = self.data["seats"][sid]
        env = dict(self.env, AOS_AGENT=sid, AOS_SKILL=seat["skill"], AOS_EXECUTION=seat["executions"][-1]["id"])
        if op == "red":
            args = ["main-red", "set"]
        else:
            args = ["merge-turn", op]
            if seat["lane"]:
                args.extend(["--lane", seat["lane"]])
        p = self.world.run(*args, *extra, now=now, env=env)
        assert p.returncode == rc, p.stdout + p.stderr
        return p

    def pause(self, lane):
        p = subprocess.run(
            [sys.executable, SCRIPT.with_name("aos-fleet.py"), "pause", "--lane", lane, "stop"],
            env=dict(
                os.environ, **dict(self.env, AOS_AGENT="director", AOS_SKILL="pr-director", AOS_EXECUTION="e-director")
            ),
            capture_output=True,
            text=True,
            cwd=self.world.tmp,
            timeout=10,
        )
        assert p.returncode == 0, p.stdout + p.stderr


@pytest.fixture
def turns(tmp_path):
    return Turns(tmp_path)


def test_renewals_handoff_and_release_actor(turns):
    turns.start()
    turns.run("lane-a", "take", "--prs", "5")
    first = json.loads(turns.path.read_text())["turn_id"]
    turns.run("merger-a", "take", "--renew", "--prs", "7")
    turns.run("lane-a", "take")
    assert json.loads(turns.path.read_text())["turn_id"] == first
    turns.run("lane-b", "wait", "--prs", "9", "--timeout-m", "0", rc=1)
    turns.run("director", "release", "--force")
    assert json.loads(turns.path.read_text())["passed"]
    take, release = turns.events()
    assert take["kind"] == "turn-acquired" and take["prs"] == [5]
    assert release["turn"] == take["turn"] == first and release["kind"] == "turn-released"
    assert release["holder"] == "lane-a" and release["prs"] == [5, 7]
    assert release["seat"] == "director" and release["execution"] == "e-director"
    assert release["turn_lane"] == "a" and not release.get("lane")
    turns.run("lane-b", "take")
    turns.run("lane-b", "take", "--renew")
    turns.pause("b")
    turns.run("lane-b", "take", "--renew", rc=1)
    turns.run("lane-b", "release")
    _, _, take, release = turns.events()
    assert take["turn"] == release["turn"] != first
    assert take["kind"] == "turn-acquired" and take["holder"] == "lane-b" and take["prs"] == [9]
    assert release["kind"] == "turn-released"
    assert turns.activity("summary")["durations"]["turns"]["samples"] == 2


@pytest.mark.parametrize("reason", ["untaken", "paused", "main-red", "stale", "grace", "dead-land"])
def test_invalidation_is_not_a_completed_duration(turns, reason):
    turns.start()
    turns.run("lane-a", "take", "--prs", "7")
    next_time = "2026-11-13T22:20:00Z"
    if reason in ("untaken", "paused"):
        turns.run("lane-b", "take", rc=1)
        turns.run("lane-a", "release")
        if reason == "paused":
            turns.pause("b")
            next_time = NOW
        turns.run("lane-a", "take", now=next_time)
    elif reason == "main-red":
        turns.run("director", "red")
        turns.run("lane-a", "take", "--renew", rc=1)
        turns.run("lane-b", "take", "--main-red-fix")
    else:
        if reason == "dead-land":
            turns.run("merger-a", "beat", "--prs", "7")
        if reason == "stale":
            next_time = "2026-11-14T00:01:00Z"
        if reason == "grace":
            turns.world.data["pr_state"] = {"7": "MERGED"}
        turns.run("lane-b", "take", now=next_time)
    facts = turns.events()
    assert [e["kind"] for e in facts[-2:]] == ["turn-invalidated", "turn-acquired"]
    assert facts[-2]["reason"] == reason and facts[-2]["turn"] != facts[-1]["turn"]
    durations = turns.activity("summary")["durations"]["turns"]
    assert durations["incomplete"] == 2
    if reason in ("untaken", "paused"):
        assert len(facts) == 4 and facts[-2]["holder"] == "lane-b"
        assert facts[-2]["turn"] != facts[0]["turn"]
    else:
        assert len(facts) == 3 and facts[-2]["turn"] == facts[0]["turn"]


def test_pre_capture_unknown_holder_and_failed_append_do_not_prevent_release(turns):
    turns.run("lane-a", "take")
    old = json.loads(turns.path.read_text())
    assert "turn_id" not in old and not turns.db.exists()
    turns.start()
    turns.run("merger-a", "take", "--renew")
    assert turns.events() == []
    turns.path.write_text(json.dumps(dict(old, agent="unresolved", thread="private-thread")))
    turns.run("director", "release", "--force")
    (event,) = turns.events()
    assert event["kind"] == "turn-released" and event.get("holder") is None
    assert "unresolved" not in str(event) and "private-thread" not in str(event)
    turns.run("lane-b", "take")
    turns.db.unlink()
    result = turns.run("lane-b", "release")
    assert result.stdout == "MERGE-TURN|released|lane=b\n"
    assert "ACTIVITY|gap" in result.stderr and not turns.path.exists()


def test_lost_renewal_records_expiry_once_before_another_lane_takes(turns):
    turns.start()
    turns.run("lane-a", "take")
    late = "2026-11-14T00:01:00Z"
    turns.run("merger-a", "take", "--renew", rc=1, now=late)
    acquire, end = turns.events()
    assert end["kind"] == "turn-invalidated" and end["reason"] == "stale"
    assert end["turn"] == acquire["turn"]
    assert end["seat"] == "merger-a" and end["holder"] == "lane-a"
    turns.run("lane-a", "take", "--renew", rc=1, now=late)
    p = turns.run("lane-b", "take", now=late)
    assert not p.stderr
    assert [e["kind"] for e in turns.events()] == ["turn-acquired", "turn-invalidated", "turn-acquired"]
