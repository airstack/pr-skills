"""Operational CLI integration on private disposable fleets (#104)."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest

from test_inbox import fleet  # noqa: F401

import aos_activity as log
import aos_state as state


@pytest.fixture
def cli(fleet):  # noqa: F811
    def run(actor, *args, rc=0, **env):
        text = fleet(actor, *args, script="aos-activity.py", rc=rc, **env)
        return text if rc or "--compact" in args else json.loads(text)

    run.fleet = fleet
    return run


def emit(cli, key="one", actor="c", status="working", *args, **kwargs):
    return cli(actor, "emit", status, "--key", key, *args, **kwargs)


def test_mode_and_recovery(cli, tmp_path):
    assert cli("d", "status")["mode"] == "off"
    assert not log.path().exists()
    emit(cli, rc=1)
    g = cli("d", "start")["generation"]
    assert log.path().stat().st_mode & 0o777 == 0o600
    assert not (tmp_path / "events.sqlite").exists()
    assert cli("d", "start")["generation"] == g
    emit(cli)
    mark = cli("c", "read")["mark"]
    assert cli("d", "stop")["mode"] == "off"
    assert cli("d", "export")["high"] == 1
    assert cli("d", "start")["gaps"] == 1
    cli("d", "recover", "--generation", g, "--reconciled", rc=1)
    log.path().rename(tmp_path / "backup")
    cli("d", "start", rc=2)
    cli("d", "recover", "--generation", "wrong", "--reconciled", rc=1)
    new = cli("d", "recover", "--generation", g, "--reconciled")
    assert new["generation"] != g and new["gaps"] == 1
    emit(cli)
    cli("c", "read")
    cli("c", "ack", mark, rc=1)


def test_orphan(cli):
    log.path().touch(mode=0o600)
    cli("d", "status", rc=2)
    cli("d", "start", rc=2)
    assert "activity" not in state.read()


@pytest.mark.parametrize(
    "damage", ["generation", "repository", "epoch", "schema", "corrupt", "link", "hardlink", "mode", "journal"]
)
def test_refuse_invalid_state(cli, tmp_path, damage):
    cli("d", "start")
    p = log.path()
    if damage == "link":
        p.symlink_to(p.rename(tmp_path / "other"))
    elif damage == "hardlink":
        os.link(p, tmp_path / "other")
    elif damage == "mode":
        p.chmod(0o644)
    elif damage == "corrupt":
        p.write_bytes(b"corrupt")
    elif damage == "journal":
        (tmp_path / "activity.sqlite-journal").symlink_to(tmp_path / "missing")
    else:
        with sqlite3.connect(p) as db:
            db.execute(f"UPDATE meta SET {damage}='other'")
    cli("d", "status", rc=2)
    emit(cli, rc=2)


def test_reader_scope_and_marks(cli):
    cli("d", "start")
    emit(cli, "a", "m")
    emit(cli, "b", "c", "waiting", "--pr", 7)
    emit(cli, "c", "i")
    emit(cli, "invalid", "i", "working", "--issue", 7, rc=1)
    emit(cli, "bad/key", rc=1)
    cli("i", "read", rc=1)
    first = cli("c", "read", "--limit", 1)
    assert [r["seq"] for r in first["events"]] == [2] and first["more"]
    assert cli("c", "read", "--limit", 1)["mark"] == first["mark"]
    cli("m", "ack", first["mark"], rc=1)
    cli("c", "ack", "invented", rc=1)
    emit(cli, "d")
    assert cli("c", "ack", first["mark"])["cursor"] == 2
    cli("c", "ack", first["mark"], rc=1)
    assert [r["seq"] for r in cli("c", "read")["events"]] == [3, 4]
    assert len(cli("d", "read")["events"]) == 4
    assert "MARK|" in cli("m", "read", "--compact")
    assert cli("d", "summary")["readers"][0]["lag"] == 4


def test_rebind_and_pause(cli):
    cli("d", "start")
    emit(cli)
    cli("c", "ack", cli("c", "read")["mark"])
    emit(cli, "two")
    mark = cli("c", "read")["mark"]
    actor = cli.fleet.actors["c"]
    cli.fleet(
        "c",
        "continue",
        "--seat",
        "c",
        "--execution",
        actor["AOS_EXECUTION"],
        "--routing-verified",
        script="aos_seats.py",
    )
    cli("c", "ack", mark, rc=1)
    actor["AOS_EXECUTION"] = state.read()["seats"]["c"]["executions"][-1]["id"]
    cli("c", "ack", mark, rc=1)
    cli.fleet("d", "pause", "--lane", "web", "hold")
    page = cli("c", "read")
    assert page["cursor"] == 1 and page["events"][0]["seq"] == 2
    cli("c", "ack", page["mark"])


def test_prune_and_replay(cli):
    g = cli("d", "start")["generation"]
    emit(cli)
    emit(cli, "two")
    assert emit(cli)["seq"] == 1
    emit(cli, "one", "c", "blocked", rc=1)
    reader = cli("d", "read")
    cursor = cli("d", "export", "--limit", 1)["next"]
    args = ("d", "prune", "--days", 1)
    confirm = ("--apply", "--generation", g, "--through")
    assert cli(*args)["limit"] == "reader"
    cli(*args, *confirm, 1, rc=1)
    cli("d", "ack", reader["mark"])
    assert cli(*args)["limit"] == "age"
    with sqlite3.connect(log.path()) as db:
        db.execute("UPDATE events SET at=1,body=json_set(body,'$.at',1) WHERE seq=2")
    assert cli(*args)["count"] == 0
    with sqlite3.connect(log.path()) as db:
        db.execute("UPDATE events SET at=1,body=json_set(body,'$.at',1)")
    assert cli(*args)["through"] == 2
    cli(*args, "--apply", rc=1)
    assert cli(*args, *confirm, 2)["floor"] == 2
    cli("d", "export", "--cursor", cursor, rc=1)
    assert emit(cli)["seq"] == 1
    assert not cli("d", "export")["events"]
    assert emit(cli, "three")["seq"] == 3
    assert cli("m", "read")["cursor"] == 2
    assert cli("d", "status")["keys"] == 3
    retire = ("d", "retire", "--generation", g, "--seat", "m", "--scope", "lane:ops", "--cursor", 2)
    cli(*retire, rc=1)
    cli(*retire, "--confirm-handoff")
    assert cli("m", "read")["first"]
    status = cli("d", "status")
    assert status["lastModeAction"] == "start"
    assert [(r["action"], r["total"]) for r in status["management"]] == [("prune", 1), ("retire", 1)]


def test_loader_hints(cli, tmp_path):
    subprocess.run(["git", "init", "-q"], check=True)

    def load():
        return cli.fleet("c", "pr-coordinator", "--seat", "c", "--recover", script="aos-read-protocol.py")

    assert "ACTIVITY|" not in load()
    cli("d", "start")
    assert "ACTIVITY|capture|" in load()
    cli("d", "stop")
    assert "ACTIVITY|" not in load()


def test_concurrent_worktrees(cli, tmp_path, monkeypatch):
    def git(*args):
        subprocess.run(["git", *map(str, args)], check=True, capture_output=True)

    repo = tmp_path / "repo"
    git("init", "-q", repo)
    monkeypatch.chdir(repo)
    git("-c", "user.name=test", "-c", "user.email=test@example.com", "commit", "--allow-empty", "-m", "seed")
    linked = tmp_path / "linked"
    git("worktree", "add", "--detach", linked)
    monkeypatch.setenv("AOS_DIR", "../state")
    state.path().parent.mkdir()
    (tmp_path / "fleet.json").rename(state.path())
    cli("d", "start")
    cli("d", "read")

    def work(n):
        cmd = [sys.executable, Path(log.__file__).with_name("aos-activity.py")]
        env = {**os.environ, **cli.fleet.actors["c"]}
        args = ["emit", "waiting", "--key", str(n % 6)] if n < 12 else ["read"]
        return json.loads(subprocess.check_output(cmd + args, cwd=linked if n % 2 else repo, env=env, timeout=10))

    with ThreadPoolExecutor(4) as pool:
        out = list(pool.map(work, range(16)))
    assert sorted(x["seq"] for x in out[:12]) == sorted(list(range(1, 7)) * 2)
    assert [e["seq"] for e in cli("d", "read")["events"]] == list(range(1, 7))
    monkeypatch.chdir(linked)
    cli("d", "stop", rc=1)
    assert cli("d", "status")["mode"] == "capture"


def test_busy(cli):
    cli("d", "start")
    with sqlite3.connect(log.path()) as db:
        db.execute("BEGIN IMMEDIATE")
        emit(cli, rc=2)
    assert cli("d", "status")["high"] == 0
