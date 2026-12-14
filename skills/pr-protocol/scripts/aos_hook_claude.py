"""aos_hook_claude.py — the seat hook's Claude Code adapter (#150).

It turns Claude Code's hook input into a neutral `aos_hook.Event`, and a neutral `aos_hook.Result` into Claude Code's
output. Claude Code's details stay here: `agent_id` marks a subagent, `stop_hook_active`, the expansion type, the
tool names, the output shape (`hookSpecificOutput`), and exit 2 with the reason on stderr for a block.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from aos_hook import Event, Result

# The hook event name Claude Code wants back in `hookSpecificOutput`, per neutral event.
EVENT_NAMES = {
    "skill": "PostToolUse",
    "expansion": "UserPromptExpansion",
    "stop": "Stop",
    "post-compact": "SessionStart",
    "tool-batch": "PostToolBatch",
    "tool": "PostToolUse",
}
# Claude Code's tools as neutral call kinds (#148): read, search, shell, edit, other.
READ_TOOLS = {"Read": "read", "Grep": "search", "Glob": "search", "Bash": "shell", "Edit": "edit", "Write": "edit",
              "MultiEdit": "edit", "NotebookEdit": "edit"}  # fmt: skip


def _call(c: dict) -> dict:
    inp = c.get("tool_input") or {}
    return {"kind": READ_TOOLS.get(str(c.get("tool_name") or ""), "other"),
            "path": str(inp.get("file_path") or inp.get("path") or ""), "command": str(inp.get("command") or "")}  # fmt: skip


def parse(name: str, inp: dict) -> Event | None:
    """None for an event that is not the seat's: a subagent's, or an expansion that is not a typed slash command."""
    if inp.get("agent_id"):
        return None  # a subagent's events are not the seat's
    if name == "expansion" and inp.get("expansion_type") not in (None, "slash_command"):
        return None
    tp = inp.get("transcript_path")
    ev = Event(name=name, session=str(inp.get("session_id") or ""), transcript=Path(tp) if tp else None,
               cwd=str(inp.get("cwd") or ""))  # fmt: skip
    if name == "skill":
        ev.skill = str((inp.get("tool_input") or {}).get("skill") or "")
    elif name == "expansion":
        ev.skill = str(inp.get("command_name") or "")
    elif name == "stop":
        ev.stop_active = bool(inp.get("stop_hook_active"))
        ev.last_message = str(inp.get("last_assistant_message") or "")
    elif name == "pre-compact":
        ev.trigger = str(inp.get("trigger") or "")
    elif name == "tool-batch":
        ev.tool_calls = [_call(c) for c in inp.get("tool_calls") or [] if isinstance(c, dict)]
    elif name == "tool":
        ev.tool_calls = [_call(inp)]
    return ev


def emit(name: str, res: Result) -> int:
    """Write the result; returns the exit code. A block: the reason on stderr, exit 2 (PreCompact stops)."""
    if res.block:
        print(res.block, file=sys.stderr)
        return 2
    if not res.text:
        return 0
    if name == "pre-compact":
        print(res.text)  # PreCompact takes plain text
    else:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": EVENT_NAMES[name], "additionalContext": res.text}}))
    return 0
