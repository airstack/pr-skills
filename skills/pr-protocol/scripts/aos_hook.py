"""aos_hook.py — the seat hook's core: neutral events in, neutral results out (#150).

`aos-seat-hook.py` (the entry) picks the copy of the scripts to run (#149), then calls `run()`. A harness adapter
(`aos_hook_<harness>.py`) turns the harness's input into an `Event` and a `Result` into the harness's output. The
core knows no harness: a new harness adds one adapter file.

Events: skill, expansion, stop, pre-compact, post-compact (alias session-compact), tool-batch, tool.

- skill / expansion: a role skill (a skill in aos_models.ROLES) sets the seat's role and limits. On `skill`, the first
  fleet role skill of a session (pr-protocol's Roles table) also gets a notice: run `aos-read-protocol.py <role>`.
- stop: read the context size and the role's `compaction` values in config.json (#115). Past `compactAt`: a notice
  that says how to compact. Past `compactMax`: a notice at every stop; with `autoCompact` on, the hook queues
  `/compact` itself, once. While that `/compact` waits (under QUEUED_S), the notice says so and asks for no second
  one (#150). When another live session names the same thread, the hook queues nothing (#140).
- pre-compact: summary instructions. A manual compaction less than GUARD_S after the last one, with the context below
  the compact point, is blocked (#150). `AOS_COMPACT_GUARD=off` turns the guard off.
- post-compact: record the time, clear the notice, point at the handoff.
- tool-batch: the read nudge (#148): after `after` single read-only batches in a row, the nudge text, at most once
  per `gapMinutes`. It needs no T3. `tool` (one call, no batch) never nudges. Both load the standard library and
  aos_seatrec only, and wait at most TOOL_LOCK_S for the record's lock.

Speed: every event blocks the agent. Only the standard library and aos_seatrec load at the top; an event loads what
it needs. No event starts a process, except the `stop` that queues `/compact`. Fail open: any error, no output.
"""

from __future__ import annotations

import importlib
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
import aos_runtime  # noqa: E402 — standard library only
import aos_seatrec as rec_mod  # noqa: E402 — standard library only

EVENTS = ("skill", "expansion", "stop", "pre-compact", "post-compact", "tool-batch", "tool")
ALIASES = {"session-compact": "post-compact"}
# Wired by an older settings file: accepted, and do nothing.
RETIRED = {"prompt", "record", "subagent-stop"}
STOP_RETRIES = 5
QUEUED_S = 15 * 60  # the hook's own `/compact` counts as queued this long; then it may queue again (#150)
GUARD_S = 10 * 60  # a manual compaction this soon after the last one, below the compact point, is dropped (#150)
AUTO_TAG = "aos-seat-hook"
# The implementer's stop line past its compact point (pr-implementer, "Context"): it compacted in place, or its
# compaction failed and a fresh seat takes the next round (#71).
HANDOFF_MARK = re.compile(r"context=\d+k (compacted|over-compact-at)\b")


class Event:
    """One harness event, in neutral form. An adapter fills it. (A plain class: `dataclasses` costs a hook ~4 ms.)"""

    def __init__(self, name: str, session: str, transcript: Path | None = None, cwd: str = "") -> None:
        self.name, self.session, self.transcript, self.cwd = name, session, transcript, cwd
        self.skill = ""  # skill / expansion: the skill or command that loaded
        self.stop_active = False  # stop: this stop follows the hook's own notice
        self.last_message = ""  # stop: the seat's last message
        self.trigger = ""  # pre-compact: "manual" or "auto"
        self.tool_calls: list[dict] = []  # tool-batch / tool: [{"kind", "path", "command"}]


class Result:
    """Text for the model, or a block with a reason, or nothing."""

    def __init__(self, text: str = "", block: str = "") -> None:
        self.text, self.block = text, block


class Ctx:
    def __init__(self, own_scripts: Path, notice: str = "") -> None:
        self.own_scripts = own_scripts  # the tree's pr-protocol/scripts: notices name its commands (#149)
        self.notice = notice  # a one-time notice from the entry (the chosen copy could not run)


