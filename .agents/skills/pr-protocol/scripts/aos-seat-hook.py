#!/usr/bin/env python3
"""aos-seat-hook.py — the fleet's optional Claude Code hook: per-role compaction limits under T3.

Usage: aos-seat-hook.py <skill|expansion|stop|pre-compact|session-compact>
       (the hook input JSON on stdin)

Opt-in: a repo wires it in .claude/settings.json (pr-protocol references/install.md).
It acts only in a T3 session (aos_runtime.py: T3 on): a seat compacts by sending
`/compact` to its own T3 thread, and with no T3 it has no way to, so the harness's
own auto-compaction does the work. It also skips subagents. It fails open: on any
error it prints nothing and exits 0.

- skill (PostToolUse, matcher Skill) / expansion (UserPromptExpansion, a typed
  `/pr-x`): a role skill (a skill in aos_models.ROLES) sets the seat's role and limits.
  On the Skill tool, the first fleet role skill of a session (pr-protocol's Roles table)
  also gets a notice: run `aos-read-protocol.py <role>` before the next step.
- stop: read the context size and the role's `compaction` values in config.json (#115).
  Past `compactAt`: a notice that says how to compact (again after
  min(50k, compactMax - compactAt) more). Past `compactMax`: a notice at every stop;
  with `autoCompact` on for the role, the hook queues `/compact` itself, once.
- pre-compact: summary instructions. session-compact: clear the notice, point at the handoff.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aos_protocol  # noqa: E402
import aos_runtime  # noqa: E402
import aos_seats as seats  # noqa: E402

# Wired by an older settings file: accepted, and do nothing.
RETIRED = {"prompt", "record", "subagent-stop"}
STOP_RETRIES = 5
# The implementer's stop line past its compact point (pr-implementer, "Context"): it compacted in place, or its
# compaction failed and a fresh seat takes the next round (#71).
HANDOFF_MARK = re.compile(r"context=\d+k (compacted|over-compact-at)\b")


def emit(event: str, text: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}))


def base_of(inp: dict, rec: dict | None = None) -> Path | None:
    """The checkout whose config.json applies: the session's cwd, else the hook's own checkout."""
    cwd = inp.get("cwd") or (rec or {}).get("cwd")
    return Path(cwd) if cwd and Path(cwd).is_dir() else None


def limits(c: dict) -> dict:
    return {
        "roleKey": c["roleKey"],
        "compactAt": c["compactAt"],
        "maxAt": c["compactMax"],
        "autoCompact": c["autoCompact"],
    }


def set_role(inp: dict, path: Path, skill: str, notice: bool = False) -> bool:
    """Set the seat's role. With `notice`: True the first time in a session that a fleet role loads."""
    c = seats.compaction_for(skill, base_of(inp))
    if not c:
        return False  # a support skill (pr-protocol, pr-status) or any other skill: the role stays
    due = False
    with seats.locked(path):
        rec = seats.load(path)
        if notice and not rec.get("protocolNotice") and aos_protocol.required(skill) is not None:
            rec["protocolNotice"] = True
            due = True
        rec.update(session=inp.get("session_id"), thread=aos_runtime.thread_id(),
                   role=skill.split(":")[-1].strip().lstrip("/"), **limits(c))  # fmt: skip
        if inp.get("cwd"):
            rec["cwd"] = inp["cwd"]
        seats.save(path, rec)
    seats.prune(path.parent)
    return due


def read_notice(skill: str) -> str:
    """Seats often skip the protocol read their role skill asks for (#75): name it once, as a command."""
    name = skill.split(":")[-1].strip().lstrip("/")
    files = ", ".join(aos_protocol.required(name) or [])
    cmd = Path(__file__).resolve().parent / "aos-read-protocol.py"
    return (f"Seat notice ({seats.AUTO_TAG}): before your next step, run `{cmd} {name}` and read each file it "
            f"lists, whole, with your Read tool: the pr-protocol files {name} reads first ({files}), then its runbook. "
            "Skip it only "
            "when you read each of them whole since your last compaction.")  # fmt: skip


def on_skill(inp: dict, path: Path) -> None:
    skill = str((inp.get("tool_input") or {}).get("skill") or "")
    if set_role(inp, path, skill, notice=True):
        emit("PostToolUse", read_notice(skill))


def on_expansion(inp: dict, path: Path) -> None:
    if inp.get("expansion_type") in (None, "slash_command"):
        set_role(inp, path, str(inp.get("command_name") or ""))


def read_size(transcript: Path) -> int | None:
    """The context size, read again for up to a second while the turn's line is not written yet."""
    for i in range(STOP_RETRIES + 1):
        ctx = seats.context_size(transcript)
        if ctx is not None or i == STOP_RETRIES:
            return ctx
        time.sleep(0.2)
    return None


