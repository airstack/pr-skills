"""The seat identity record (#103): under T3, scripts read `AOS_AGENT` and `AOS_SKILL` from it when they are unset.

Without T3 there is no record, and a script with no exported identity fails as it did before.
"""

from __future__ import annotations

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

AGENT = "co-1[pr-coordinator|opus:high]@box"
# A child's thread id, in the form T3 gives it: `:` and `%` in it.
CHILD = "thread:delegated-task:command%3Amcp%3Ax%3Adelegate-task%3A1234"


def env_of(thread: str | None, **extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in ("AOS_AGENT", "AOS_SKILL", "T3CODE_THREAD_ID")}
    if thread:
        env["T3CODE_THREAD_ID"] = thread
    env.update(extra)
    return env


def seats(*args: str, thread: str | None = CHILD, **extra: str) -> subprocess.CompletedProcess:
    return subprocess.run([str(SEATS), *args], capture_output=True, text=True, env=env_of(thread, **extra))


def test_a_seat_records_its_identity_once_and_reads_it_back():
    assert seats("identity").returncode == 1  # no record yet
    out = seats("identity", "set", AGENT, "pr-coordinator")
    assert (out.returncode, out.stdout.strip()) == (0, f"IDENTITY|set|skill=pr-coordinator|agent={AGENT}")
    out = seats("identity")
    assert (out.returncode, out.stdout.strip()) == (0, f"IDENTITY|skill=pr-coordinator|agent={AGENT}")
    # Another thread has no record: the record is per thread.
    assert seats("identity", thread="other").returncode == 1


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


def test_a_read_in_its_parents_thread_cannot_take_the_parents_identity():
    assert seats("identity", "set", AGENT, "pr-coordinator").returncode == 0
    out = seats("identity", "set", "rs-1[pr-review-subagent|opus:low]@box", "pr-review-subagent")
    assert out.returncode == 1 and "IDENTITY|refused|" in out.stdout
    assert "a subagent must export instead" in out.stdout and "--replace" not in out.stdout
    assert seats("identity").stdout.strip() == f"IDENTITY|skill=pr-coordinator|agent={AGENT}"
    # The same role may record a new signature; --replace changes the role.
    assert seats("identity", "set", "co-2[pr-coordinator|opus:high]@box", "pr-coordinator").returncode == 0
    director = "dir-1[pr-director|opus:high]@box"
    assert seats("identity", "set", director, "pr-director", "--replace").returncode == 0
    assert seats("identity").stdout.strip() == f"IDENTITY|skill=pr-director|agent={director}"


def test_a_record_whose_signature_names_another_role_is_no_identity():
    assert seats("identity", "set", AGENT, "pr-coordinator").returncode == 0
    path = aos_seats.identity_path(CHILD)
    path.write_text(path.read_text().replace('"skill": "pr-coordinator"', '"skill": "pr-director"'))
    assert seats("identity").returncode == 1
    env = env_of(CHILD)
    aos_seats.fill_identity(env)
    assert "AOS_AGENT" not in env and "AOS_SKILL" not in env


def test_a_broken_record_is_an_instrument_read_and_fill_fails_open(monkeypatch):
    assert seats("identity", "set", AGENT, "pr-coordinator").returncode == 0
    aos_seats.identity_path(CHILD).write_text("{not json")
    assert seats("identity").returncode == 2
    env = env_of(CHILD)
    aos_seats.fill_identity(env)
    assert "AOS_AGENT" not in env and "AOS_SKILL" not in env


def test_usage_is_exit_2():
    assert seats("identity", "set", AGENT).returncode == 2
    assert seats("whoami").returncode == 2


def test_fill_is_all_or_nothing_and_only_under_t3():
    assert seats("identity", "set", AGENT, "pr-coordinator").returncode == 0
    env = env_of(CHILD)
    aos_seats.fill_identity(env)
    assert (env["AOS_AGENT"], env["AOS_SKILL"]) == (AGENT, "pr-coordinator")
    # One exported, one not: no fill, so a subagent's own signature never mixes with its parent's skill.
    mine = "rs-1[pr-review-subagent|opus:low]@box"
    env = env_of(CHILD, AOS_AGENT=mine)
    aos_seats.fill_identity(env)
    assert env["AOS_AGENT"] == mine and "AOS_SKILL" not in env
    env = env_of(CHILD, AOS_SKILL="pr-review-subagent")
    aos_seats.fill_identity(env)
    assert env["AOS_SKILL"] == "pr-review-subagent" and "AOS_AGENT" not in env
    env = env_of(CHILD, AOS_T3="0")  # T3 off: no record is read, whatever the thread id says
    aos_seats.fill_identity(env)
    assert "AOS_AGENT" not in env


