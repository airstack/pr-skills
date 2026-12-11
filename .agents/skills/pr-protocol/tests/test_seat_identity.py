"""The seat identity record (#103): under T3, a READ reads `AOS_AGENT` and `AOS_SKILL` from it when both are unset.

A post or write never reads it: in Claude Code a subagent has its parent's thread id, session id and parent process,
so a subagent that exported nothing would act as its parent. Writes need both exported, as before. The record holds
the harness session id: another session's record (a crash left it) is ignored.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
SEATS = SCRIPTS / "aos_seats.py"
sys.path.insert(0, str(SCRIPTS))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import aos_models  # noqa: E402
import aos_seats  # noqa: E402
from merge_land_harness import _result  # noqa: E402
from test_aos_tag_usage import _FAKE_GH  # noqa: E402
from test_board import World, act  # noqa: E402

AGENT = "co-1[pr-coordinator|opus:high]@box"
# A child's thread id, in the form T3 gives it: `:` and `%` in it.
CHILD = "thread:delegated-task:command%3Amcp%3Ax%3Adelegate-task%3A1234"
SESSION = "sess-1"
IDENTITY_VARS = ("AOS_AGENT", "AOS_SKILL", "T3CODE_THREAD_ID", "CLAUDE_CODE_SESSION_ID", "CLAUDECODE", "AOS_RUNTIME")


def env_of(thread: str | None, session: str | None = SESSION, **extra: str) -> dict[str, str]:
    """The environment of a Claude Code shell: this thread and session, nothing exported."""
    env = {k: v for k, v in os.environ.items() if k not in IDENTITY_VARS}
    env["AOS_RUNTIME"] = "claude"
    if thread:
        env["T3CODE_THREAD_ID"] = thread
    if session:
        env["CLAUDE_CODE_SESSION_ID"] = session
    env.update(extra)
    return env


def seats(*args: str, thread: str | None = CHILD, session: str | None = SESSION, **extra) -> subprocess.CompletedProcess:
    return subprocess.run([str(SEATS), *args], capture_output=True, text=True, env=env_of(thread, session, **extra))


def record(agent: str = AGENT, skill: str = "pr-coordinator", thread: str = CHILD, session: str = SESSION) -> None:
    out = seats("identity", "set", agent, skill, thread=thread, session=session)
    assert out.returncode == 0, out.stdout + out.stderr


# --- the record ------------------------------------------------------------------------------------------------


def test_a_seat_records_its_identity_once_and_reads_it_back():
    assert seats("identity").returncode == 1  # no record yet
    out = seats("identity", "set", AGENT, "pr-coordinator")
    assert (out.returncode, out.stdout.strip()) == (0, f"IDENTITY|set|skill=pr-coordinator|lane=-|agent={AGENT}")
    assert json.loads(aos_seats.identity_path(CHILD).read_text())["session"] == SESSION
    out = seats("identity")
    assert (out.returncode, out.stdout.strip()) == (0, f"IDENTITY|skill=pr-coordinator|lane=-|agent={AGENT}")
    assert seats("identity", thread="other").returncode == 1  # the record is per thread
    # #125: a coordinator records its lane too, for `pick --use`; a bad lane is a usage error.
    out = seats("identity", "set", AGENT, "pr-coordinator", "--replace", "--lane", "dev")
    assert out.stdout.strip() == f"IDENTITY|set|skill=pr-coordinator|lane=dev|agent={AGENT}"
    assert seats("identity").stdout.strip() == f"IDENTITY|skill=pr-coordinator|lane=dev|agent={AGENT}"
    assert seats("identity", "set", AGENT, "pr-coordinator", "--lane", "Bad Lane").returncode == 2
    assert seats("identity", "set", AGENT, "pr-coordinator", "--lane").returncode == 2


def test_another_sessions_record_is_ignored_and_replaced():
    # A crash left the record: a later session in the same thread must not inherit its role.
    record()
    assert seats("identity", session="sess-2").returncode == 1
    env = env_of(CHILD, session="sess-2")
    aos_seats.fill_identity(env)
    assert "AOS_AGENT" not in env
    # The new session records its own role over the stale one, with no --replace.
    record("dir-1[pr-director|opus:high]@box", "pr-director", session="sess-2")
    assert seats("identity", session="sess-2").stdout.strip() == (
        "IDENTITY|skill=pr-director|lane=-|agent=dir-1[pr-director|opus:high]@box")


def test_with_no_session_id_there_is_no_record():
    out = seats("identity", "set", AGENT, "pr-coordinator", session=None)
    assert out.returncode == 1 and "no session id" in out.stdout
    record()
    assert seats("identity", session=None).returncode == 1


def test_without_t3_there_is_no_record():
    out = seats("identity", "set", AGENT, "pr-coordinator", thread=None)
    assert out.returncode == 1 and "t3=no" in out.stdout
    assert seats("identity", thread=None).returncode == 1


@pytest.mark.parametrize("agent,skill", [("co-1", "pr-coordinator"), (AGENT, "pr coordinator"),
                                          ("co-1[x]@b-->", "pr-coordinator"), (AGENT, "pr-director")])
def test_a_bad_signature_or_skill_is_refused(agent, skill):
    out = seats("identity", "set", agent, skill)
    assert out.returncode == 1 and out.stdout.startswith("IDENTITY|refused|")
    assert seats("identity").returncode == 1


def test_a_read_in_its_parents_thread_cannot_take_the_parents_record():
    record()
    out = seats("identity", "set", "rs-1[pr-review-subagent|opus:low]@box", "pr-review-subagent")
    assert out.returncode == 1 and "IDENTITY|refused|" in out.stdout
    assert "a subagent must export instead" in out.stdout and "--replace" not in out.stdout
    assert seats("identity").stdout.strip() == f"IDENTITY|skill=pr-coordinator|lane=-|agent={AGENT}"
    record("co-2[pr-coordinator|opus:high]@box")  # the same role may record a new signature
    director = "dir-1[pr-director|opus:high]@box"
    assert seats("identity", "set", director, "pr-director", "--replace").returncode == 0
    assert seats("identity").stdout.strip() == f"IDENTITY|skill=pr-director|lane=-|agent={director}"


def test_a_record_whose_signature_names_another_role_is_no_identity():
    record()
    path = aos_seats.identity_path(CHILD)
    path.write_text(path.read_text().replace('"skill": "pr-coordinator"', '"skill": "pr-director"'))
    assert seats("identity").returncode == 1


def test_a_broken_record_is_an_instrument_read_and_fill_fails_open():
    record()
    aos_seats.identity_path(CHILD).write_text("{not json")
    assert seats("identity").returncode == 2
    env = env_of(CHILD)
    aos_seats.fill_identity(env)
    assert "AOS_AGENT" not in env and "AOS_SKILL" not in env


def test_usage_is_exit_2():
    assert seats("identity", "set", AGENT).returncode == 2
    assert seats("whoami").returncode == 2


def test_fill_is_all_or_nothing_and_only_under_t3():
    record()
    env = env_of(CHILD)
    aos_seats.fill_identity(env)
    assert (env["AOS_AGENT"], env["AOS_SKILL"]) == (AGENT, "pr-coordinator")
    # One exported, one not: no fill, so a subagent's own signature never mixes with its parent's skill.
    mine = "rs-1[pr-review-subagent|opus:low]@box"
    env = env_of(CHILD, AOS_AGENT=mine)
    aos_seats.fill_identity(env)
    assert env["AOS_AGENT"] == mine and "AOS_SKILL" not in env
    env = env_of(CHILD, AOS_T3="0")  # T3 off: no record is read, whatever the thread id says
    aos_seats.fill_identity(env)
    assert "AOS_AGENT" not in env


# --- reads use the record ----------------------------------------------------------------------------------


def test_pick_reads_its_own_model_from_the_record(monkeypatch):
    record()
    for k, v in env_of(CHILD).items():
        monkeypatch.setenv(k, v)
    for k in ("AOS_AGENT", "AOS_SKILL"):
        monkeypatch.delenv(k, raising=False)
    assert aos_models.self_model_from_env() == "opus"
    monkeypatch.setenv("AOS_SKILL", "pr-review-subagent")  # one exported: the record is not read
    assert aos_models.self_model_from_env() == ""
    monkeypatch.delenv("AOS_SKILL")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "sess-2")  # another session's record
    assert aos_models.self_model_from_env() == ""


# For World.run, which builds the rest of the environment: this thread and session, nothing exported.
SEAT = {"AOS_RUNTIME": "claude", "T3CODE_THREAD_ID": CHILD, "CLAUDE_CODE_SESSION_ID": SESSION, "AOS_AGENT": "",
        "AOS_SKILL": ""}


@pytest.fixture
def world(tmp_path):
    w = World(tmp_path)
    w.data["comments"]["500"] = [act(2, "register", agent="co-a", lane="a")]
    return w


def test_board_inbox_keys_its_cursor_by_the_recorded_signature(world):
    record("co-a[pr-coordinator|m:e]@box", "pr-coordinator")
    proc = world.run("inbox", "--lane", "a", env=SEAT)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert (world.home / "board" / "state-lane-a-co-a.json").exists()


# --- writes never do ---------------------------------------------------------------------------------------


def _tag(tmp_path: Path, action: str = "hold", **extra: str) -> subprocess.CompletedProcess:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "gh").write_text(_FAKE_GH)
    (bin_dir / "gh").chmod(0o755)
    body = tmp_path / "body.txt"
    body.write_text("an act\n")
    env = env_of(CHILD, PATH=f"{bin_dir}:{os.environ['PATH']}", FAKE_GH_STORE=str(tmp_path / "posted"), **extra)
    lane = ["--lane", "a"] if action == "directive" else []
    return subprocess.run(["bash", str(SCRIPTS / "aos-tag.sh"), "1", action, *lane, "--body-file", str(body)],
                          env=env, capture_output=True, text=True, cwd=tmp_path)  # fmt: skip


@pytest.mark.parametrize("action", ["hold", "directive"])
def test_aos_tag_refuses_with_no_export_even_with_a_record(tmp_path, action):
    record()
    proc = _tag(tmp_path, action)
    assert proc.returncode == 2 and "AOS_AGENT unset" in proc.stderr
    assert not (tmp_path / "posted").exists()
    proc = _tag(tmp_path, action, AOS_AGENT=AGENT, AOS_SKILL="pr-coordinator")  # exported: it posts
    assert proc.returncode == 0, proc.stderr


def test_merge_land_refuses_with_no_export_even_with_a_record(land, monkeypatch):
    monkeypatch.setenv("AOS_RUNTIME", "claude")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    record("m-1[pr-merger|test:x]@h", "pr-merger", thread="t-main")
    clear = (0, "GUARD|clear|T3 does not settle this project's threads on merge")
    proc, out, _, _ = land(t3=clear, identity_env=False)
    assert proc.returncode == 2 and "AOS_AGENT is not set" in _result(out), out


def test_board_writes_read_only_what_is_exported(world):
    record("co-a[pr-coordinator|m:e]@box", "pr-coordinator")
    bare = SEAT
    # ack: the cursor of the exported signature, as before; none exported keys "anon", never the record's.
    assert world.run("ack", "5", "--lane", "a", env=bare).stdout.strip() == "ACK|5"
    assert not (world.home / "board" / "state-lane-a-co-a.json").exists()
    assert (world.home / "board" / "state-lane-a-anon.json").exists()
    # merge-turn: a subagent with no export cannot release its parent's turn.
    holder = dict(bare, AOS_AGENT="co-a[pr-coordinator|m:e]@box", AOS_SKILL="pr-coordinator")
    assert world.run("merge-turn", "take", "--lane", "a", "--prs", "20", env=holder).returncode == 0
    proc = world.run("merge-turn", "release", "--lane", "a", env=bare)
    assert proc.returncode == 1 and proc.stdout.startswith("MERGE-TURN|not-yours"), proc.stdout
    # A take with no export is not the record's agent.
    world.run("merge-turn", "release", "--lane", "a", env=holder)
    assert world.run("merge-turn", "take", "--lane", "b", env=bare).returncode == 0
    assert "agent=co-a" not in world.run("merge-turn", "show").stdout


def test_main_red_set_is_a_write_and_reads_no_record(tmp_path):
    record("dir-1[pr-director|opus:high]@box", "pr-director")
    proc = subprocess.run([sys.executable, str(SCRIPTS / "board.py"), "main-red", "set", "--note", "x"],
                          env=env_of(CHILD, AOS_BOARD_HOME=str(tmp_path), GH_REPO="acme/w"),
                          capture_output=True, text=True, cwd=tmp_path)  # fmt: skip
    assert proc.stdout.startswith("REFUSED|"), proc.stdout
