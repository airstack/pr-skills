#!/usr/bin/env python3
"""aos_seats.py — seat context limits: read a session's context size, keep the hook's seat records.

Used by aos-seat-hook.py (the optional Claude Code hook, T3 only), by
pr-session-analyze, and by each fleet script that reads the seat identity.

- A seat's limits come from the `compaction` section of config.json, per role
  key (#115, aos_models.compaction): `compactAt` (the hook steers the seat to
  compact), `compactMax` (default 1.2 x it) and `autoCompact` (the hook queues
  `/compact` past the max). A role skill maps to its role key through
  aos_models.ROLES. `AOS_AUTO_COMPACT="on"` in the fleet config is the "*"
  default of `autoCompact` for one release.
- A seat record is one JSON file per session under the primary checkout's
  `<AOS_DIR>/fleet/seats/`: the role, its limits, the last size and the last
  notice. Every write holds a lock and goes through a temp file and a rename.
- The context size is the last main-thread assistant turn's input +
  cache-read + cache-write tokens, read from the end of the transcript.
- Fleet assignments use aos_binding and aos_state. See aos_seats.py --help.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import aos_env  # noqa: E402

# The record code lives in aos_seatrec (standard library only, #150); these names stay aos_seats' own. aos_models
# loads inside the functions that need it, so the hook's fast events never load it.
from aos_seatrec import (  # noqa: E402, F401
    MAX_FACTOR,
    PRUNE_DAYS,
    TAIL_BYTES,
    VERSION,
    _ctx,
    context_size,
    load,
    locked,
    prune,
    record_path,
    save,
)

RENUDGE_TOKENS = 50_000
# Skills that a role seat loads beside its role: never a role themselves.
NOT_ROLES = {"pr-protocol", "pr-session-report", "pr-assistant"}


# --- config ---------------------------------------------------------------


def config() -> dict[str, str]:
    """The fleet config: the file AOS_PR_SKILLS_ENV names, else this checkout's .aos-pr-skills/config/pr-skills.env."""
    return aos_env.config(HERE)


def expected_ttl(cfg: dict[str, str]) -> dict[str, str]:
    """`AOS_EXPECT_CACHE_TTL="main=1h sub=5m"` as {"main": "1h", "sub": "5m"}; {} when unset."""
    return dict(kv.split("=", 1) for kv in cfg.get("AOS_EXPECT_CACHE_TTL", "").split() if "=" in kv)


def tokens(value):
    import aos_models

    return aos_models.tokens(value)


def auto_compact(cfg: dict[str, str]) -> bool | None:
    """`AOS_AUTO_COMPACT` (kept one release, #115): True for on, False for off, None when unset."""
    v = cfg.get("AOS_AUTO_COMPACT", "").strip().lower()
    return True if v in {"on", "1", "true", "yes"} else False if v else None


def role_key(skill: str) -> str:
    """The role key of a role skill (`pr-coordinator`, `/pr-coordinator`, `plugin:pr-coordinator`); "" for any other."""
    import aos_models

    name = skill.split(":")[-1].strip().lstrip("/")
    return "" if name in NOT_ROLES else aos_models.SKILL_ROLES.get(name, "")


def policy(base: Path | None = None) -> dict | None:
    """config.json of the primary checkout of `base`; None when missing or broken (the built-in values apply)."""
    import aos_models

    try:
        data = aos_models.read_json(aos_models.config_path(base))
    except aos_models.Bad:
        return None
    return data if isinstance(data, dict) else None


def compaction_for(skill: str, base: Path | None = None) -> dict | None:
    """A role skill's merged compaction values (aos_models.compaction); None when the skill is no role."""
    import aos_models

    key = role_key(skill)
    if not key:
        return None
    return {"roleKey": key, **aos_models.compaction(policy(base), key, auto_compact(config()))}


def read_nudge(base: Path | None = None) -> dict | None:
    """The merged `read-batch` nudge (#148), or None when it is off. The hook copies it into the seat record, so the
    `tool-batch` event reads one small file and never config.json."""
    import aos_models

    return aos_models.nudges(policy(base)).get("read-batch")


def compact_points(skill: str, base: Path | None = None) -> tuple[int, int] | None:
    """A role skill's (compactAt, compactMax) from config.json (#115); None when the skill is no role."""
    c = compaction_for(skill, base)
    return (c["compactAt"], c["compactMax"]) if c else None


# --- records (aos_seatrec has the rest) ------------------------------------


def seats_dir() -> Path:
    override = os.environ.get("AOS_SEATS_DIR")
    if override:
        d = Path(override)
    else:
        # From this script's checkout, not the caller's cwd: a seat may stand in another repo.
        fleet = subprocess.run([str(HERE / "aos-workspace.sh"), "fleet"], capture_output=True, text=True, check=True,
                               cwd=HERE)  # fmt: skip
        d = Path(fleet.stdout.strip()) / "seats"
    d.mkdir(parents=True, exist_ok=True)
    return d


