#!/usr/bin/env python3
"""aos_runtime.py — which harness runs this session, and whether T3 Code runs it.

One source of truth for the loader and every script (#89).

- T3 is on when `T3CODE_THREAD_ID` is set.
- The harness comes from its own marker: `CLAUDECODE` for Claude Code. Codex sets CODEX_SESSION_ID or CODEX_THREAD_ID. Codex markers take priority over inherited CLAUDECODE. No marker: `unknown`, and the
  runbook uses `runtime/generic.md`.
- `AOS_RUNTIME=<harness>` and `AOS_T3=0|1` override detection (tests, or a harness with no marker yet).
- Runtime defaults live here: the T3 worktree root (`$T3CODE_HOME/worktrees`, default `~/.t3/worktrees`) is a
  default only when T3 is on. A reader of past sessions asks for it with `require_on=False`.

CLI, for shell scripts (exit 0 = yes, 1 = no, 2 = usage):

    aos_runtime.py line           RUNTIME|harness=<h>|t3=yes|no
    aos_runtime.py harness        the harness name
    aos_runtime.py t3             exit 0 when T3 is on, 1 when off; prints nothing
    aos_runtime.py t3-worktrees   the T3 worktree root; exit 1 and no output when T3 is off
    aos_runtime.py thread         this session's T3 thread id, or `none`
    aos_runtime.py session        this session's harness session id, or `none`
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from pathlib import Path

# The harnesses with a runbook piece in `runtime/`. Others read `generic.md`.
HARNESSES = ("claude", "codex", "grok", "antigravity")
UNKNOWN = "unknown"
# A harness's own env marker, set in every shell it starts. Only confirmed markers go here.
MARKERS = {"claude": "CLAUDECODE"}
# The env var that holds the harness's session id.
SESSION_VARS = {"claude": "CLAUDE_CODE_SESSION_ID", "codex": "CODEX_SESSION_ID"}


def _env(env: Mapping[str, str] | None) -> Mapping[str, str]:
    return os.environ if env is None else env


def harness(env: Mapping[str, str] | None = None) -> str:
    e = _env(env)
    forced = (e.get("AOS_RUNTIME") or "").strip()
    if forced:
        return forced if forced in HARNESSES else UNKNOWN
    if e.get("CODEX_SESSION_ID") or e.get("CODEX_THREAD_ID"):
        return "codex"
    return next((h for h, var in MARKERS.items() if e.get(var)), UNKNOWN)


def t3_on(env: Mapping[str, str] | None = None) -> bool:
    e = _env(env)
    forced = (e.get("AOS_T3") or "").strip()
    if forced in ("0", "1"):
        return forced == "1"
    return bool(e.get("T3CODE_THREAD_ID"))


def thread_id(env: Mapping[str, str] | None = None) -> str:
    """This session's T3 thread id; "" when T3 is off."""
    e = _env(env)
    return e.get("T3CODE_THREAD_ID", "") if t3_on(e) else ""


def session_id(env: Mapping[str, str] | None = None) -> str:
    e = _env(env)
    var = SESSION_VARS.get(harness(e))
    return e.get(var, "") if var else e.get("CLAUDE_CODE_SESSION_ID", "")


def t3_home(env: Mapping[str, str] | None = None) -> Path:
    e = _env(env)
    return Path(e.get("T3CODE_HOME") or Path(e.get("HOME") or Path.home()) / ".t3").expanduser()


def t3_worktree_root(env: Mapping[str, str] | None = None, require_on: bool = True) -> Path | None:
    """The root T3 cuts its worktrees under; None when T3 is off. `require_on=False` gives it whatever runs now: a
    reader of past sessions (transcripts) needs the trees T3 made before, in or out of T3."""
    e = _env(env)
    return t3_home(e) / "worktrees" if t3_on(e) or not require_on else None


def runtime_line(env: Mapping[str, str] | None = None) -> str:
    return f"RUNTIME|harness={harness(env)}|t3={'yes' if t3_on(env) else 'no'}"


def main(argv: list[str]) -> int:
    cmd = argv[0] if len(argv) == 1 else ""
    if cmd == "line":
        print(runtime_line())
    elif cmd == "harness":
        print(harness())
    elif cmd == "t3":
        return 0 if t3_on() else 1
    elif cmd == "t3-worktrees":
        root = t3_worktree_root()
        if root is None:
            return 1
        print(root)
    elif cmd == "thread":
        print(thread_id() or "none")
    elif cmd == "session":
        print(session_id() or "none")
    else:
        print(__doc__.strip().split("CLI,", 1)[1], file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    import aos_env

    with aos_env.invocation("runtime"):
        sys.exit(main(sys.argv[1:]))
