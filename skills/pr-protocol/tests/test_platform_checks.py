# ruff: noqa: F811 — the `env` fixture comes from test_aos_seats, and tests take it by name
"""Offline checks that run on every supported OS: linked worktree paths, hook ancestry, process identity, process
reuse and termination, the unverified fallback and the cooperative board watch stop.

Linux reads `/proc`. macOS and Windows have no process reader: a record there has no verified process, so it stays
"unverified" while it is new and never counts as live. A fake platform runs each branch on every OS."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from test_aos_seats import COMPACTION, SCRIPTS, env, hook, notice, record, seat  # noqa: F401

sys.path.insert(0, str(SCRIPTS))
import aos_env  # noqa: E402
import aos_seatrec as seats  # noqa: E402

# board_core reads the fleet config at import, before the conftest names the fixture config.
_named = os.environ.get("AOS_PR_SKILLS_ENV")
os.environ["AOS_PR_SKILLS_ENV"] = str(Path(__file__).with_name("fixture.pr-skills.env"))
try:
    import board_core  # noqa: E402
    import board_watch  # noqa: E402
finally:
    if _named is None:
        del os.environ["AOS_PR_SKILLS_ENV"]
    else:
        os.environ["AOS_PR_SKILLS_ENV"] = _named

LINUX = sys.platform.startswith("linux")
needs_git = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def ago(minutes: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


def same(a, b) -> bool:
    """One path, after symlinks (macOS /var) and short names (Windows RUNNER~1)."""
    return Path(a).resolve() == Path(b).resolve()


def git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return out.stdout.strip()


@pytest.fixture
def linked(tmp_path: Path, monkeypatch) -> dict:
    """A primary checkout and a worktree that `git worktree add` linked to it."""
    for k in ("AOS_PR_SKILLS_ENV", "AOS_SKILLS_LOCK", "AOS_DIR", "AOS_BOARD_HOME"):
        monkeypatch.delenv(k, raising=False)
    primary, tree = tmp_path / "primary", tmp_path / "tree"
    primary.mkdir()
    git(primary, "init", "-q")
    git(primary, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "--allow-empty", "-m", "x")
    git(primary, "worktree", "add", "-q", "-b", "tree", str(tree))
    return {"primary": primary, "tree": tree}


def lock(root: Path, tag: str) -> None:
    p = root / ".aos-pr-skills" / "config" / "pr-skills.lock"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"# pr-skills lock\nupstream x\ntag {tag}\ncommit abc\n")


# --- linked worktree paths -----------------------------------------------


@needs_git
def test_a_linked_worktree_resolves_its_primary_checkout_without_git(linked):
    primary, tree = linked["primary"], linked["tree"]
    deep = tree / "a" / "b"
    deep.mkdir(parents=True)
    assert same(aos_env.checkout_root(deep), tree)
    assert same(aos_env.primary_root(deep), primary)
    assert same(aos_env.primary_root(primary), primary)
    assert [p.resolve() for p in seats.worktrees(primary)] == [tree.resolve()]


@needs_git
def test_a_linked_worktree_reads_files_only_the_primary_has(linked):
    primary, tree = linked["primary"], linked["tree"]
    cfg = primary / ".aos-pr-skills" / "config"
    cfg.mkdir(parents=True)
    (cfg / "pr-skills.env").write_text('AOS_DIR=".aos-pr-skills/state"\n')
    lock(primary, "v0.9.0")
    assert same(aos_env.env_file(tree), cfg / "pr-skills.env")
    assert same(aos_env.lock_file(tree), cfg / "pr-skills.lock")
    assert same(aos_env.primary_file(tree, ".aos-pr-skills/config/config.local.json"),
                cfg / "config.local.json")  # fmt: skip
    # The tree's own committed copy wins once it exists.
    lock(tree, "v0.8.0")
    assert same(aos_env.lock_file(tree), tree / ".aos-pr-skills" / "config" / "pr-skills.lock")


@needs_git
def test_stale_trees_names_a_real_linked_worktree(linked):
    lock(linked["primary"], "v0.9.0")
    lock(linked["tree"], "v0.8.3")
    lines = seats.stale_trees(linked["tree"])
    assert len(lines) == 1, lines
    _, _, path, older, newer = lines[0].split("|")
    assert same(path, linked["tree"]) and "\\" not in path
    assert (older, newer) == ("tree=v0.8.3", "primary=v0.9.0")


@needs_git
def test_the_board_home_of_a_linked_worktree_is_the_primary_checkouts(linked, monkeypatch):
    monkeypatch.chdir(linked["tree"])
    assert same(board_core.home(create=False), aos_env.aos_dir(linked["primary"]))


def test_relative_worktree_links_resolve(tmp_path):
    """Git can write both links as relative paths (`worktree.useRelativePaths`)."""
    primary, tree = tmp_path / "primary", tmp_path / "tree"
    gitdir = primary / ".git" / "worktrees" / "tree"
    gitdir.mkdir(parents=True)
    tree.mkdir()
    (gitdir / "commondir").write_text("../..\n")
    (gitdir / "gitdir").write_text("../../../../tree/.git\n")
    (tree / ".git").write_text("gitdir: ../primary/.git/worktrees/tree\n")
    assert same(aos_env.primary_root(tree), primary)
    assert [p.resolve() for p in seats.worktrees(primary)] == [tree.resolve()]


@needs_git
def test_the_hook_in_a_linked_worktree_applies_the_primarys_limits(env, linked):
    cfg = linked["primary"] / ".aos-pr-skills" / "config" / "config.json"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(json.dumps({"schema": 1, "roles": {}, "compaction": COMPACTION}))
    env["repo"] = linked["tree"]
    base = seat(env, 1200)
    rec = record(env)
    assert (rec["compactAt"], rec["maxAt"], rec["cwd"]) == (1000, 1500, str(linked["tree"]))
    assert "compact point" in notice(hook("stop", base))
    if LINUX:
        assert rec["pid"] == os.getpid()  # the hook ran under this process with no shell between
    else:
        assert "pid" not in rec and "pidStart" not in rec


# --- hook ancestry -------------------------------------------------------


def fake_reader(monkeypatch, table: dict[int, tuple[str, int, int]]) -> None:
    monkeypatch.setattr(seats, "_proc_stat", lambda pid: table.get(pid))


@pytest.mark.parametrize("names", [("bash", "sh"), ("/bin/zsh", "dash"), ("PWSH.EXE", "cmd.exe"), ("fish", "ksh")])
def test_the_walk_skips_shells_and_stops_at_the_harness(monkeypatch, names):
    fake_reader(monkeypatch, {10: (names[0], 9, 1), 9: (names[1], 8, 2), 8: ("claude", 1, 77)})
    assert seats.harness_process(10) == (8, 77)


def test_the_walk_gives_up_on_a_deep_shell_chain_or_a_gone_parent(monkeypatch):
    chain = {10 - i: ("sh", 9 - i, i) for i in range(seats.WALK_STEPS)}
    fake_reader(monkeypatch, {**chain, 10 - seats.WALK_STEPS: ("claude", 1, 77)})
    assert seats.harness_process(10) is None  # the harness is one step too far
    fake_reader(monkeypatch, {10: ("bash", 9, 1)})
    assert seats.harness_process(10) is None  # the parent ended during the walk


def test_a_real_child_finds_its_parent_only_where_a_reader_exists():
    code = "import aos_seatrec, json; print(json.dumps(aos_seatrec.harness_process()))"
    out = subprocess.run([sys.executable, "-c", code], cwd=SCRIPTS, capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    found = json.loads(out.stdout)
    if LINUX:
        assert found == [os.getpid(), seats._proc_stat(os.getpid())[2]]
    else:
        assert found is None


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_without_a_reader_the_stamp_drops_an_old_pid(monkeypatch, platform):
    monkeypatch.setattr(sys, "platform", platform)
    assert seats._proc_stat(os.getpid()) is None
    rec = {"pid": 123, "pidStart": 456}
    seats.stamp(rec)
    assert rec == {}


# --- process identity, reuse and termination ------------------------------


@pytest.fixture
def no_signal(monkeypatch):
    """A state read must never signal: on Windows `os.kill` ends the process."""
    monkeypatch.setattr(os, "kill", lambda *_: pytest.fail("a state read sent a signal"))


def test_linux_identity_covers_reuse_and_termination(monkeypatch, no_signal):
    monkeypatch.setattr(sys, "platform", "linux")
    fake_reader(monkeypatch, {500: ("claude", 1, 42)})
    assert seats.state({"pid": 500, "pidStart": 42, "updated": ago(600)}) == "live"
    assert seats.state({"pid": 500, "pidStart": 41, "updated": ago(0)}) == "gone"  # a reused id
    assert seats.state({"pid": 501, "pidStart": 42, "updated": ago(0)}) == "gone"  # ended
    assert seats.state({"updated": ago(29)}) == "unverified"
    assert seats.state({"updated": ago(31)}) == "gone"


@pytest.mark.parametrize("platform", ["darwin", "win32"])
def test_without_a_reader_a_record_is_never_live(monkeypatch, no_signal, platform):
    monkeypatch.setattr(sys, "platform", platform)
    fake_reader(monkeypatch, {500: ("claude", 1, 42)})  # even a reader that answers is not consulted
    assert seats.state({"pid": 500, "pidStart": 42, "updated": ago(1)}) == "unverified"
    assert seats.state({"pid": 500, "pidStart": 42, "updated": ago(31)}) == "gone"
    assert seats.state({"updated": ago(29)}) == "unverified"


def test_a_real_child_process_through_reuse_and_termination(monkeypatch):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        st = seats._proc_stat(child.pid)
        start = st[2] if st else 0
        assert (st is not None) == LINUX
        rec = {"pid": child.pid, "pidStart": start, "updated": ago(1)}
        with monkeypatch.context() as m:
            m.setattr(os, "kill", lambda *_: pytest.fail("a state read sent a signal"))
            assert seats.state(rec) == ("live" if LINUX else "unverified")
            assert seats.state({**rec, "pidStart": start + 1}) == ("gone" if LINUX else "unverified")
    finally:
        child.terminate()
        child.wait(timeout=30)
    with monkeypatch.context() as m:
        m.setattr(os, "kill", lambda *_: pytest.fail("a state read sent a signal"))
        assert seats.state(rec) == ("gone" if LINUX else "unverified")
        assert seats.state({**rec, "updated": ago(31)}) == "gone"


# --- the unverified fallback ----------------------------------------------


@pytest.mark.parametrize("platform,want", [("linux", "live"), ("darwin", "unverified"), ("win32", "unverified")])
def test_another_session_is_live_only_with_a_reader(tmp_path, monkeypatch, no_signal, platform, want):
    monkeypatch.setattr(sys, "platform", platform)
    fake_reader(monkeypatch, {500: ("claude", 1, 42)})
    for s in ("s1", "s2"):
        (tmp_path / f"{s}.json").write_text(json.dumps(
            {"session": s, "thread": "kid", "role": "pr-director", "pid": 500, "pidStart": 42, "updated": ago(1)}))
    assert seats.others_in_thread(tmp_path, "kid", "s1") == [("s2", want)]
    line = "SEAT|duplicate|thread=kid|role=pr-director|sessions=s1,s2"
    assert seats.duplicates(tmp_path) == [line if want == "live" else line + "|unverified"]


def test_the_hook_reports_a_second_session_by_what_this_os_can_verify(env):
    base = seat(env, 1200)
    st = seats._proc_stat(os.getpid())
    other = {"session": "s9", "thread": "kid", "role": "pr-director", "updated": ago(1),
             "pid": os.getpid(), "pidStart": st[2] if st else 1}  # fmt: skip
    (env["seats"] / "s9.json").write_text(json.dumps(other))
    text = notice(hook("stop", base))
    if LINUX:
        assert "Another session (s9) is live in this thread" in text and "do not compact" in text
    else:
        assert "Another session (s9) wrote a record for this thread in the last 30 minutes" in text
        assert "is live" not in text


# --- the cooperative board watch stop -------------------------------------

HOLDER = """import json, os, sys, time
from pathlib import Path
import aos_seatrec, board_watch
board = Path(os.environ["AOS_BOARD_HOME"]) / "board"
board.mkdir(parents=True, exist_ok=True)
f = open(board / "watch.lock", "a+")
assert aos_seatrec.acquire(f.fileno())
(board / "watch.json").write_text(json.dumps({"pid": os.getpid(), "instance": sys.argv[1]}))
print("held", flush=True)
end = time.monotonic() + 20
while time.monotonic() < end:
    if board_watch._requested(sys.argv[2]):
        print("yielded", flush=True)
        sys.exit(6)
    time.sleep(0.05)
