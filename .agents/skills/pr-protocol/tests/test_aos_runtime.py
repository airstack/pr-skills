"""aos_runtime.py: one detection of the harness and of T3, used by the loader and the scripts (#89)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import aos_runtime as rt  # noqa: E402

CLI = SCRIPTS / "aos_runtime.py"


@pytest.mark.parametrize(
    ("env", "harness", "t3"),
    [
        ({}, "unknown", False),
        ({"CLAUDECODE": "1"}, "claude", False),
        ({"CLAUDECODE": "1", "T3CODE_THREAD_ID": "t-1"}, "claude", True),
        ({"T3CODE_THREAD_ID": ""}, "unknown", False),
        ({"CLAUDECODE": "1", "AOS_RUNTIME": "grok"}, "grok", False),
        ({"AOS_RUNTIME": "nonesuch"}, "unknown", False),
        ({"T3CODE_THREAD_ID": "t-1", "AOS_T3": "0"}, "unknown", False),
        ({"AOS_T3": "1"}, "unknown", True),
        ({"AOS_T3": "maybe", "T3CODE_THREAD_ID": "t-1"}, "unknown", True),
    ],
)
def test_detection_and_overrides(env, harness, t3):
    assert (rt.harness(env), rt.t3_on(env)) == (harness, t3)
    assert rt.runtime_line(env) == f"RUNTIME|harness={harness}|t3={'yes' if t3 else 'no'}"


def test_ids_come_only_from_the_runtime_that_has_them():
    on = {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s-1", "T3CODE_THREAD_ID": "t-1"}
    assert (rt.thread_id(on), rt.session_id(on)) == ("t-1", "s-1")
    assert rt.thread_id({**on, "AOS_T3": "0"}) == ""
    assert rt.session_id({**on, "AOS_RUNTIME": "codex"}) == ""


def test_the_t3_worktree_root_exists_only_under_t3():
    assert rt.t3_worktree_root({"HOME": "/h"}) is None
    assert rt.t3_worktree_root({"HOME": "/h", "AOS_T3": "1"}) == Path("/h/.t3/worktrees")
    assert rt.t3_worktree_root({"T3CODE_HOME": "/x/t3", "T3CODE_THREAD_ID": "t"}) == Path("/x/t3/worktrees")
    # A reader of past sessions gets it in or out of T3.
    assert rt.t3_worktree_root({"HOME": "/h"}, require_on=False) == Path("/h/.t3/worktrees")


def _cli(*args: str, **env: str) -> subprocess.CompletedProcess:
    base = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "T3CODE_THREAD_ID", "AOS_T3", "AOS_RUNTIME")}
    return subprocess.run([str(CLI), *args], capture_output=True, text=True, env={**base, **env}, timeout=30)


def test_the_cli_answers_by_exit_code_for_shell_scripts():
    assert _cli("t3", AOS_T3="1").returncode == 0
    assert _cli("t3").returncode == 1
    off = _cli("t3-worktrees")
    assert (off.returncode, off.stdout) == (1, "")
    on = _cli("t3-worktrees", T3CODE_THREAD_ID="t-1", T3CODE_HOME="/x/t3")
    assert (on.returncode, on.stdout) == (0, "/x/t3/worktrees\n")
    assert _cli("line", CLAUDECODE="1").stdout == "RUNTIME|harness=claude|t3=no\n"
    assert _cli("thread").stdout == "none\n"
    assert _cli("thread", T3CODE_THREAD_ID="t-9").stdout == "t-9\n"
    assert _cli("bogus").returncode == 2


def test_worktree_size_measures_the_t3_root_only_under_t3(tmp_path):
    # #89: the default root `~/.t3/worktrees` is T3's; without T3 there is no default and no check.
    home = tmp_path / "t3"
    root = home / "worktrees"
    root.mkdir(parents=True)
    cache = tmp_path / "size"
    cache.write_text(f"{int(time.time())} {60 * 1024**3}\n")
    cfg = tmp_path / "aos-pr-skills.env"
    cfg.write_text('AOS_WORKTREES_WARN_GIB="50"\n')
    env = {k: v for k, v in os.environ.items() if k not in ("T3CODE_THREAD_ID", "AOS_T3", "AOS_WORKTREES_WARN_DIR")}
    env.update(AOS_PR_SKILLS_ENV=str(cfg), AOS_WORKTREES_SIZE_CACHE=str(cache), T3CODE_HOME=str(home))
    script = SCRIPTS / "worktree-size.sh"
    off = subprocess.run([str(script)], capture_output=True, text=True, cwd=tmp_path, env=env, timeout=30)
    assert (off.returncode, off.stderr) == (0, "")
    on = subprocess.run([str(script)], capture_output=True, text=True, cwd=tmp_path, env={**env, "AOS_T3": "1"},
                        timeout=30)  # fmt: skip
    assert on.stderr.startswith(f"WARN|worktrees|{root} holds 60 GiB"), on.stderr


def test_t3_thread_follows_the_override(tmp_path):
    # T3CODE_THREAD_ID set, but AOS_T3=0: the script acts as outside T3 and prints nothing.
    home = tmp_path / "t3"
    (home / "userdata").mkdir(parents=True)
    (home / "userdata" / "settings.json").write_text(json.dumps({}))
    env = {**os.environ, "T3CODE_HOME": str(home), "T3CODE_THREAD_ID": "t-main", "AOS_T3": "0"}
    r = subprocess.run([sys.executable, str(SCRIPTS / "t3-thread.py"), "guard"], capture_output=True, text=True,
                       env=env, cwd=tmp_path, timeout=30)  # fmt: skip
    assert (r.returncode, r.stdout) == (0, "")


def test_codex_native_markers_and_inherited_claude():
    for key in ("CODEX_SESSION_ID","CODEX_THREAD_ID"):
        env={key:"codex-id","CLAUDECODE":"1","CLAUDE_CODE_SESSION_ID":"parent"}
        assert rt.harness(env)=="codex"
        assert rt.session_id(env)==("codex-id" if key=="CODEX_SESSION_ID" else "")
        assert rt.session_id(dict(env,AOS_RUNTIME="claude"))=="parent"
