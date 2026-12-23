"""Ask pr-telemetry about one harness session. AOS never opens a transcript.

The contract is `docs/transcript-commands.md` in pr-telemetry.
"""

import json
import os
import shutil
import subprocess

from aos.adapters.harness import AGENT_KEY, SESSION_KEYS, worker_environment
from aos.core.store import Failure

TOOL = "pr-telemetry"
VERSION = 1
MODEL_SECONDS = 1
REPORT_SECONDS = 60
CODES = {"not_found": "UNAVAILABLE", "invalid_session": "USAGE", "out_of_range": "USAGE",
         "unsupported_harness": "UNSUPPORTED"}


def run(words, seconds):
    return subprocess.run([shutil.which(TOOL) or TOOL, "transcript", *words], stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, errors="replace", timeout=seconds, env=worker_environment())


def caller():
    """(harness, session, parent) of this process. A Claude Code subagent has a session of its own."""
    found = [(name, sid) for name, key in SESSION_KEYS.items() if (sid := os.environ.get(key))]
    if len(found) > 1:
        from aos.docs.when import harness

        found = [x for x in found if x[0] == harness()] or found
    if not found:
        return "", "", ""
    name, sid = found[0]
    agent = os.environ.get(AGENT_KEY) if name == "claude" else ""
    return (name, agent, sid) if agent else (name, sid, "")


def model():
    """The model of the caller, or "" for every reason that makes it unknown. This runs in `aos seat start`."""
    name, session, parent = caller()
    if not session or not shutil.which(TOOL):
        return ""
    try:
        done = run(["model", name, session, *(["--parent", parent] if parent else []), "--json"], MODEL_SECONDS)
        data = json.loads(done.stdout) if done.returncode == 0 else {}
        found = data.get("model") if data.get("version") == VERSION else ""
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        return ""
    return found if isinstance(found, str) else ""


def executions(db, where, value):
    """(alias, role, retired, session, parent) for each matching execution, newest first."""
    for alias, role, retired, instance in db.execute(
        "SELECT s.alias,s.role,s.retired IS NOT NULL,e.instance FROM executions e JOIN seats s ON s.id=e.seat "
        f"WHERE {where} ORDER BY e.id DESC", (value,)
    ):
        _, _, native, _, agent, *_ = json.loads(instance)
        if agent or native:
            yield alias, role, retired, agent or native, native if agent else ""


def report(db, structured, *, alias=None, session=None, first=1, limit=None, output=False):
    harness, parent, older, seat = "auto", "", [], None
    if alias:
        alias = "@" + alias.removeprefix("@")
        if not db.execute("SELECT 1 FROM seats WHERE alias=?", (alias,)).fetchone():
            raise Failure("USAGE", message=f"Unknown seat {alias}", next="aos seat list --verbose")
        found = list(executions(db, "s.alias=?", alias))
        if not found:
            raise Failure("UNAVAILABLE", message=f"AOS has no harness session ID for {alias}.", next="aos seat trace --help")
        seat, (session, parent) = found[0][:3], found[0][3:]
        older = [s for s in dict.fromkeys(x[3] for x in found) if s != session]
    else:
        if session:
            session = session.removeprefix("agent-")
        else:
            harness, session, parent = caller()
            if not session:
                raise Failure("UNSUPPORTED", message="This harness gives no session ID, so AOS cannot name its transcript.",
                              next="aos seat trace --session <id>")
        # The last seat that this session held.
        for *facts, sid, known in executions(db, "instr(e.instance,?)", json.dumps(session)):
            if sid == session and facts[0]:
                seat, parent = facts, known or parent
                break
    if session.startswith("-"):
        raise Failure("USAGE", message="Expected a harness session ID.", next="aos seat trace --help")
    if not shutil.which(TOOL):
        raise Failure("UNAVAILABLE", message="aos seat trace needs pr-telemetry, which is not on PATH. "
                      "AOS does not read transcripts itself.", next="aos report session --help")
    words = ["report", harness, session, "--as", "aos seat trace", "--from", str(first)]
    if limit:
        words += ["--limit", str(limit)]
    if parent:
        words += ["--parent", parent]
    if seat:
        name, role, retired = seat
        words += ["--seat", name, *(["--role", role] if role else []), *(["--retired"] if retired else [])]
    for sid in older:
        words += ["--older", sid]
    words += ["--output"] * output + ["--json"] * structured
    try:
        done = run(words, REPORT_SECONDS)
    except subprocess.TimeoutExpired:
        raise Failure("UNAVAILABLE", message=f"pr-telemetry did not answer in {REPORT_SECONDS} seconds.") from None
    except OSError as exc:
        raise Failure("UNAVAILABLE", message=f"Cannot run pr-telemetry: {exc.strerror}") from None
    return answer(done, structured)


def answer(done, structured):
    if done.returncode == 2:
        raise Failure("UNAVAILABLE", message="This pr-telemetry has no matching transcript command. Update pr-telemetry.")
    if done.returncode not in (0, 3):
        raise Failure("UNAVAILABLE", message=f"pr-telemetry failed with exit {done.returncode}.")
    if not structured:
        if done.returncode == 0:
            return done.stdout.rstrip("\n")
        text = done.stderr.strip().removeprefix("error: ")
        code = next((c for c in CODES if text.endswith(f"[{c}]")), "")
        text = text.removesuffix(f" [{code}]")
    else:
        try:
            data = json.loads(done.stdout)
            if data["version"] != VERSION:
                raise Failure("UNAVAILABLE", message=f"Unknown pr-telemetry format {data['version']}. Run aos setup update.")
            if done.returncode == 0:
                return data
            code, text = data["error"]["code"], data["error"]["message"]
        except (ValueError, KeyError, TypeError):
            raise Failure("UNAVAILABLE", message="pr-telemetry gave an answer that AOS cannot read.") from None
    raise Failure(CODES.get(code, "UNAVAILABLE"), message=text or "pr-telemetry cannot read this session.",
                  next="aos seat trace --help")
