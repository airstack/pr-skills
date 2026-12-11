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
- The identity record (#103): under T3, one JSON file per T3 thread in the same
  dir, `thread-<hash>.json`, with the seat's signature, role skill and harness
  session id. A seat started in its own thread writes it once with `identity
  set`. The record serves READS only: `board.py sweep|inbox|show`, `pick`,
  `aos-reports.py` and the role check of `t3-thread.py done` call
  `fill_identity`, which fills both `AOS_AGENT` and `AOS_SKILL` only when both
  are unset. A post or write never reads it: a subagent shares its parent's
  thread id, session id and parent process, so a script cannot tell them apart.
  A record whose session id is not this session's, or with no session id here,
  is ignored. The role in the signature (`[<role>|`) must be the skill.
  `t3-thread.py done` deletes the record only when it is this session's and
  names the role done checked.

CLI (exit 0 = done, 1 = no record or refused, 2 = usage or a broken read):

    aos_seats.py identity                          IDENTITY|skill=<skill>|lane=<lane or ->|agent=<signature>
    aos_seats.py identity set <signature> <skill> [--replace] [--lane <lane>]
                                                   write this thread's record. This session's
                                                   record for another skill is refused: a
                                                   subagent in its parent's thread exports
                                                   instead. --replace only when this thread's
                                                   own role changed. --lane: the seat's lane
                                                   (a coordinator in board mode), for `pick --use`
                                                   (#125).
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import aos_env  # noqa: E402
import aos_models  # noqa: E402
import aos_runtime  # noqa: E402

VERSION = 1
TAIL_BYTES = 256 * 1024
RENUDGE_TOKENS = 50_000
MAX_FACTOR = aos_models.COMPACT_MAX_FACTOR  # a record from an older hook with no max
PRUNE_DAYS = 7
# Skills that a role seat loads beside its role: never a role themselves.
NOT_ROLES = {"pr-protocol", "pr-session-report", "pr-status"}


# --- config ---------------------------------------------------------------


def config() -> dict[str, str]:
    """The fleet config: the file AOS_PR_SKILLS_ENV names, else this checkout's .aos-pr-skills/config/pr-skills.env."""
    return aos_env.config(HERE)


def expected_ttl(cfg: dict[str, str]) -> dict[str, str]:
    """`AOS_EXPECT_CACHE_TTL="main=1h sub=5m"` as {"main": "1h", "sub": "5m"}; {} when unset."""
    return dict(kv.split("=", 1) for kv in cfg.get("AOS_EXPECT_CACHE_TTL", "").split() if "=" in kv)


tokens = aos_models.tokens


def auto_compact(cfg: dict[str, str]) -> bool | None:
    """`AOS_AUTO_COMPACT` (kept one release, #115): True for on, False for off, None when unset."""
    v = cfg.get("AOS_AUTO_COMPACT", "").strip().lower()
    return True if v in {"on", "1", "true", "yes"} else False if v else None


def role_key(skill: str) -> str:
    """The role key of a role skill (`pr-coordinator`, `/pr-coordinator`, `plugin:pr-coordinator`); "" for any other."""
    name = skill.split(":")[-1].strip().lstrip("/")
    return "" if name in NOT_ROLES else aos_models.SKILL_ROLES.get(name, "")


def policy(base: Path | None = None) -> dict | None:
    """config.json of the primary checkout of `base`; None when missing or broken (the built-in values apply)."""
    try:
        data = aos_models.read_json(aos_models.config_path(base))
    except aos_models.Bad:
        return None
    return data if isinstance(data, dict) else None


def compaction_for(skill: str, base: Path | None = None) -> dict | None:
    """A role skill's merged compaction values (aos_models.compaction); None when the skill is no role."""
    key = role_key(skill)
    if not key:
        return None
    return {"roleKey": key, **aos_models.compaction(policy(base), key, auto_compact(config()))}


def compact_points(skill: str, base: Path | None = None) -> tuple[int, int] | None:
    """A role skill's (compactAt, compactMax) from config.json (#115); None when the skill is no role."""
    c = compaction_for(skill, base)
    return (c["compactAt"], c["compactMax"]) if c else None


# --- transcripts ----------------------------------------------------------


def _ctx(usage: dict) -> int:
    return sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))