def test_pick_reads_its_own_model_from_the_record(monkeypatch):
    assert seats("identity", "set", AGENT, "pr-coordinator").returncode == 0
    monkeypatch.delenv("AOS_AGENT", raising=False)
    monkeypatch.delenv("AOS_SKILL", raising=False)
    monkeypatch.setenv("T3CODE_THREAD_ID", CHILD)
    assert aos_models.self_model_from_env() == "opus"
    monkeypatch.setenv("AOS_SKILL", "pr-review-subagent")  # one exported: the record is not read
    assert aos_models.self_model_from_env() == ""
    monkeypatch.delenv("AOS_SKILL")
    monkeypatch.setenv("AOS_T3", "0")
    assert aos_models.self_model_from_env() == ""


def _tag(tmp_path: Path, thread: str | None) -> subprocess.CompletedProcess:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "gh").write_text(_FAKE_GH)
    (bin_dir / "gh").chmod(0o755)
    body = tmp_path / "body.txt"
    body.write_text("a hold\n")
    env = env_of(thread, PATH=f"{bin_dir}:{os.environ['PATH']}", FAKE_GH_STORE=str(tmp_path / "posted"))
    return subprocess.run(["bash", str(SCRIPTS / "aos-tag.sh"), "1", "hold", "--body-file", str(body)],
                          env=env, capture_output=True, text=True, cwd=tmp_path)


def test_aos_tag_signs_from_the_record_under_t3(tmp_path):
    assert seats("identity", "set", AGENT, "pr-coordinator").returncode == 0
    proc = _tag(tmp_path, CHILD)
    assert proc.returncode == 0, proc.stderr
    assert f"skill=pr-coordinator agent={AGENT}" in (tmp_path / "posted").read_text().splitlines()[0]


def test_aos_tag_with_one_var_exported_reads_no_record(tmp_path):
    assert seats("identity", "set", AGENT, "pr-coordinator").returncode == 0
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "gh").write_text(_FAKE_GH)
    (bin_dir / "gh").chmod(0o755)
    body = tmp_path / "body.txt"
    body.write_text("a hold\n")
    env = env_of(CHILD, PATH=f"{bin_dir}:{os.environ['PATH']}", FAKE_GH_STORE=str(tmp_path / "posted"),
                 AOS_AGENT="rs-1[pr-review-subagent|opus:low]@box")  # fmt: skip
    proc = subprocess.run(["bash", str(SCRIPTS / "aos-tag.sh"), "1", "hold", "--body-file", str(body)],
                          env=env, capture_output=True, text=True, cwd=tmp_path)  # fmt: skip
    assert proc.returncode == 2 and "AOS_SKILL unset" in proc.stderr
    assert not (tmp_path / "posted").exists()


@pytest.mark.parametrize("thread", [None, "no-record"], ids=["no-t3", "t3-no-record"])
def test_aos_tag_with_no_identity_fails_as_before(tmp_path, thread):
    assert seats("identity", "set", AGENT, "pr-coordinator").returncode == 0  # another thread's record
    proc = _tag(tmp_path, thread)
    assert proc.returncode == 2 and "AOS_AGENT unset" in proc.stderr
    assert not (tmp_path / "posted").exists()


def test_merge_land_reads_the_record_under_t3(land):
    clear = (0, "GUARD|clear|T3 does not settle this project's threads on merge")
    proc, out, _, _ = land(t3=clear, identity_env=False)
    assert proc.returncode == 2 and "AOS_AGENT is not set" in _result(out), out
    assert seats("identity", "set", "m-1[pr-merger|test:x]@h", "pr-merger", thread="t-main").returncode == 0
    proc, out, _, handoff = land(t3=clear, identity_env=False)
    assert proc.returncode == 0, out
    assert "m-1[pr-merger|test:x]@h" in handoff.read_text()


def _board(tmp_path: Path, thread: str | None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / "board.py"), "main-red", "set", "--note", "x"],
                          env=env_of(thread, AOS_BOARD_HOME=str(tmp_path), GH_REPO="acme/w"),
                          capture_output=True, text=True, cwd=tmp_path)


def test_board_reads_the_role_from_the_record_under_t3(tmp_path):
    # `main-red set` is the director's alone: it reads AOS_SKILL.
    assert seats("identity", "set", "dir-1[pr-director|opus:high]@box", "pr-director").returncode == 0
    assert _board(tmp_path, None).stdout.startswith("REFUSED|")
    proc = _board(tmp_path, CHILD)
    assert proc.returncode == 0 and proc.stdout.startswith("MAIN-RED|set|agent=dir-1[pr-director"), proc.stdout