sys.exit(0)
"""


def hold(tmp_path: Path, listed: str, own: str) -> subprocess.Popen:
    e = {**os.environ, "AOS_BOARD_HOME": str(tmp_path)}
    p = subprocess.Popen([sys.executable, "-c", HOLDER, listed, own], cwd=SCRIPTS, env=e, stdout=subprocess.PIPE,
                         text=True)  # fmt: skip
    assert p.stdout.readline().strip() == "held"
    return p


@pytest.fixture
def watch_home(tmp_path, monkeypatch):
    monkeypatch.setenv("AOS_BOARD_HOME", str(tmp_path))
    return board_watch


def test_takeover_stops_only_the_matching_instance_across_processes(tmp_path, watch_home, monkeypatch):
    p = hold(tmp_path, "a" * 32, "a" * 32)
    try:
        with monkeypatch.context() as m:
            m.setattr(os, "kill", lambda *_: pytest.fail("takeover sent a signal"))
            f = watch_home._take(True)
        assert f is not None
        f.close()
        assert p.wait(timeout=30) == 6 and p.stdout.read().strip() == "yielded"
    finally:
        p.kill()


def test_takeover_never_stops_a_holder_whose_record_names_another_instance(tmp_path, watch_home, monkeypatch):
    p = hold(tmp_path, "b" * 32, "c" * 32)  # stale watch.json: the live holder is another instance
    try:
        real = watch_home.time.sleep
        # Short real waits: a holder that wrongly yields would free the lock while _take still polls.
        monkeypatch.setattr(watch_home.time, "sleep", lambda _: real(0.02))
        monkeypatch.setattr(os, "kill", lambda *_: pytest.fail("takeover sent a signal"))
        assert watch_home._take(True) is None
        monkeypatch.undo()
        assert p.poll() is None  # still running
    finally:
        p.kill()
        p.wait(timeout=30)
