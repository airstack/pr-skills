"""Ask pr-telemetry about one harness session. AOS never opens a transcript.

The contract is `docs/transcript-commands.md` in pr-telemetry.
"""

import json
import os
import re
import shutil
import signal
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
    """Run the tool in its own process group, so that a wrapper leaves nothing behind after a timeout."""
    command = [shutil.which(TOOL) or TOOL, "transcript", *words]
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          errors="replace", env=worker_environment(), start_new_session=True) as process:
        try:
            out, err = process.communicate(timeout=seconds)
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raise
    return subprocess.CompletedProcess(command, process.returncode, out, err)


def parse(text):
    """The JSON object of an answer in the known format. Raise ValueError for anything else."""
    try:
        data = json.loads(text)
    except RecursionError:
        raise ValueError("nested too deeply") from None
    if not isinstance(data, dict) or type(data.get("version")) is not int or data["version"] != VERSION:
        raise ValueError("unknown format")
    return data


def caller():
    """(harness, session, parent) of this process, or empty strings when it is not certain.

    A Claude Code subagent has a session of its own.
    """
    found = [(name, sid) for name, key in SESSION_KEYS.items() if (sid := os.environ.get(key))]
    if len(found) > 1:
        from aos.docs.when import harness

        # An inherited variable can name the session of another agent.
        nearest = harness()
        found = [x for x in found if x[0] == nearest]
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
        found = parse(done.stdout).get("model") if done.returncode == 0 and len(done.stdout) < 4096 else ""
    except (OSError, ValueError, subprocess.SubprocessError):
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
                raise Failure("UNSUPPORTED", message="AOS cannot tell which harness session this is.",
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
                      "AOS does not read transcripts itself.",
                      next="aos read 'aos:setup.md#pr-telemetry'")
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
    if done.returncode == 0 and not structured:
        return done.stdout.rstrip("\n")
    if structured:
        try:
            data = parse(done.stdout)
        except ValueError:
            raise Failure("UNAVAILABLE", message="pr-telemetry gave an answer that AOS cannot read. "
                          "Update AOS and pr-telemetry.") from None
        if done.returncode == 0:
            return data
        error = data.get("error")
        code, text = (error.get("code"), error.get("message")) if isinstance(error, dict) else ("", "")
    else:
        # Print only the error line of the contract. Other lines can hold anything.
        line = re.fullmatch(r"error: (.+) \[(\w+)\]", (done.stderr.strip().splitlines() or [""])[-1])
        text, code = line.groups() if line else ("", "")
    if not isinstance(code, str) or not isinstance(text, str) or not text:
        code, text = "", "pr-telemetry cannot read this session."
    raise Failure(CODES.get(code, "UNAVAILABLE"), message=text, next="aos seat trace --help")
