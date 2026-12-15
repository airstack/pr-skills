"""Exercise shadow mode through real producer and reader commands."""

import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest
from seat_fixture import bind

S = Path(__file__).resolve().parents[1] / "scripts"


def env(root):
    e = dict(os.environ, AOS_AGENT="s-test", AOS_SKILL="pr-implementer", AOS_TELEMETRY="shadow")
    bind(e, root)
    return e


def events(root):
    with sqlite3.connect(root / "events.sqlite") as db:
        return [json.loads(r[0]) for r in db.execute("select body from events order by seq")]


def test_git_offline(tmp_path):
    e = env(tmp_path)

    def run(*args, rc=0):
        p = subprocess.run(args, cwd=tmp_path, env=e, capture_output=True, text=True)
        assert p.returncode == rc, p.stderr
        return p.stdout.strip()

    cli = [sys.executable, S / "aos_events.py"]
    run("git", "init", "-q")
    run("git", "config", "user.email", "test@example.org")
    run("git", "config", "user.name", "Test")
    for n in range(2):
        (tmp_path / "a b").write_text(str(n))
        run("git", "add", "a b")
        run(*cli, "commit", "7", "-m", "private message")
        head = run("git", "rev-parse", "HEAD")
        run(*cli, "record", "7", head)
    assert "AOS-Seat-Session: e-1" in run("git", "log", "-1", "--format=%B")
    rows = events(tmp_path)
    assert len(rows) == 2 and rows[1]["payload"]["parents"] == [rows[0]["payload"]["sha"]]
    assert rows[1]["payload"]["paths"] == ["a b"] and "private message" not in str(rows)
    run(*cli, "commit", "7", "-m", "no staged changes", rc=1)
    assert events(tmp_path) == rows
    (tmp_path / "events.sqlite").unlink()
    (tmp_path / "events.sqlite").mkdir()
    run("git", "add", "fleet.json")
    run(*cli, "commit", "7", "-m", "outbox unavailable")
    assert run("git", "rev-parse", "HEAD") != head


def test_lifecycle(tmp_path):
    e = env(tmp_path)
    script = f"""import sys
sys.path.insert(0,{str(S)!r})
import aos_state as state
for field in ('started','ended','ended'):
    with state.transaction() as data:
        data['seats']['s-test']['executions'][0][field]=state.now()
"""
    subprocess.run([sys.executable, "-c", script], cwd=tmp_path, check=True, env=e)
    assert [r["kind"] for r in events(tmp_path)] == ["started", "ended", "ended"]


def test_verified_tag(tmp_path, monkeypatch):
    from test_aos_tag_board import _run

    monkeypatch.setenv("AOS_TELEMETRY", "shadow")
    assert _run(tmp_path, "register", "--lane", "a").returncode == 0
    assert events(tmp_path)[0]["payload"] == dict(number=7, action="register", comment=1, head="")


def test_confirmed_merge(tmp_path, land):
    from merge_land_harness import H1

    e = dict(AOS_AGENT="s-1", AOS_SKILL="pr-merger", GH_REPO="example/example", AOS_TELEMETRY="shadow")
    bind(e, tmp_path)
    proc, out, _, _ = land(guard_env=e)
    assert proc.returncode == 0, out
    assert events(tmp_path)[0]["payload"] == dict(pr=7, head=H1, target="main", sha="d" * 40, method="merge")


@pytest.mark.parametrize(
    "exported,shared_mode,local_mode,written",
    [("off", "shadow", None, False), (None, "shadow", None, True), ("yes", "shadow", None, False),
     (None, "off", "shadow", True)],
)
def test_landing_keeps_the_callers_mode(tmp_path, land, exported, shared_mode, local_mode, written):
    """#197: pr-merge-land.sh sources the shared file. An exported value and the local file still win."""
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    shared = tmp_path / "shared.env"
    shared.write_text(Path(os.environ["AOS_PR_SKILLS_ENV"]).read_text() + f'AOS_TELEMETRY="{shared_mode}"\n')
    if local_mode:
        local = tmp_path / ".aos-pr-skills/config/pr-skills.local.env"
        local.parent.mkdir(parents=True)
        local.write_text(f'AOS_TELEMETRY="{local_mode}"\n')
    e = dict(AOS_AGENT="s-1", AOS_SKILL="pr-merger", GH_REPO="example/example", AOS_PR_SKILLS_ENV=str(shared))
    if exported is not None:
        e["AOS_TELEMETRY"] = exported
    bind(e, tmp_path)
    proc, out, _, _ = land(guard_env=e, cwd=tmp_path)
    assert proc.returncode == 0, out
    assert (tmp_path / "events.sqlite").exists() == written
    if exported == "yes":
        assert proc.stderr.count("TELEMETRY|warn|unknown mode|yes") == 1


@pytest.mark.parametrize(
    "body,rc",
    [
        ('{"api_version":1,"status":"partial"}', 0),
        ('{"api_version":2,"status":"fresh"}', 2),
        ('{"api_version":1,"status":"stale"}', 2),
        ("not json", 2),
        # A short ID: pytest 9.1 puts the ID in PYTEST_CURRENT_TEST; Linux refuses an env string over 128 KiB (#208).
        pytest.param("x" * 262145, 2, id="oversized"),
    ],
)
def test_reader(tmp_path, body, rc, request):
    if len(body) == 262145:
        assert request.node.callspec.id == "oversized"
    e = env(tmp_path)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    tool = tmp_path / "probe"
    tool.write_text('#!/bin/sh\n[ "$1 $2" = "--config $PWD/.aos-pr-skills/config/pr-telemetry.json" ] || exit 9\ncat data\n')
    tool.chmod(0o700)
    (tmp_path / "data").write_text(body)
    e.update(AOS_TELEMETRY_BIN=str(tool))

    def read():
        return subprocess.run(
            [sys.executable, S / "aos_telemetry.py", "health"], cwd=tmp_path, env=e, capture_output=True
        )

    assert read().returncode == rc
    tool.unlink()
    assert read().returncode == 2
    del e["AOS_TELEMETRY"]
    assert read().returncode == 1


def test_squash_readback(tmp_path):
    e = env(tmp_path)
    gh = tmp_path / "gh"
    gh.write_text("#!/bin/sh\ncat result\n")
    gh.chmod(0o700)
    e["PATH"] = str(tmp_path) + os.pathsep + e["PATH"]

    def confirm(status):
        (tmp_path / "result").write_text(
            json.dumps(dict(state=status, mergeCommit=dict(oid="a" * 40), headRefOid="b" * 40, baseRefName="main"))
        )
        return subprocess.run([sys.executable, S / "aos_events.py", "confirm", "7", "squash"], cwd=tmp_path, env=e)

    assert confirm("OPEN").returncode == 1 and not (tmp_path / "events.sqlite").exists()
    assert confirm("MERGED").returncode == confirm("MERGED").returncode == 0
    assert [r["payload"] for r in events(tmp_path)] == [
        dict(pr=7, sha="a" * 40, head="b" * 40, target="main", method="squash")
    ]


def test_reader_timeout(tmp_path):
    e = env(tmp_path)
    tool = tmp_path / "sleep"
    tool.write_text("#!/bin/sh\nexec /bin/sleep 30\n")
    tool.chmod(0o700)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    e.update(AOS_TELEMETRY_BIN=str(tool))
    r = subprocess.run([sys.executable, S / "aos_telemetry.py", "health"], cwd=tmp_path, env=e, timeout=8)
    assert r.returncode == 2
