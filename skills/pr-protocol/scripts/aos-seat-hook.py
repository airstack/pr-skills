#!/usr/bin/env python3
"""aos-seat-hook.py — the fleet's optional seat hook: per-role compaction limits under T3.

Usage: aos-seat-hook.py [--harness <name>] <event>     (the hook input JSON on stdin)

  --harness   the harness that runs the hook; default `claude` (Claude Code). Its adapter is aos_hook_<name>.py.
  <event>     skill | expansion | stop | pre-compact | post-compact | tool-batch | tool
              (`session-compact` is an alias of post-compact; `prompt`, `record` and `subagent-stop` are retired:
              accepted, and do nothing)

Opt-in: a repo wires it in .claude/settings.json (pr-protocol references/install.md). It acts only in a T3 session.
The rules are in aos_hook.py (the core). It fails open: on any error it prints nothing and exits 0.

Which copy runs (#149). A worktree may hold an older or a newer copy of the scripts than the primary checkout. This
entry picks one copy, then imports the core from it. The setting is `seatHook.run` in the primary checkout's
`.aos-pr-skills/config/config.local.json`:
  newest (default)  the copy whose skills lock has the newer tag; equal tags, or a tag that does not parse: this tree's
  primary           the primary checkout's copy
  tree              this tree's own copy
  <path>            a fixed pr-protocol/scripts directory (a relative path is from the primary checkout)
`AOS_SEAT_HOOK_LOCAL=1` in the environment forces this tree's copy. A chosen copy that cannot run (no aos_hook.py, a
missing path, an import error): this tree's copy runs, with one notice per session. Notices use the resolved seat
launcher when available, otherwise this tree's scripts. No process starts for the choice.

Environment read: AOS_SEAT_HOOK_LOCAL, AOS_SKILLS_LOCK, AOS_PR_SKILLS_ENV, AOS_DIR, AOS_SEATS_DIR,
AOS_COMPACT_GUARD, the T3 variables (aos_runtime.py). Files written: the seat record,
<AOS_DIR>/fleet/seats/<session>.json, and its .lock.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import re
import sys
from pathlib import Path

OWN = Path(__file__).resolve().parent
LOCAL_REL = ".aos-pr-skills/config/config.local.json"
NOTICE = "aos-seat-hook: the {run} copy of the hook could not run; this session uses its own copy."


def _env():
    """This tree's aos_env.py under a private name: no module named `aos_env` is loaded before the switch."""
    spec = importlib.util.spec_from_file_location("_aos_seat_hook_env", OWN / "aos_env.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _version(path: Path) -> tuple[int, ...] | None:
    try:
        m = re.search(r"^tag v(\d+)\.(\d+)\.(\d+)$", path.read_text(encoding="utf-8"), re.M)
    except OSError:
        return None
    return tuple(int(x) for x in m.groups()) if m else None


def choose() -> tuple[Path, str]:
    """(the scripts directory to run, the setting that chose it)."""
    if os.environ.get("AOS_SEAT_HOOK_LOCAL") == "1":
        return OWN, "tree"
    env = _env()
    run = "newest"
    local = env.primary_file(OWN, LOCAL_REL)
    try:
        setting = json.loads(local.read_text(encoding="utf-8")).get("seatHook") or {}
        run = str(setting.get("run") or "newest") if isinstance(setting, dict) else "newest"
    except (OSError, ValueError, AttributeError):
        pass
    if run == "tree":
        return OWN, run
    tree, primary = env.checkout_root(OWN), env.primary_root(OWN)
    if run not in ("newest", "primary"):
        # A path: a relative one is from the primary checkout, so every tree names the same directory.
        p = Path(run).expanduser()
        return (p if p.is_absolute() or primary is None else primary / p), run
    if tree is None or primary is None or tree == primary:
        return OWN, run
    other = primary / OWN.relative_to(tree)
    if run == "primary":
        return other, run
    mine, theirs = _version(env.lock_file(tree)), _version(env.lock_file(primary))
    return (other, run) if mine and theirs and theirs > mine else (OWN, run)


def _forget(d: Path) -> None:
    """Drop the modules a failed import loaded from `d`, and `d` from the path."""
    for name, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", None)
        if f and Path(f).resolve().parent == d.resolve():
            del sys.modules[name]
    sys.path[:] = [p for p in sys.path if Path(p or ".").resolve() != d.resolve()]


def _core(d: Path):
    # The chosen copy imports only from its own directory: this tree's directory (Python put it first) goes.
    sys.path[:] = [str(d)] + [p for p in sys.path if Path(p or ".").resolve() not in (OWN, d.resolve())]
    core = importlib.import_module("aos_hook")
    if not callable(getattr(core, "run", None)):
        raise ImportError(f"no aos_hook.run in {d}")
    return core


def main(argv: list[str]) -> int:
    harness = "claude"
    if argv[:1] == ["--harness"] and len(argv) >= 2:
        harness, argv = argv[1], argv[2:]
    if len(argv) != 1:
        print(__doc__.split("\n\n", 2)[1], file=sys.stderr)
        return 2
    try:
        d, run = choose()
    except Exception:  # noqa: BLE001 — a broken setting runs this tree's copy
        d, run = OWN, "tree"
    notice = ""
    try:
        core = _core(d)
    except Exception:  # noqa: BLE001
        if d == OWN:
            return 0  # fail open
        _forget(d)
        try:
            core = _core(OWN)
        except Exception:  # noqa: BLE001
            return 0
        notice = NOTICE.format(run=run)
    return core.run(harness, argv[0], sys.stdin, own_scripts=OWN, notice=notice)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
