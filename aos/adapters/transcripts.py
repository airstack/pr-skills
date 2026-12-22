"""Find and read harness session files as one list of steps. Reads files only.

A new harness needs a `find` and a `read` function in SOURCES.
"""

import json
import os
import re
from bisect import bisect_right
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from aos.core import Failure

CALL = re.compile(r"\[aos:call:([0-9a-f]{32})\]")
SEAT = re.compile(r"(@(?:owner|director|coordinator|reviewer|security-reviewer|operator)-\d+) · ")
STARTED = re.compile(r"\bseat start (owner|director|coordinator|reviewer|security-reviewer)\b")


# Most bytes of a Claude Code file are request records that repeat the messages.
MESSAGE = re.compile(rb'"type":\s*"(?:user|assistant)"')
SAVED = re.compile(r"\s*(?:<persisted-output>\s*)?(?:Output too large|Error: result \()[^\n]*?saved to:? ([^\n]+)")
SIZE = re.compile(r"\(([\d.,]+) ?(KB|MB|characters)")
CUT = re.compile(r"(?m)^Warning: truncated output \(original token count: \d+\)")


def records(path, wanted=None):
    with path.open("rb") as f:
        for line in f:
            if wanted and not wanted.search(line):
                continue
            try:
                row = json.loads(line.decode("utf-8", "replace"))
            except ValueError:
                continue  # A session that was killed can leave a partial last line.
            if isinstance(row, dict):
                yield row


def stamp(row):
    text = row.get("timestamp")
    return datetime.fromisoformat(text).timestamp() if text else None


def flat(content):
    """Text of a message or tool result."""
    if isinstance(content, str):
        return content
    parts = []
    for c in content if isinstance(content, list) else []:
        if isinstance(c, str):
            parts.append(c)
        elif isinstance(c, dict):
            parts.append(c.get("text") or c.get("tool_name") or "")
    return "\n".join(p for p in parts if p)


def compact(value):
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)


def arguments(given):
    """Tool arguments, with the parts that explain the call first."""
    if not isinstance(given, dict) or not given:
        return compact(given) if given else ""
    target = given.get("target") if isinstance(given.get("target"), dict) else {}
    options = target.get("options") if isinstance(target.get("options"), dict) else {}
    parts = [given.get("title"), target.get("model"), options.get("effort"),
             given.get("url"), given.get("message"), given.get("task") or given.get("prompt")]
    return " · ".join(p for p in parts if isinstance(p, str) and p) or compact(given)


def session(path, sid, harness):
    return dict(path=path, id=sid, harness=harness, model=None, effort=None, cwd=None,
                started=None, turns=0, tokens=None, context=None, received=0, steps=[])


def tool(at, name, command, status="no result", output=""):
    return dict(kind="tool", at=at, tool=name, command=command, status=status, output=output)


KEYS = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def claude_tool(at, c):
    given = c.get("input") or {}
    name = c["name"].removeprefix("mcp__").replace("__", ".")
    if c["name"] == "Bash":
        command = given.get("command", "")
    elif c["name"] in ("Read", "Edit", "Write", "NotebookEdit"):
        command = given.get("file_path") or given.get("notebook_path") or ""
    elif c["name"] == "Skill":
        command = given.get("skill", "")
    elif c["name"] == "ToolSearch":
        command = given.get("query", "")
    else:
        command = arguments(given)
    step = tool(at, name, command)
    if c["name"] == "Read" and (given.get("offset") or given.get("limit")):
        step["part"] = f"{given.get('offset') or 1}+{given.get('limit') or 'end'}"
    return step


def spilled(step, text, result):
    """Record an output that the harness saved to a file instead of showing it."""
    match = SAVED.match(text[:2000])
    if match:
        step["saved"] = match[1].strip().rstrip(".")
        size = result.get("persistedOutputSize") if isinstance(result, dict) else None
        if not size and (told := SIZE.search(text[:2000])):
            size = float(told[1].replace(",", "")) * {"KB": 1024, "MB": 1024 ** 2}.get(told[2], 1)
        step["full"] = int(size or 0)