def send_compact(thread: str, command: str) -> bool:
    try:
        out = subprocess.run(["t3", "thread", "send", thread, command], capture_output=True, text=True, timeout=10)
        return out.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def on_stop(inp: dict, path: Path) -> None:
    if inp.get("stop_hook_active"):
        return  # this stop follows our own notice: let the turn end
    if not path.exists():
        return  # no role skill loaded in this session
    # Stop can fire before the turn's last line is written, and a first turn has no earlier one.
    ctx = read_size(Path(inp.get("transcript_path") or ""))
    if ctx is None:
        return
    with seats.locked(path):
        rec = seats.load(path)
        if not rec.get("compactAt"):
            return
        # The config as it is now: a change to config.json applies at the next stop, with no skill load.
        if c := seats.compaction_for(str(rec.get("role") or ""), base_of(inp, rec)):
            rec.update(limits(c))
        rec["context"] = ctx
        if rec.get("postCompact") == "next-stop":
            rec["postCompact"] = ctx  # the first stop after a compaction: the size the summary left
        rec.setdefault("maxAt", int(rec["compactAt"] * seats.MAX_FACTOR))  # a record from an older hook
        rec["thread"] = aos_runtime.thread_id()
        level = seats.nudge_level(rec, ctx)
        # Once per crossing, and only after real growth since the last compaction: a summary that is itself past
        # the max must not start a loop of compactions.
        step = max(1, min(seats.RENUDGE_TOKENS, rec["maxAt"] - rec["compactAt"]))
        grown = not isinstance(rec.get("postCompact"), int) or ctx >= rec["postCompact"] + step
        # An implementer whose last message carries its stop line past the compact point has already queued its
        # own `/compact`, or handed off to a fresh seat: a second send would be wasted. Another role may quote it.
        handed_off = rec.get("role") == "pr-implementer" and bool(
            HANDOFF_MARK.search(str(inp.get("last_assistant_message") or ""))
        )
        send = (
            level == "max" and grown and not handed_off and not rec.get("autoQueued") and rec.get("autoCompact") is True
        )
        if send:
            rec["autoQueued"] = ctx  # once per crossing: session-compact clears it
        seats.save(path, rec)
    if not level:
        return
    queued = send and send_compact(rec["thread"], seats.compact_command(rec, ctx))
    if send:
        with seats.locked(path):
            r = seats.load(path)
            if queued:
                r["autoCompacts"] = r.get("autoCompacts", 0) + 1
            else:
                r.pop("autoQueued", None)  # the send failed: try again at the next stop
            seats.save(path, r)
    emit("Stop", seats.nudge_text(rec, ctx, level, queued=queued))


def on_pre_compact(inp: dict, path: Path) -> None:
    rec = seats.load(path)
    if not rec.get("role"):
        return
    print(f"Keep in the summary: your role ({rec['role']}), every PR, issue and T3 thread id, "
          "your handoff or state file path, and your next step.")  # fmt: skip


def on_session_compact(inp: dict, path: Path) -> None:
    if not path.exists():
        return
    with seats.locked(path):
        rec = seats.load(path)
        if not rec.get("role"):
            return
        rec.pop("nudged", None)
        rec.pop("autoQueued", None)
        rec["compactions"] = rec.get("compactions", 0) + 1
        # The compaction's boundary line (its postTokens) is written only after this hook returns: the next stop
        # records the size after the compaction.
        rec["postCompact"] = "next-stop"
        seats.save(path, rec)
    # #81: the harness keeps the loaded skill text in context, so a second Skill call only spends context.
    text = (
        f"You were compacted ({rec['role']}). Do not load your skill again: its text is still in context. "
        # #103: 1,292 ToolSearch calls in one week came first after a compaction; each call worked without one.
        "Tools stay loaded after a compaction: do not search for or load them again. "
        "Read your handoff or state file first, then go on from its next step."
    )
    if aos_protocol.required(rec["role"]) is not None:
        # The summary keeps no rule text, so the role reads its protocol files again (about 4-9k tokens). This notice
        # does it, not the Skill-load one: `protocolNotice` stays set, so a reloaded skill gets no second notice.
        cmd = Path(__file__).resolve().parent / "aos-read-protocol.py"
        text += f" Before that step, run `{cmd} {rec['role']}` and read each file it lists, whole."
    emit("SessionStart", text)


HANDLERS = {
    "skill": on_skill,
    "expansion": on_expansion,
    "stop": on_stop,
    "pre-compact": on_pre_compact,
    "session-compact": on_session_compact,
}


def main() -> int:
    event = sys.argv[1] if len(sys.argv) == 2 else ""
    if event in RETIRED:
        return 0
    if event not in HANDLERS:
        print(f"usage: aos-seat-hook.py <{'|'.join(HANDLERS)}>", file=sys.stderr)
        return 2
    if not aos_runtime.t3_on():
        return 0  # not a T3 session: no way to compact, so no notice
    try:
        inp = json.load(sys.stdin)
        if inp.get("agent_id"):
            return 0  # a subagent's events are not the seat's
        HANDLERS[event](inp, seats.record_path(str(inp.get("session_id") or "")))
    except Exception:  # noqa: BLE001 — the hook fails open, always
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