# --- the nudge ------------------------------------------------------------


def nudge_level(rec: dict, ctx: int) -> str | None:
    """The notice due at this stop ("compact", "max"), or None. Updates rec["nudged"].

    Below the compact point it clears the last notice. A compact notice repeats
    after RENUDGE_TOKENS more growth; a max notice repeats at every stop.
    """
    at, mx = rec.get("compactAt"), rec.get("maxAt")
    if not at or ctx < at:
        rec.pop("nudged", None)
        return None
    level = "max" if ctx >= (mx or at * MAX_FACTOR) else "compact"
    prev = rec.get("nudged") or {}
    if level == "compact" and prev.get("level") == "compact" and ctx < (prev.get("at") or 0) + RENUDGE_TOKENS:
        return None
    rec["nudged"] = {"level": level, "at": ctx, "count": prev.get("count", 0) + 1}
    return level


def kt(n: int) -> str:
    return f"{round(n / 1000)}k"


AUTO_TAG = "aos-seat-hook"  # in the args of every /compact the hook sends: pr-session-analyze counts them


def compact_command(rec: dict, ctx: int) -> str:
    return (f"/compact {AUTO_TAG}: context {kt(ctx)} passed {rec.get('role')}'s max {kt(rec['maxAt'])}. "
            "Keep the role, every PR, issue and T3 thread id, the handoff path and the next step.")  # fmt: skip


def nudge_text(rec: dict, ctx: int, level: str, queued: bool = False, waiting: bool = False) -> str:
    """The notice. It carries the whole method: the skill's own steps may be gone from the context. `waiting`: the
    hook's own `/compact` is still queued (#150), so the seat must not send a second one."""
    role, thread = rec.get("role") or "this seat", rec["thread"]
    first = (rec.get("nudged") or {}).get("count", 1) <= 1
    head = f"Seat notice ({AUTO_TAG}): your context is {kt(ctx)}."
    if waiting:
        return (f"{head} The hook's `/compact` is still queued: it runs when the thread is free. Do not send "
                "another. Write your handoff, then end your turn.")  # fmt: skip
    if queued:
        return (f"{head} It passed the max for {role} ({kt(rec['maxAt'])}). The hook queued `/compact`; it runs "
                "when this turn ends. Write your handoff or state file now, then end your turn. "
                "Do not start new work.")  # fmt: skip
    if level == "max":
        when = (f"It passed the max for {role} ({kt(rec['maxAt'])}). Compact now. If a step is in flight "
                "(merge, dispatch, test run), finish it first.")  # fmt: skip
    else:
        when = (f"It passed the compact point for {role} ({kt(rec['compactAt'])}). Finish your current step "
                "(merge, dispatch, test run), then compact.")  # fmt: skip
    again = "" if first else " This is a repeat notice."
    # #103: tools stay loaded after a compaction. A seat that compacted before has the send tool: no load hint.
    load_hint = "" if rec.get("compactions") else " (ToolSearch `select:mcp__t3-code__t3_thread_send` if not loaded)"
    return (f"{head} {when}{again} If your skill's Context step says to hand off here, do that instead. "
            "To compact:\n"
            "1. Write your handoff or state file (all the next turn needs).\n"
            f'2. Call `t3_thread_send` with `threadId: "{thread}"`, `message: "/compact"`, '
            f'`mode: "queue"`{load_hint}, '
            f'or run `t3 thread send {thread} /compact`.\n'
            "3. End your turn. After the compaction, read your handoff and go on.")  # fmt: skip


def identity(env=None):
    """Resolve only an unambiguous active binding for a read."""
    import aos_binding
    import aos_state

    if not aos_state.managed():
        return {}
    try:
        s, e = aos_binding.resolve(aos_state.read(), os.environ if env is None else env)
        return dict(agent=s["id"], skill=s["skill"], execution=e["id"], lane=s.get("lane"), model=e["model"])
    except aos_state.Refused:
        return {}


def fill_read(env=None):
    env = os.environ if env is None else env
    if any(env.get(key) for key in ("AOS_AGENT", "AOS_SKILL", "AOS_EXECUTION")):
        return
    if rec := identity(env):
        env.update(AOS_AGENT=rec["agent"], AOS_SKILL=rec["skill"], AOS_EXECUTION=rec["execution"])


def main(argv):
    import aos_binding
    import aos_state

    try:
        return aos_binding.cli(argv)
    except aos_state.Refused as exc:
        print(f"REFUSED|{exc}")
        return 1
    except (ValueError, OSError, TimeoutError, KeyError) as exc:
        print(f"INSTRUMENT|{exc}")
        return 2


if __name__ == "__main__":
    with aos_env.invocation("seats"):
        sys.exit(main(sys.argv[1:]))