def kt(n: int) -> str:
    return f"{round(n / 1000)}k"


def base_of(ev: Event, rec: dict | None = None) -> Path | None:
    """The checkout whose config.json applies: the session's cwd, else the hook's own checkout."""
    cwd = ev.cwd or (rec or {}).get("cwd")
    return Path(cwd) if cwd and Path(cwd).is_dir() else None


def limits(c: dict) -> dict:
    return {"roleKey": c["roleKey"], "compactAt": c["compactAt"], "maxAt": c["compactMax"],
            "autoCompact": c["autoCompact"]}  # fmt: skip


def checkout_cmd(cx: Ctx, command: str, script: str) -> str:
    import shlex

    scripts = cx.own_scripts.resolve()
    if scripts.parts[-4:] == (".agents", "skills", "pr-protocol", "scripts"):
        cli = scripts.parents[3] / ".aos-pr-skills/aos"
        if cli.is_file() and os.access(cli, os.X_OK):
            return shlex.quote(str(cli)) + " " + command
    return shlex.quote(str(cx.own_scripts / script))


def read_cmd(cx: Ctx) -> str:
    return checkout_cmd(cx, "protocol", "aos-read-protocol.py")


def set_role(ev: Event, path: Path, notice: bool = False) -> bool:
    """Set the seat's role. With `notice`: True the first time in a session that a fleet role loads."""
    import aos_protocol
    import aos_seats

    c = aos_seats.compaction_for(ev.skill, base_of(ev))
    if not c:
        return False  # a support skill (pr-protocol, pr-assistant) or any other skill: the role stays
    due = False
    with rec_mod.locked(path):
        rec = rec_mod.load(path)
        if notice and not rec.get("protocolNotice") and aos_protocol.is_role(ev.skill):
            rec["protocolNotice"] = True
            due = True
        rec.update(session=ev.session, thread=aos_runtime.thread_id(),
                   role=ev.skill.split(":")[-1].strip().lstrip("/"), **limits(c))  # fmt: skip
        rec["readNudge"] = aos_seats.read_nudge(base_of(ev))
        if ev.cwd:
            rec["cwd"] = ev.cwd
        rec_mod.stamp(rec)
        rec_mod.save(path, rec)
    rec_mod.prune(path.parent)
    return due


def read_notice(skill: str, cx: Ctx) -> str:
    """Seats often skip the protocol read their role skill asks for (#75): name it once, as a command."""
    name = skill.split(":")[-1].strip().lstrip("/")
    return (f"Seat notice ({AUTO_TAG}): before your next step, run `{read_cmd(cx)} {name}` and read its output: "
            "your required reads and your runbook. On a `PAGE|…|next=` line, run the next command. Skip it only when "
            "you read them since your last compaction.")  # fmt: skip


def on_skill(ev: Event, path: Path, cx: Ctx) -> Result:
    return Result(read_notice(ev.skill, cx)) if set_role(ev, path, notice=True) else Result()


def on_expansion(ev: Event, path: Path, cx: Ctx) -> Result:
    set_role(ev, path)
    return Result()


def from_identity(ev: Event, path: Path) -> bool:
    """Recover a missing hook record from an unambiguous execution."""
    import aos_seats
    import os

    rec = aos_seats.identity(dict(os.environ, AOS_RUNTIME="claude", CLAUDE_CODE_SESSION_ID=ev.session))
    skill = rec.get("skill")
    if not skill:
        return False
    ev.skill = skill
    set_role(ev, path)
    return path.exists()


def read_size(transcript: Path | None) -> int | None:
    """The context size, read again for up to a second while the turn's line is not written yet."""
    if transcript is None:
        return None
    for i in range(STOP_RETRIES + 1):
        ctx = rec_mod.context_size(transcript)
        if ctx is not None or i == STOP_RETRIES:
            return ctx
        time.sleep(0.2)
    return None


