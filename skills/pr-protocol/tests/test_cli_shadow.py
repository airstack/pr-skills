"""Observe only synthetic authorities. Never invoke the fleet in the source checkout."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile

import pytest

from landing_fixture import Fleet
from test_inbox import fleet  # noqa: F401

S = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(S))
import aos_shadow as shadow
import aos_state as state
import aos_mail_store as mail

pytestmark = pytest.mark.skipif(os.name != "posix", reason="local datagram capture is POSIX only")


@pytest.fixture
def sink(monkeypatch):
    # A pytest path with the whole test name can exceed sockaddr_un.
    with tempfile.TemporaryDirectory(dir="/tmp") as directory, socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.bind(directory + "/cli.sock")
        sock.setblocking(False)
        monkeypatch.setenv("AOS_CLI_SHADOW", directory)

        def drain():
            rows = []
            while True:
                try:
                    raw = sock.recv(4096)
                except BlockingIOError:
                    return rows
                assert len(raw) <= 2048 and b"DO_NOT_LOG" not in raw
                rows.append(json.loads(raw))
        yield drain


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AOS_DIR", str(tmp_path))
    cli = tmp_path / ".aos-pr-skills/aos"
    cli.parent.mkdir()
    shutil.copy2(S.parent / "tools/aos.py", cli)
    (cli.parent / "config").mkdir()
    (cli.parent / "config/pr-skills.lock").write_text("tag v0.8.5\n")
    scripts = tmp_path / ".agents/skills/pr-protocol/scripts"
    shutil.copytree(S, scripts)
    return cli, scripts


def run(*args):
    return subprocess.run(args, capture_output=True, timeout=6)


def test_exec_once_nested_direct_refusal_and_secrets(checkout, sink, monkeypatch):
    cli, scripts = checkout
    monkeypatch.setenv("AOS_AGENT", "DO_NOT_LOG")
    monkeypatch.setenv("AOS_EXECUTION", "DO_NOT_LOG")
    state.init("test/fixture")
    sink()
    args = ["send", "--seat", "target", "DO_NOT_LOG"]
    direct = run(scripts / "aos-message.py", *args)
    start, end = sink()
    assert start["entry"] == "direct" and start["op"] == "send" and start["scope"] == "seat"
    assert start["version"] == "v0.8.5" and start["id"] == end["id"] and end["exit"] == 1
    result = run(cli, "message", *args)
    assert (result.stdout,result.stderr,result.returncode)==(direct.stdout,direct.stderr,1)
    start, end = sink()
    assert start["entry"] == "launcher" and start["id"] == end["id"] and end["duration_ns"] > 0
    target = scripts / "aos-tag.sh"
    target.write_text('#!/bin/bash\n"$(dirname "$0")/aos-fleet.py" paused\nkill -TERM $$\n')
    assert run(cli, "tag", "DO_NOT_LOG").returncode == -signal.SIGTERM
    root, child, end = sink()
    assert root["exit"] is None and child["parent"] == root["id"] and end["id"] == child["id"]
    target.unlink()
    assert run(cli, "tag").returncode == 2 and sink()[-1]["exit"] == 2
    assert run(cli, "DO_NOT_LOG").returncode == 2 and sink()[0]["route"] == "unknown"


def test_disabled_broken_slow_and_full(checkout, sink, monkeypatch, tmp_path):
    cli, scripts = checkout
    directory = os.environ["AOS_CLI_SHADOW"]
    monkeypatch.delenv("AOS_CLI_SHADOW")
    monkeypatch.setenv("AOS_TELEMETRY", "shadow")
    state.init("test/fixture")
    before = state.path().read_bytes()
    baseline = run(cli, "fleet", "paused")
    assert baseline.returncode == 0 and not sink()
    missing = tmp_path / "never-created"
    broken = tmp_path / "plain-file"
    broken.write_text("unchanged")
    for d in (missing, broken, tmp_path, directory):
        monkeypatch.setenv("AOS_CLI_SHADOW", str(d))
        if d == directory:
            # No reader. Saturate the socket and run the actual worker with a timeout.
            for _ in range(1024):
                shadow.send(dict(kind="start", id="filler"))
        result = run(cli, "fleet", "paused")
        assert (result.returncode,result.stdout,result.stderr)==(0,baseline.stdout,baseline.stderr)
    assert not missing.exists() and broken.read_text()=="unchanged" and before == state.path().read_bytes()
    assert sink()
    (scripts / "aos_shadow.py").unlink()
    assert run(cli, "fleet", "paused").stdout == baseline.stdout


def test_outer_unlock_and_rollback(checkout, sink, monkeypatch, tmp_path):
    import fcntl
    import board_core

    state.init("test/fixture")
    (tmp_path / "board").mkdir()
    sink()
    original_send = shadow.send
    def check_unlock(row):
        for lock in (tmp_path / "board/lock", tmp_path / "fleet.lock"):
            with lock.open("a") as f:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        original_send(row)
    monkeypatch.setattr(shadow, "send", check_unlock)
    with state.board_lock(tmp_path):
        with state.transaction() as d:
            d["requests"]["DO_NOT_LOG"] = "DO_NOT_LOG"
        board_core.write_atomic(tmp_path / "board/state-DO_NOT_LOG.json", '{"text":"DO_NOT_LOG"}')
        assert not sink()
    fleet_change, board = sink()
    assert fleet_change["source"] == "fleet" and board["store"] == "state"
    assert fleet_change["after"]["requests"] == 1 and fleet_change["before"]["requests"] == 0
    assert fleet_change["bytes"] == state.path().stat().st_size
    assert fleet_change["order_ns"] <= board["order_ns"]
    assert set(fleet_change["locks"]) == {"fleet","board"}
    with pytest.raises(RuntimeError), state.transaction() as d:
        d["seats"].clear()
        raise RuntimeError
    with mail.locked() as data, mail.database(data,create=True):
        pass
    sink()
    with pytest.raises(RuntimeError), mail.locked() as data, mail.database(data) as db:
        db.execute("DELETE FROM identity")
        raise RuntimeError
    assert not sink()
    with pytest.raises(OSError), state.transaction() as d:
        monkeypatch.setattr(os, "replace", lambda *args: (_ for _ in ()).throw(OSError()))
    assert not sink()


def test_concurrent_replacement_and_duplicate_receipts(fleet, sink):  # noqa: F811
    fleet("c","send","--seat","i","--key","brief","DO_NOT_LOG")
    rows=sink()
    assert [row["source"] for row in rows if row["kind"]=="change"] == ["fleet","inbox"]
    assert rows[2]["bytes"]==10 and rows[2]["messages"][0]["op"]=="keyed"
    def replace(body):
        return fleet("c","send","--seat","i","--key","brief","--replace",1,body,rc=None)
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(replace,["DO_NOT_LOG1","DO_NOT_LOG2"])) == [0,1]
    rows=sink()
    committed, = [row for row in rows if row["kind"]=="change"]
    assert committed["messages"][0]["prior"] == 1 and committed["locks"]["fleet"]["wait_ns"]>=0
    assert [row["exit"] for row in rows if row["kind"]=="end" and row["id"]==committed["id"]] == [0]
    for args,op in [(("inbox",),"read"),(("inbox",),None),(("ack",2),"ack"),(("ack",2),None)]:
        fleet("i",*args)
        changes=[row for row in sink() if row["kind"]=="change"]
        assert [row["messages"][0]["op"] for row in changes] == ([op] if op else [])


def test_landing_duplicate_and_refusal(checkout, sink, tmp_path):
    demo = Fleet(tmp_path)
    demo.enqueue(7)
    start, fleet_row, landing, end = sink()
    assert start["op"]=="landing enqueue" and fleet_row["after"]["queued"]==1
    assert landing["source"]=="landing" and landing["pr"]==7 and len(landing["head"])==40
    assert start["id"]==fleet_row["id"]==landing["id"]==end["id"]
    demo.enqueue(7)
    _, fleet_row, _, _ = sink()
    assert fleet_row["before"]==fleet_row["after"]
    demo.run("owner-b","enqueue","--pr","7","--head","a"*40,rc=1)
    start,end=sink()
    assert end["exit"]==1


def test_verified_tag_uses_existing_bridge(tmp_path, monkeypatch, sink):
    from test_activity_hooks import authority, post

    env = authority(tmp_path, monkeypatch, capture=False)
    sink()
    result = post(tmp_path, env, "stand-down")
    assert result.returncode == 0 and result.stdout == "1\n"
    records = sink()
    assert "REDACT_THIS_PRIVATE_BODY" not in str(records)
    tag, = [r for r in records if r.get("source") == "forge"]
    assert (tag["op"],tag["target"],tag["comment"])==("tag",7,1)


def test_board_landing_files_and_duplicate_delete(checkout,sink,tmp_path):
    import board_core
    directory = tmp_path/"board"
    directory.mkdir()
    with state.board_lock(tmp_path):
        land = directory/"land-DO_NOT_LOG.json"
        board_core.write_atomic(land,'{"step":"DO_NOT_LOG","done":0}')
        board_core.write_atomic(directory/"landed-DO_NOT_LOG.json","[7]")
        board_core.write_atomic(directory/"merge-turn.json",'{"lane":"DO_NOT_LOG"}')
        board_core.remove(land,missing_ok=True)
        board_core.remove(land,missing_ok=True)
        assert not sink()
    rows=sink()
    assert [row["store"] for row in rows]==["land","landed","merge-turn.json","land"]
    assert rows[0]["done"]==0 and rows[1]["count"]==1 and rows[-1]["action"]=="delete"
    assert all("board" in row["locks"] for row in rows)


def test_uv_interpreter_grandchild_finishes_launcher_call(checkout, sink, monkeypatch):
    cli, _ = checkout
    state.init("test/fixture")
    sink()
    # The package manager and uv each wait for their child. Neither PID reaches board.py.
    uv = cli.parent / "uv"
    uv.write_text(
        "#!/bin/bash\n"
        '[[ $1 == run && $2 == --script ]] || exit 95\n'
        'shift 2\n'
        f'"/bin/bash" -c \'"$@" && exit 0\' bash "{sys.executable}" "$@"\n'
        'exit $?\n'
    )
    uv.chmod(0o700)
    monkeypatch.setenv("PATH", str(cli.parent) + os.pathsep + os.environ["PATH"])
    result = run(cli, "board", "landing", "show")
    assert result.returncode == 0, result.stderr
    start, end = sink()
    assert start["entry"] == "launcher" and start["op"] == "landing show"
    assert start["id"] == end["id"] and end["exit"] == 0


@pytest.mark.parametrize("case", ["mode", "owner", "symlink", "long"])
def test_directory_rejection(sink, monkeypatch, case):
    directory = Path(os.environ["AOS_CLI_SHADOW"])
    if case == "mode":
        directory.chmod(0o750)
    elif case == "owner":
        other = os.geteuid() + 1
        monkeypatch.setattr(os, "geteuid", lambda: other)
    elif case == "symlink":
        link = directory / "alias"
        link.symlink_to(directory, target_is_directory=True)
        monkeypatch.setenv("AOS_CLI_SHADOW", str(link))
    else:
        # Same reachable socket, but the encoded path is too long for portable delivery.
        monkeypatch.setenv("AOS_CLI_SHADOW", str(directory) + "/." * 60)
    attempts = []
    monkeypatch.setattr(socket, "socket", lambda *args: attempts.append(args))
    shadow.send(dict(kind="start"))
    assert not attempts and not sink()


def test_sender_runtime_error_preserves_commit(checkout, sink, monkeypatch):
    state.init("test/fixture")
    sink()
    attempts = []

    def broken(*args):
        attempts.append(args)
        raise RuntimeError("broken socket")

    with monkeypatch.context() as patch:
        patch.setattr(socket, "socket", broken)
        with state.transaction() as data:
            data["requests"]["probe"] = "committed"
    assert len(attempts) == 1 and not sink()
    assert state.read()["requests"]["probe"] == "committed"
    shadow.send(dict(kind="start"))
    assert sink()[0]["lost"] >= 1


def test_verified_board_tag_action_and_destination(tmp_path, monkeypatch, sink):
    from test_activity_hooks import authority, post

    lane, other = "private-east", "private-west"
    destinations = []
    for action, args, target, related in [
        ("directive", ["--lane", lane], lane, None),
        ("lane-report", ["--lane", lane], lane, None),
        ("directive", ["--lane", other], other, None),
        ("issue-claim", ["--pr", "81"], None, 81),
    ]:
        # Only the reporting coordinator is bound to a lane.
        env = authority(tmp_path, monkeypatch, role="pr-director" if action == "directive" else "pr-coordinator",
                        lane=lane if action == "lane-report" else None, capture=False)
        sink()
        result = post(tmp_path, env, action, *args)
        assert result.returncode == 0, result.stderr
        rows = sink()
        assert not any(text in str(rows) for text in (lane, other, "REDACT_THIS_PRIVATE_BODY"))
        tag, = [row for row in rows if row.get("source") == "forge"]
        assert (tag["target"], tag["comment"], tag["action"]) == (7, 1, action)
        assert tag["target_lane"] == shadow.token(target) and tag["related_pr"] == related
        if target:
            destinations.append((tag["action"], tag["target_lane"]))
    assert len(set(destinations)) == 3
    shadow.verified("tag", "7", "DO_NOT_LOG", "1", "", "DO_NOT_LOG", "DO_NOT_LOG")
    unknown, = sink()
    assert unknown["action"] is None and unknown["related_pr"] is None


def test_review_result_commits_and_retries(tmp_path, monkeypatch, sink):
    from test_aos_review import Example, HEAD
    import aos_review

    fixture = Example(tmp_path)
    fixture.plan()
    sink()
    # Fail the actual fleet replacement after the first result has been staged.
    with monkeypatch.context() as patch:
        patch.chdir(tmp_path)
        for name, value in dict(AOS_AGENT="reader", AOS_SKILL="pr-reviewer", AOS_EXECUTION="e-reader",
                                AOS_RUNTIME="unknown", CLAUDE_CODE_SESSION_ID="reader", AOS_DIR=str(tmp_path),
                                PATH=f"{tmp_path}:{os.environ['PATH']}").items():
            patch.setenv(name, value)

        def fail_replace(src, dst):
            assert Path(dst) == fixture.file
            assert "reader" in json.loads(Path(src).read_text())["reviews"]["7"]["results"]
            raise OSError("failed fleet commit")

        patch.setattr(os, "replace", fail_replace)
        with pytest.raises(OSError, match="failed fleet commit"):
            aos_review.main(["attest", "--pr", "7", "--package", "pkg", "--plan", fixture.plan_id, "--verdict", "LGTM"])
    assert not sink() and not fixture.read()["reviews"]["7"]["results"]

    for changed in (True, False):
        assert fixture.approve() == f"ATTESTED|{fixture.plan_id}\n"
        start, fleet_row, result, end = sink()
        assert fleet_row["source"] == "fleet" and fleet_row["before"]["reviews"] == fleet_row["after"]["reviews"] == 1
        assert result["id"] == start["id"] == fleet_row["id"] == end["id"]
        assert (result["source"], result["op"], result["pr"], result["head"]) == ("review", "attest", 7, HEAD)
        assert result["plan"] == shadow.token(fixture.plan_id) and result["reviewer"] == shadow.token("reader")
        assert result["verdict"] == "LGTM" and result["changed"] is changed
        assert fixture.plan_id not in str(result) and "reader" not in str(result)
    fixture.run("reader", "attest", "--verdict", "BLOCKS", "--finding", "DO_NOT_LOG", rc=1)
    assert not any(r["kind"] == "change" for r in sink())


def test_machine_alias_and_internal_id_have_separate_fields(checkout, sink, monkeypatch):
    cli, _ = checkout
    monkeypatch.setenv("AOS_MACHINE_ALIAS", "private-alias")
    state.init("test/fixture")
    row, = sink()
    assert row["machine_id"] == shadow.token(state.read()["machine"])
    assert "machine" not in row and "machine_alias" not in row
    assert run(cli, "fleet", "paused").returncode == 0
    start, _ = sink()
    assert start["machine_alias"] == shadow.token("private-alias")
    assert "machine" not in start and "machine_id" not in start