def context_size(transcript: Path, tail: int = TAIL_BYTES) -> int | None:
    """The context size at the session's last main-thread turn; None when the tail holds no turn.

    A compaction after the last turn resets it to the compaction's postTokens.
    """
    try:
        with transcript.open("rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(max(0, size - tail))
            data = f.read()
    except OSError:
        return None
    lines = data.split(b"\n")
    if size > tail:
        lines = lines[1:]  # the first line is cut
    for raw in reversed(lines):
        if not raw.strip():
            continue
        try:
            e = json.loads(raw)
        except ValueError:
            continue
        if e.get("type") == "system" and e.get("subtype") == "compact_boundary":
            return (e.get("compactMetadata") or {}).get("postTokens") or 0
        if e.get("type") == "assistant" and not e.get("isSidechain"):
            msg = e.get("message") or {}
            # An interrupt or an API error writes a `<synthetic>` turn with all-zero usage: not a size.
            size = _ctx(msg.get("usage") or {})
            if size and msg.get("model") != "<synthetic>":
                return size
    return None


# --- records --------------------------------------------------------------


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


def record_path(session: str, d: Path | None = None) -> Path:
    if not re.fullmatch(r"[\w-]+", session):
        raise ValueError(f"not a session id: {session!r}")
    return (d or seats_dir()) / f"{session}.json"


def load(path: Path) -> dict:
    try:
        rec = json.loads(path.read_text(encoding="utf-8"))
        return rec if isinstance(rec, dict) else {}
    except (OSError, ValueError):
        return {}


def save(path: Path, rec: dict) -> None:
    rec["v"] = VERSION
    rec["updated"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    tmp.write_text(json.dumps(rec, sort_keys=True), encoding="utf-8")
    tmp.replace(path)


@contextmanager
def locked(path: Path, timeout: float = 2.0):
    """Hold the record's lock for one read-modify-write. Gives up after `timeout` (the hook fails open)."""
    lock = path.with_suffix(".lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o644)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() > deadline:
                    raise TimeoutError(f"lock busy: {lock}") from None
                time.sleep(0.02)
        yield
    finally:
        os.close(fd)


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


def nudge_text(rec: dict, ctx: int, level: str, queued: bool = False) -> str:
    """The notice. It carries the whole method: the skill's own steps may be gone from the context."""
    role, thread = rec.get("role") or "this seat", rec["thread"]
    first = (rec.get("nudged") or {}).get("count", 1) <= 1
    head = f"Seat notice ({AUTO_TAG}): your context is {kt(ctx)}."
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
    load = "" if rec.get("compactions") else " (ToolSearch `select:mcp__t3-code__t3_thread_send` if not loaded)"
    return (f"{head} {when}{again} If your skill's Context step says to hand off here, do that instead. "
            "To compact:\n"
            "1. Write your handoff or state file (all the next turn needs).\n"
            f'2. Call `t3_thread_send` with `threadId: "{thread}"`, `message: "/compact"`, '
            f'`mode: "queue"`{load}, '
            f'or run `t3 thread send {thread} /compact`.\n'
            "3. End your turn. After the compaction, read your handoff and go on.")  # fmt: skip


def prune(d: Path, now: float | None = None) -> None:
    """Delete seat records not written for PRUNE_DAYS."""
    cutoff = (now or time.time()) - PRUNE_DAYS * 86400
    for p in d.glob("*.json"):
        try:
            if p.stat().st_mtime < cutoff:
                p.unlink(missing_ok=True)
                p.with_suffix(".lock").unlink(missing_ok=True)
        except OSError:
            pass


# --- the identity record (#103) ---------------------------------------------

SIGNATURE = re.compile(r"[^\s]+\[[^\]]+\]@[^\s]+")  # as aos-tag.sh checks it
SKILL_NAME = re.compile(r"[a-z0-9][a-z0-9-]*")
SIGNED_ROLE = re.compile(r"\[([^|\]]+)\|")


def role_matches(agent: str, skill: str) -> bool:
    """The role in the signature `<id>[<role>|<model>:<effort>]@<machine>` is the skill."""
    m = SIGNED_ROLE.search(agent)
    return bool(m) and m.group(1) == skill


def _seats_dir_read() -> Path:
    """The seats dir for a read: no subprocess, and nothing made."""
    override = os.environ.get("AOS_SEATS_DIR")
    return Path(override) if override else aos_env.aos_dir(HERE) / "fleet" / "seats"


def identity_path(thread: str, d: Path | None = None) -> Path:
    # A child's thread id holds `:` and `%`: the file name is a hash of it.
    return (d or _seats_dir_read()) / f"thread-{hashlib.sha256(thread.encode()).hexdigest()[:32]}.json"


def _record(env=None) -> tuple[Path | None, dict]:
    """This thread's record when it is this session's: (path, record). (None, {}) with no T3, no session id, no
    record, or a record of another thread or session (a stale one, left by a crash). Not JSON: ValueError."""
    thread, session = aos_runtime.thread_id(env), aos_runtime.session_id(env)
    if not (thread and session):
        return None, {}
    path = identity_path(thread)
    if not path.exists():
        return None, {}
    rec = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(rec, dict) or rec.get("thread") != thread or rec.get("session") != session:
        return None, {}
    return path, rec


def identity(env=None) -> dict[str, str]:
    """This session's identity from the thread's record, {"agent", "skill", "lane"}; {} when there is none
    (`_record`), or when its signature names another role. For reads only. "lane" is "" when the record has none."""
    path, rec = _record(env)
    agent, skill = str(rec.get("agent") or ""), str(rec.get("skill") or "")
    if path is None or not (agent and skill and role_matches(agent, skill)):
        return {}
    try:
        os.utime(path)  # a live seat's record never ages out (prune)
    except OSError:
        pass
    return {"agent": agent, "skill": skill, "lane": str(rec.get("lane") or "")}


def drop_identity(role: str, env=None) -> str:
    """Delete this thread's record (`t3-thread.py done`). Only this session's record that names `role`: a subagent
    that runs done in its parent's thread deletes nothing. Returns "" when deleted or when there is no record, else
    why it was kept."""
    thread = aos_runtime.thread_id(env)
    if not thread:
        return ""
    try:
        path = identity_path(thread)
        if not path.exists():
            return ""
        rec = identity(env)
        if not rec:
            return "the record is another session's"
        if rec["skill"] != role:
            return f"the record names {rec['skill']}, not {role or 'no role'}"
        path.unlink(missing_ok=True)
        path.with_suffix(".lock").unlink(missing_ok=True)
    except (OSError, ValueError) as exc:
        return f"{type(exc).__name__}: {exc}"  # a record left behind ages out (prune)
    return ""


def fill_identity(env=None) -> None:
    """For a READ only: set `AOS_AGENT` and `AOS_SKILL` from this session's record, when both are unset.

    One set and one unset: no fill. Fails open: with no record, or a broken one, the environment stays as it
    was. A post or write never calls this (#103)."""
    e = os.environ if env is None else env
    if e.get("AOS_AGENT") or e.get("AOS_SKILL"):
        return
    try:
        rec = identity(e)
    except Exception:  # noqa: BLE001 — fail open, always
        return
    if rec:
        e["AOS_AGENT"], e["AOS_SKILL"] = rec["agent"], rec["skill"]


def set_identity(agent: str, skill: str, replace: bool = False, lane: str = "") -> tuple[int, str]:
    """Write this thread's identity record. Returns (exit code, line)."""
    thread, session = aos_runtime.thread_id(), aos_runtime.session_id()
    if not thread:
        return 1, "IDENTITY|refused|t3=no|export AOS_AGENT and AOS_SKILL in each shell call"
    if not session:
        return 1, "IDENTITY|refused|no session id here|export AOS_AGENT and AOS_SKILL in each shell call"
    if not SIGNATURE.fullmatch(agent) or "-->" in agent:
        return 1, f"IDENTITY|refused|not a full signature '<id>[<role>|<model>:<effort>]@<machine>': {agent}"
    if not SKILL_NAME.fullmatch(skill):
        return 1, f"IDENTITY|refused|not a bare skill name: {skill}"
    if not role_matches(agent, skill):
        return 1, f"IDENTITY|refused|the role in the signature is not {skill}: {agent}"
    path = identity_path(thread, seats_dir())
    with locked(path):
        rec = load(path)
        mine = rec.get("session") == session  # another session's record is stale: it is replaced
        if mine and rec.get("skill") and rec["skill"] != skill and not replace:
            # A subagent or read in its parent's thread must never take the parent's record.
            return 1, (f"IDENTITY|refused|this thread's record is {rec['skill']}: a subagent must export instead, "
                       "and never runs identity set")  # fmt: skip
        rec = {"thread": thread, "session": session, "agent": agent, "skill": skill}
        if lane:
            rec["lane"] = lane
        save(path, rec)
    return 0, f"IDENTITY|set|skill={skill}|lane={lane or '-'}|agent={agent}"


def main(argv: list[str]) -> int:
    if argv == ["identity"]:
        try:
            rec = identity()
        except (OSError, ValueError) as exc:
            print(f"IDENTITY|error|{type(exc).__name__}: {exc}")
            return 2
        if not (rec.get("agent") and rec.get("skill")):
            print("IDENTITY|none")
            return 1
        print(f"IDENTITY|skill={rec['skill']}|lane={rec.get('lane') or '-'}|agent={rec['agent']}")  # signature last
        return 0
    rest = argv[4:]
    lane = ""
    if "--lane" in rest:
        i = rest.index("--lane")
        lane = rest[i + 1] if i + 1 < len(rest) else ""
        rest = rest[:i] + rest[i + 2 :]
        if not SKILL_NAME.fullmatch(lane):
            rest = ["--bad"]
    if argv[:2] == ["identity", "set"] and len(argv) >= 4 and rest in ([], ["--replace"]):
        try:
            rc, line = set_identity(argv[2], argv[3], replace=rest == ["--replace"], lane=lane)
        except (OSError, TimeoutError, subprocess.CalledProcessError) as exc:
            rc, line = 2, f"IDENTITY|error|{type(exc).__name__}: {exc}"
        print(line)
        return rc
    print("usage:" + __doc__.split("CLI", 1)[1].split("\n", 1)[1].rstrip(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