def send_compact(thread: str, command: str) -> bool:
    """Queue `/compact` in the seat's own T3 thread: the one hook path that starts a process."""
    import subprocess

    try:
        out = subprocess.run(["t3", "thread", "send", thread, command], capture_output=True, text=True, timeout=10)
        return out.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def queued_fresh(rec: dict) -> bool:
    """The hook's own `/compact` is queued and younger than QUEUED_S. An older one (or one with no time) is cleared:
    a lost send must not leave a seat past its max for good."""
    if not rec.get("autoQueued"):
        return False
    age = rec_mod.age_s(rec.get("autoQueuedAt"))
    if age is not None and age < QUEUED_S:
        return True
    rec.pop("autoQueued", None)
    rec.pop("autoQueuedAt", None)
    return False


def on_stop(ev: Event, path: Path, cx: Ctx) -> Result:
    import aos_seats

    if ev.stop_active:
        return Result()  # this stop follows our own notice: let the turn end
    if not path.exists() and not from_identity(ev, path):
        return Result()  # no role skill loaded in this session, and no identity record names it
    # Stop can fire before the turn's last line is written, and a first turn has no earlier one.
    ctx = read_size(ev.transcript)
    if ctx is None:
        return Result()
    with rec_mod.locked(path):
        rec = rec_mod.load(path)
        if not rec.get("compactAt"):
            return Result()
        # The config as it is now: a change to config.json applies at the next stop, with no skill load.
        if c := aos_seats.compaction_for(str(rec.get("role") or ""), base_of(ev, rec)):
            rec.update(limits(c))
            rec["readNudge"] = aos_seats.read_nudge(base_of(ev, rec))
        rec["context"] = ctx
        if rec.get("postCompact") == "next-stop":
            rec["postCompact"] = ctx  # the first stop after a compaction: the size the summary left
        rec.setdefault("maxAt", int(rec["compactAt"] * rec_mod.MAX_FACTOR))  # a record from an older hook
        rec["thread"] = aos_runtime.thread_id()
        level = aos_seats.nudge_level(rec, ctx)
        waiting = queued_fresh(rec)
        others = rec_mod.others_in_thread(path.parent, rec["thread"], ev.session) if level else []
        live = [s for s, st in others if st == "live"]
        # Once per crossing, and only after real growth since the last compaction: a summary that is itself past
        # the max must not start a loop of compactions.
        step = max(1, min(aos_seats.RENUDGE_TOKENS, rec["maxAt"] - rec["compactAt"]))
        grown = not isinstance(rec.get("postCompact"), int) or ctx >= rec["postCompact"] + step
        # An implementer whose last message carries its stop line past the compact point has already queued its
        # own `/compact`, or handed off to a fresh seat: a second send would be wasted. Another role may quote it.
        handed_off = rec.get("role") == "pr-implementer" and bool(HANDOFF_MARK.search(ev.last_message))
        send = level == "max" and grown and not handed_off and not waiting and not live and rec.get("autoCompact")
        if send:
            rec["autoQueued"] = ctx  # once per crossing: post-compact clears it
            rec["autoQueuedAt"] = rec_mod.now_iso()
        rec_mod.stamp(rec)
        rec_mod.save(path, rec)
    if not level:
        return Result()
    if live:
        return Result(f"Seat notice ({AUTO_TAG}): your context is {kt(ctx)}. Another session ({live[0]}) is live in "
                      "this thread. A `/compact` you send may run there. Tell the owner, and do not compact.")  # fmt: skip
    queued = bool(send) and send_compact(rec["thread"], aos_seats.compact_command(rec, ctx))
    if send:
        with rec_mod.locked(path):
            r = rec_mod.load(path)
            if queued:
                r["autoCompacts"] = r.get("autoCompacts", 0) + 1
            else:
                r.pop("autoQueued", None)  # the send failed: try again at the next stop
                r.pop("autoQueuedAt", None)
            rec_mod.save(path, r)
    text = aos_seats.nudge_text(rec, ctx, level, queued=queued, waiting=waiting and level == "max")
    unverified = [s for s, st in others if st == "unverified"]
    if unverified:
        text += (f" Another session ({unverified[0]}) wrote a record for this thread in the last 30 minutes. If it "
                 "still runs, tell the owner.")  # fmt: skip
    return Result(text)