def claude(path, digest):
    s = session(path, path.stem, "Claude Code")
    calls, usage, seen = {}, {}, set()
    own = path.stem.startswith("agent-")  # In a subagent file every row is a side chain.
    for r in records(path, MESSAGE):
        at = stamp(r)
        s["cwd"] = s["cwd"] or r.get("cwd")
        s["effort"] = s["effort"] or r.get("effort")
        message = r.get("message") or {}
        content = message.get("content")
        if r.get("type") not in ("user", "assistant") or (r.get("isSidechain") and not own):
            continue
        if not isinstance(content, (str, list)):
            continue
        s["started"] = s["started"] or at
        if r["type"] == "assistant":
            if message.get("model") not in (None, "<synthetic>"):
                s["model"] = message["model"]
            # Every block of one response repeats its usage. Count each response once.
            used = message.get("usage") or {}
            usage.setdefault(message.get("id"), used)
            s["context"] = sum(used.get(k) or 0 for k in KEYS) or s["context"]
            for c in content if isinstance(content, list) else []:
                # A resumed session can write the same block again.
                key = c.get("id") or (message.get("id"), c.get("text"))
                if key in seen:
                    continue
                seen.add(key)
                if c.get("type") == "text" and c["text"].strip():
                    s["steps"].append(dict(kind="say", at=at, text=c["text"]))
                elif c.get("type") == "tool_use":
                    calls[c["id"]] = claude_tool(at, c) | dict(batch=message.get("id") or c["id"], cwd=r.get("cwd"))
                    s["steps"].append(calls[c["id"]])
        elif r.get("isMeta"):
            step = calls.get(r.get("sourceToolUseID"))
            if step and "loaded" not in step:
                step["loaded"] = len(flat(content))  # The text of a skill arrives in its own row.
                s["received"] += step["loaded"]
        elif isinstance(content, str) or not any(isinstance(c, dict) and c.get("type") == "tool_result" for c in content):
            text = flat(content)
            if text and (at, text) not in seen and not text.startswith("[Request interrupted"):
                seen.add((at, text))
                s["turns"] += 1
                s["steps"].append(dict(kind="turn", at=at, text=text))
        else:
            for c in content:
                step = calls.get(c.get("tool_use_id"))
                if c.get("type") != "tool_result" or not step or "ended" in step:
                    continue
                step["output"] = text = flat(c.get("content"))
                step["ended"] = at
                s["received"] += len(text)
                spilled(step, text, r.get("toolUseResult"))
                code = re.match(r"\s*Exit code (\d+)", text)
                if code and c.get("is_error"):
                    step["status"] = "exit " + code[1]
                elif c.get("is_error"):
                    step["status"] = "error"
                elif re.match(r"Command (?:running in|was manually) background", text) or (
                    "Output is being written to:" in text[:400]
                ):
                    step["status"] = "background"
                else:
                    step["status"] = "ok"
                digest(step)
    if usage:
        s["tokens"] = sum(u.get(k) or 0 for u in usage.values() for k in KEYS)
    return s


def codex_item(at, item):
    kind = item.get("type")
    if kind == "CommandExecution":
        command = item.get("command") or ""
        if isinstance(command, list):
            command = command[-1] if len(command) == 3 and command[1] in ("-lc", "-c") else " ".join(command)
        code = item.get("exit_code")
        status = "no result" if code is None else "ok" if code == 0 else f"exit {code}"
        return tool(at, "shell", command, status, item.get("aggregated_output") or "")
    if kind == "McpToolCall":
        result = item.get("result") or {}
        failed = item.get("error") or item.get("status") == "failed" or result.get("isError")
        text = flat(result.get("content")) or compact(item.get("error") or "")
        return tool(at, f"{item.get('server')}.{item.get('tool')}", arguments(item.get("arguments")),
                    "error" if failed else "ok", text)
    if kind == "FileChange":
        failed = item.get("status") != "completed"
        return tool(at, "edit", " ".join(sorted(item.get("changes") or {})), "error" if failed else "ok",
                    item.get("stderr" if failed else "stdout") or "")
    if kind == "AgentMessage" and flat(item.get("content")).strip():
        return dict(kind="say", at=at, text=flat(item["content"]))
    if kind == "UserMessage":
        return dict(kind="turn", at=at, text=flat(item.get("content")))


def codex_call(at, p):
    """Older rollouts have no completed items. Use the raw model calls."""
    given = p.get("input") or p.get("arguments") or ""
    try:
        given = json.loads(given)
    except ValueError:
        pass
    if isinstance(given, dict):
        given = given.get("cmd") or given.get("command") or given
    if isinstance(given, list):
        given = " ".join(map(str, given))
    return tool(at, p.get("name") or "tool", arguments(given))


