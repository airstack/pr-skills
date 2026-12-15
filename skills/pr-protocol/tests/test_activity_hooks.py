"""Real entry points with disposable fleet state and synthetic GitHub replies (#104)."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from merge_land_harness import H1
from seat_fixture import bind
from test_aos_tag_board import _FAKE_GH

S = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(S))

import aos_activity as activity  # noqa: E402
import aos_state as state  # noqa: E402


def authority(root, monkeypatch, *, role="pr-coordinator", lane=None, capture=True, shadow=False):
    env = dict(AOS_AGENT="s-test", AOS_SKILL=role, AOS_TELEMETRY="shadow" if shadow else "off")
    bind(env, root, lane)
    monkeypatch.chdir(root)
    monkeypatch.setenv("AOS_DIR", str(root))
    data = state.read()
    if role == "pr-merger":
        data["repository"] = "acme/widgets"
    env["GH_REPO"] = data["repository"]
    if capture:
        data["activity"] = dict(enabled=True, generation=state.key("log"))
        with activity.database(data, create=True):
            pass
    state.save(state.path(), data)
    return env


def rows():
    with activity.database(state.read(), write=False) as db:
        return [activity.decode(row) for row in db.execute("SELECT * FROM events ORDER BY seq")]


def post(root, env, action, *args, script=_FAKE_GH):
    gh = root / "gh"
    gh.write_text(script.replace('cat > "$FAKE_GH_STORE"', 'echo post >> calls; cat > "$FAKE_GH_STORE"'))
    gh.chmod(0o700)
    body = root / "body"
    body.write_text("REDACT_THIS_PRIVATE_BODY")
    return subprocess.run(
        ["bash", str(S / "aos-tag.sh"), "7", action, *args, "--body-file", str(body)],
        env=dict(os.environ, **env, PATH=f"{root}:{os.environ['PATH']}", FAKE_GH_STORE=str(root / "posted")),
        capture_output=True,
        text=True,
        timeout=30,
    )


@pytest.mark.parametrize(
    "action,args,expected",
    [
        ("round-start", ["--head", H1], dict(pr=7, head=H1)),
        ("issue-claim", ["--pr", "8"], dict(issue=7, pr=8)),
        ("lane-report", ["--lane", "web"], dict(board=7, target_lane="web")),
        ("directive", ["--lane", "all"], dict(board=7, target_lane="all")),
        ("stand-down", [], dict(board=7)),
    ],
)
def test_tag_subjects(tmp_path, monkeypatch, action, args, expected):
    lane = "web" if action == "lane-report" else None
    env = authority(tmp_path, monkeypatch, lane=lane)
    p = post(tmp_path, env, action, *args)
    assert p.returncode == 0 and p.stdout == "1\n", p.stderr
    [row] = rows()
    assert {k: row[k] for k in ("pr", "board", "issue", "target_lane", "head") if k in row} == expected
    assert (row["kind"], row["action"], row["comment"], row["lane"]) == ("tag", action, 1, lane)
    assert row["seat"] == "s-test" and row["execution"] == "e-1"
    assert "REDACT_THIS_PRIVATE_BODY" not in str(row)
    assert not (tmp_path / "events.sqlite").exists()


@pytest.mark.parametrize("corrupt", [False, True])
def test_forge_roundtrip_before_capture(tmp_path, monkeypatch, corrupt):
    env = authority(tmp_path, monkeypatch, shadow=True)
    if corrupt:
        gh = _FAKE_GH.replace('cat "$FAKE_GH_STORE"', "echo missing")
    else:
        gh = _FAKE_GH
        activity.path().unlink()
    p = post(tmp_path, env, "hold", script=gh)
    assert (tmp_path / "calls").read_text() == "post\n"
    if corrupt:
        assert p.returncode == 1 and rows() == []
        assert not (tmp_path / "events.sqlite").exists()
    else:
        assert p.returncode == 0 and p.stdout == "1\n"
        assert "ACTIVITY|gap" in p.stderr and not activity.path().exists()
        with sqlite3.connect(tmp_path / "events.sqlite") as db:
            assert db.execute("SELECT count(*) FROM events").fetchone() == (1,)


def test_stale_execution_during_post(tmp_path, monkeypatch):
    env = authority(tmp_path, monkeypatch)
    stale = _FAKE_GH.replace(
        'cat "$FAKE_GH_STORE"',
        '''sed 's/e-1/e-2/' fleet.json > replacement
  mv replacement fleet.json
  cat "$FAKE_GH_STORE"''',
    )
    p = post(tmp_path, env, "hold", script=stale)
    assert p.returncode == 0 and p.stdout == "1\n"
    assert "ACTIVITY|gap" in p.stderr and rows() == []
    assert (tmp_path / "calls").read_text() == "post\n"


@pytest.mark.parametrize("scenario", ["success", "ambiguous", "unmerged", "gap"])
def test_landing_is_verified_and_attributed_once(tmp_path, monkeypatch, land, scenario):
    env = authority(tmp_path, monkeypatch, role="pr-merger")
    if scenario == "gap":
        activity.path().unlink()
    after = {"state": "OPEN", "mergeCommit": None} if scenario == "unmerged" else None
    p, out, calls, _ = land(guard_env=env, after=after, merge_rc=int(scenario == "ambiguous"))
    assert len([line for line in calls if line.startswith("gh pr merge ")]) == 1, out
    assert not (tmp_path / "events.sqlite").exists()
    if scenario == "unmerged":
        assert p.returncode != 0 and rows() == []
        return
    assert p.returncode == 0 and "LANDED" in p.stdout, out
    if scenario == "success":
        [row] = rows()
        assert (row["kind"], row["pr"], row["sha"], row["head"]) == ("landing", 7, "d" * 40, H1)
        assert row["seat"] == "s-test" and row["execution"] == "e-1"
    elif scenario == "gap":
        assert "ACTIVITY|gap" in p.stderr and not activity.path().exists()
    else:
        assert rows() == []


def test_disabled(tmp_path, monkeypatch):
    env = authority(tmp_path, monkeypatch, capture=False)
    p = post(tmp_path, env, "hold")
    assert p.returncode == 0 and p.stdout == "1\n" and not p.stderr
    assert not activity.path().exists()


def test_lifecycle_success_only_and_continuation_order(tmp_path, monkeypatch):
    env = authority(tmp_path, monkeypatch, shadow=True)
    monkeypatch.setenv("AOS_TELEMETRY", "shadow")
    with pytest.raises(RuntimeError), state.transaction() as data:
        data["seats"]["s-test"]["executions"][0]["started"] = state.now()
        raise RuntimeError
    assert not rows()
    with state.transaction() as data:
        data.update(machine="m-1")
        seat = data["seats"]["s-test"]
        seat.update(scope=dict(pr=7), mode="role", parent=None, status="active")
        seat["executions"][0]["started"] = state.now()
    with state.transaction() as data:
        data["unrelated"] = True
    p = subprocess.run(
        [
            sys.executable,
            S / "aos_seats.py",
            "continue",
            "--seat",
            "s-test",
            "--execution",
            "e-1",
            "--routing-verified",
        ],
        capture_output=True,
        text=True,
        env={**os.environ, **env},
        timeout=30,
    )
    assert p.returncode == 0, p.stderr
    new = state.read()["seats"]["s-test"]["executions"][-1]["id"]
    assert new != "e-1"
    assert [(r["kind"], r["execution"], r["pr"]) for r in rows()] == [
        ("started", "e-1", 7),
        ("ended", "e-1", 7),
        ("started", new, 7),
    ]
    with sqlite3.connect(tmp_path / "events.sqlite") as db:
        assert sorted(json.loads(body)["kind"] for (body,) in db.execute("SELECT body FROM events")) == [
            "ended",
            "started",
            "started",
        ]


def test_landing_rejects_path_override(land, tmp_path):
    with pytest.raises(ValueError, match="fake gh"):
        land(guard_env={"PATH": str(tmp_path)})


def test_unbound_bridge_does_not_claim_a_missed_seat_event(tmp_path, monkeypatch):
    env = {**os.environ, **authority(tmp_path, monkeypatch)}
    del env["AOS_EXECUTION"]
    p = subprocess.run(
        [sys.executable, str(S / "aos_activity_hooks.py"), env["GH_REPO"], "tag", "7", "hold", "1", "", "", ""],
        env=env, capture_output=True, text=True, check=True,
    )
    assert not p.stderr and not rows()
    with activity.database(state.read(), write=False) as db:
        assert activity.metadata(db)["gaps"] == 0