def on_pre_compact(ev: Event, path: Path, cx: Ctx) -> Result:
    rec = rec_mod.load(path)
    if not rec.get("role"):
        return Result()
    if ev.trigger == "manual" and os.environ.get("AOS_COMPACT_GUARD", "").strip().lower() != "off":
        age = rec_mod.age_s(rec.get("lastCompactAt"))
        at = rec.get("compactAt")
        if age is not None and 0 <= age < GUARD_S and at:
            ctx = rec_mod.context_size(ev.transcript) if ev.transcript else None
            if ctx is not None and ctx < at:
                return Result(block=(
                    f"{AUTO_TAG}: /compact dropped: this session compacted {max(1, round(age / 60))} min ago, and "
                    f"its context ({kt(ctx)}) is below the compact point for {rec['role']} ({kt(at)})."
                ))  # fmt: skip
    return Result(f"Keep in the summary: your role ({rec['role']}), every PR, issue and T3 thread id, "
                  "your handoff or state file path, and your next step.")  # fmt: skip


def on_post_compact(ev: Event, path: Path, cx: Ctx) -> Result:
    import aos_protocol

    if not path.exists():
        return Result()
    with rec_mod.locked(path):
        rec = rec_mod.load(path)
        if not rec.get("role"):
            return Result()
        rec.pop("nudged", None)
        rec.pop("autoQueued", None)
        rec.pop("autoQueuedAt", None)
        rec["compactions"] = rec.get("compactions", 0) + 1
        rec["lastCompactAt"] = rec_mod.now_iso()
        # The compaction's boundary line (its postTokens) is written only after this hook returns: the next stop
        # records the size after the compaction.
        rec["postCompact"] = "next-stop"
        rec_mod.stamp(rec)
        rec_mod.save(path, rec)
    # #81: the harness keeps the loaded skill text in context, so a second Skill call only spends context.
    text = (
        f"You were compacted ({rec['role']}). Do not load your skill again: its text is still in context. "
        # #103: 1,292 ToolSearch calls in one week came first after a compaction; each call worked without one.
        "Tools stay loaded after a compaction: do not search for or load them again. "
        "Read your handoff or state file first, then go on from its next step."
    )
    if aos_protocol.is_role(rec["role"]):
        # The summary keeps no rule text, so the role reads its protocol files again (about 4-9k tokens). This notice
        # does it, not the Skill-load one: `protocolNotice` stays set, so a reloaded skill gets no second notice.
        text += f" Before that step, run `{read_cmd(cx)} {rec['role']}` and read its output."
    return Result(text)


# The read nudge (#148). Before a shell command is matched: redirections that write nothing, and one leading `cd x &&`.
NO_WRITE = re.compile(r"\s*(?:&>|\d?>)\s*(?:/dev/null|nul)\b|\s*\d>&\d", re.I)
LEADING_CD = re.compile(r"^\s*cd\s+\S+\s*&&\s*")
WRITES = re.compile(r">|\btee\b")
TOOL_LOCK_S = 0.05  # the fast events wait this long for the record's lock, then skip: a missed nudge is the worst case


def is_read(call: dict, cfg: dict) -> bool:
    """A call that only reads: a `reads.kinds` kind, or a shell command that matches `reads.shell` and writes no file.
    Known limit: a compound command (`a | b`, `a; b`) is matched on its first command only."""
    reads = cfg.get("reads") or {}
    if call.get("kind") in (reads.get("kinds") or []):
        return True
    if call.get("kind") != "shell" or not reads.get("shell"):
        return False
    cmd = LEADING_CD.sub("", NO_WRITE.sub("", str(call.get("command") or "")), count=1)
    if WRITES.search(cmd):
        return False
    try:
        return re.search(reads["shell"], cmd) is not None
    except re.error:
        return False