def codex(path, digest):
    s = session(path, path.stem[-36:], "Codex")
    items, raw, calls, seen = [], [], {}, set()
    response, fresh = 0, False
    for r in records(path):
        at, p = stamp(r), r.get("payload") or {}
        kind = p.get("type")
        if r.get("type") == "session_meta" and s["started"] is None:
            # Forks append the parent metadata after their own session header.
            s.update(id=p.get("id") or s["id"], cwd=p.get("cwd"), started=at)
        elif r.get("type") == "turn_context":
            s.update(model=p.get("model") or s["model"], effort=p.get("effort") or s["effort"])
        elif r.get("type") == "token_usage_record":
            fresh = True
        elif r.get("type") == "event_msg":
            if kind == "task_started":
                key = (kind, p.get("turn_id") or at)
                if key not in seen:
                    seen.add(key)
                    s["turns"] += 1
            elif kind == "token_count" and p.get("info"):
                total = p["info"].get("total_token_usage") or {}
                s["tokens"] = (total.get("input_tokens") or 0) + (total.get("output_tokens") or 0)
                last = p["info"].get("last_token_usage") or {}
                s["context"] = last.get("total_tokens") or s["context"]
            elif kind == "item_completed":
                begun = p.get("started_at_ms")
                item = codex_item(begun / 1000 if begun else at, p.get("item") or {})
                if item:
                    # Resumes may replay completed items. IDs alone can repeat within a batch.
                    key = (kind, p["item"].get("id"), begun, at, item.get("command"))
                    if key in seen:
                        continue
                    seen.add(key)
                    item["ended"] = at
                    cwd = (p.get("item") or {}).get("cwd")
                    item["cwd"] = cwd.removeprefix("file://") if isinstance(cwd, str) else s["cwd"]
                    if item["kind"] == "tool":
                        digest(item)
                    items.append(item)
            elif kind in ("user_message", "agent_message"):
                raw.append(dict(kind="turn" if kind[0] == "u" else "say", at=at, text=p.get("message") or ""))
        elif kind in ("custom_tool_call", "function_call"):
            if p.get("call_id") in calls:
                continue
            # Calls of one model response run as one batch.
            response += fresh or not calls
            fresh = False
            calls[p.get("call_id")] = codex_call(at, p) | dict(batch=response, cwd=s["cwd"])
            raw.append(calls[p.get("call_id")])
        elif kind in ("custom_tool_call_output", "function_call_output"):
            step = calls.get(p.get("call_id"))
            if step and "ended" not in step:
                fresh = True
                text = p.get("output")
                step["output"] = text if isinstance(text, str) else flat(text)
                s["received"] += len(step["output"])
                step["cut"] = bool(CUT.search(step["output"]))
                code = re.search(r'(?:exited with code |"exit_code":\s*)(\d+)', step["output"])
                step["status"] = "exit " + code[1] if code and code[1] != "0" else "ok"
                step["ended"] = at
                digest(step)
    s["steps"] = joined(items, [x for x in raw if x["kind"] == "tool"]) if items else raw
    return s


def joined(items, calls):
    """Give each item the batch of the call that ran it. Keep the calls that have no item."""
    starts, used = [c["at"] for c in calls], set()
    for x in items:
        if x["kind"] == "tool" and (i := bisect_right(starts, x["at"]) - 1) >= 0:
            used.add(i)
            x.update(batch=calls[i]["batch"], cut=calls[i].get("cut", False))
    return sorted(items + [c for i, c in enumerate(calls) if i not in used], key=lambda x: x["at"])


class Source(NamedTuple):
    label: str
    find: object
    read: object


def find_claude(sid):
    root = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude") / "projects"
    yield from root.glob(f"*/{sid}.jsonl")
    yield from root.glob(f"*/*/subagents/**/agent-{sid.removeprefix('agent-')}.jsonl")


def find_codex(sid):
    root = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    yield from root.glob(f"sessions/*/*/*/rollout-*-{sid}.jsonl")
    yield from root.glob(f"archived_sessions/rollout-*-{sid}.jsonl")


SOURCES = {
    "claude": Source("Claude Code", find_claude, claude),
    "codex": Source("Codex", find_codex, codex),
}


def locate(sid, harness=None):
    """The file of one session. Without a harness name, look in every known place."""
    if harness and harness not in SOURCES:
        raise Failure("UNSUPPORTED", message=f"AOS cannot read transcripts of harness {harness}. "
                      f"Supported: {', '.join(SOURCES)}.")
    if not re.fullmatch(r"[\w-]{1,80}", sid):
        raise Failure("USAGE", message="Expected a harness session ID.", next="aos seat trace --help")
    for name in [harness] if harness else SOURCES:
        if found := list(SOURCES[name].find(sid)):
            return max(found, key=lambda p: p.stat().st_mtime)
    places = " or ".join(SOURCES[x].label for x in ([harness] if harness else SOURCES))
    raise Failure("UNAVAILABLE", message=f"No local {places} transcript for session {sid}. "
                  "It can be on another machine, or its harness deleted or never wrote it.",
                  next="aos seat trace --help")


def read(path, digest=lambda step: None):
    """Read one file. `digest` sees each finished call and can drop its output to save memory."""
    source = "codex" if path.name.startswith("rollout-") else "claude"
    s = SOURCES[source].read(path, digest)
    text = [x for x in s["steps"] if x["kind"] == "tool"]
    s["calls"] = {c for x in text for c in CALL.findall(x["output"])}
    # The seat a session bound itself, for trials without a command log.
    start = next((x for x in text if STARTED.search(x["command"]) and SEAT.search(x["output"])), None)
    s["seat"] = SEAT.search(start["output"])[1] if start else None
    return s