def on_tool(ev: Event, path: Path, cx: Ctx) -> Result:
    """Count single read-only batches; past `after` in a row, nudge once per `gapMinutes` (#148). A `tool` event (one
    call, no batch) never nudges: the core cannot tell a parallel call from a single one."""
    if ev.name != "tool-batch" or not path.exists():
        return Result()
    try:
        with rec_mod.locked(path, timeout=TOOL_LOCK_S):
            rec = rec_mod.load(path)
            eid = rec.get("execution")
            if isinstance(eid, str) and re.fullmatch(r"e-[a-zA-Z0-9-]+", eid):
                hint = path.with_name(eid + ".pending")
                if hint.is_file() and rec.get("hintStamp") != hint.stat().st_mtime_ns:
                    rec["hintStamp"] = hint.stat().st_mtime_ns
                    rec_mod.save(path, rec)
                    command = checkout_cmd(cx, "message", "aos-message.py")
                    return Result(f"INBOX|pending — run `{command} inbox`")
            cfg = rec.get("readNudge")
            if not isinstance(cfg, dict) or cfg.get("off") is True:
                return Result()
            single = len(ev.tool_calls) == 1 and is_read(ev.tool_calls[0], cfg)
            rec["readRun"] = rec.get("readRun", 0) + 1 if single else 0
            age = rec_mod.age_s(rec.get("lastNudge"))
            due = single and rec["readRun"] >= cfg.get("after", 3) and (
                age is None or age >= float(cfg.get("gapMinutes", 20)) * 60)  # fmt: skip
            if due:
                rec["lastNudge"] = rec_mod.now_iso()
                rec["readRun"] = 0
            rec_mod.save(path, rec)
    except (TimeoutError, OSError):
        return Result()
    return Result(str(cfg.get("text") or "")) if due else Result()


HANDLERS = {
    "skill": on_skill,
    "expansion": on_expansion,
    "stop": on_stop,
    "pre-compact": on_pre_compact,
    "post-compact": on_post_compact,
    "tool-batch": on_tool,
    "tool": on_tool,
}
TEXT_EVENTS = {"skill", "stop", "post-compact"}  # the events that carry the entry's one-time notice


def add_notice(res: Result, path: Path, cx: Ctx) -> Result:
    """The entry's notice, once per session (the record keeps `hookCopyNotice`)."""
    if not cx.notice or res.block or not path.exists():
        return res
    with rec_mod.locked(path):
        rec = rec_mod.load(path)
        if rec.get("hookCopyNotice"):
            return res
        rec["hookCopyNotice"] = True
        rec_mod.save(path, rec)
    return Result(f"{res.text} {cx.notice}".strip())


def usage() -> str:
    return f"usage: aos-seat-hook.py [--harness <name>] <{'|'.join(EVENTS)}>"


def run(harness: str, event: str, stdin, own_scripts: Path | str | None = None, notice: str = "") -> int:
    """Handle one event; returns the exit code. Writes the harness's output through its adapter."""
    if harness == "codex":
        try:
            import aos_hook_codex

            aos_hook_codex.handle(event, json.load(stdin), read_cmd(Ctx(Path(own_scripts) if own_scripts else HERE)))
        except Exception:
            pass
        return 0
    name = ALIASES.get(event, event)
    if name in RETIRED:
        return 0
    if name not in HANDLERS or not re.fullmatch(r"[a-z0-9_]+", harness or ""):
        print(usage(), file=sys.stderr)
        return 2
    try:
        adapter = importlib.import_module(f"aos_hook_{harness}")
    except ImportError:
        print(f"{usage()}\naos-seat-hook.py: no adapter for harness {harness}", file=sys.stderr)
        return 2
    if name not in ("tool-batch", "tool") and not aos_runtime.t3_on():
        return 0  # not a T3 session: no way to compact, so no notice. The read nudge needs no T3 (#148).
    try:
        ev = adapter.parse(name, json.load(stdin))
        if ev is None or not ev.session:
            return 0
        path = rec_mod.record_path(ev.session)
        cx = Ctx(Path(own_scripts) if own_scripts else HERE, notice)
        res = HANDLERS[name](ev, path, cx)
        if name in TEXT_EVENTS:
            res = add_notice(res, path, cx)
        return adapter.emit(name, res)
    except Exception:  # noqa: BLE001 — the hook fails open, always
        return 0
