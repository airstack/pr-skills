"""Check the operator's message at the T3 host. The CLI alone omits message provenance."""

from datetime import datetime
import json
import re
import os
from pathlib import Path
import sqlite3
import subprocess
import time
from contextlib import closing


def authorized(message, active, thread, command):
    return bool(
        active
        and message.get("role") == "user"
        and message.get("createdBy") == "user"
        and message.get("creationSource") in ("web", "mobile")
        and message.get("runId") == active
        and message.get("threadId") == thread
        and message.get("text", "").strip() == command
    )


def label(directory, data):
    """A visible fingerprint binds the choice to this plan without a typed command."""
    kind = "inbox" if data.get("mode") == "inbox" else "smoke"
    return f"{'+'.join(data['profiles'])} {kind} ({data['limits']['launches']} launches, {directory.name[:24]})"


def choices(labels):
    if len(labels) == 1:
        yield "Once this turn — " + labels[0]
    yield "This session — " + " / ".join(labels)


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def confirmed(message, request, active, thread, expected):
    """Only a resolved T3 user-input answer qualifies. Ignore generated wake messages."""
    if not (
        active
        and message.get("threadId") == thread
        and message.get("role") == "user"
        and message.get("createdBy") == "user"
        and message.get("creationSource") == "server"
        and message.get("runId")
        and request.get("kind") == "user_input"
        and request.get("status") == "resolved"
        and abs(timestamp(message["createdAt"]) - timestamp(request["resolvedAt"])) < 2
    ):
        return False
    answer = request.get("answers", {}).get("0")
    if not answer or message.get("text") != "Which live benchmarks may I run?\n" + answer:
        return False
    once = "Once this turn — "
    session = "This session — "
    if answer.startswith(once):
        return message["runId"] == active and answer == once + expected
    labels = answer.removeprefix(session).split(" / ")
    return (
        answer.startswith(session)
        and expected in labels
        and all(re.fullmatch(r"[a-z+]+ (inbox|smoke) \(\d+ launches, [a-f0-9]{24}\)", item) for item in labels)
    )


def verified_scope(directory, data, names):
    thread = os.environ.get("T3CODE_THREAD_ID")
    if "CI" in os.environ or not thread or time.time() >= data["expires"]:
        return False
    home = Path.home()
    cli = home / ".local/bin/t3"
    result = subprocess.run(
        [cli, "thread", "show", thread, "--base-dir", home / ".t3", "--messages", "1", "--json"],
        capture_output=True,
        text=True,
        timeout=12,
        check=True,
    )
    active = json.loads(result.stdout)["thread"]["activeRunId"]
    db = home / ".t3/userdata/statev2.sqlite"
    with closing(sqlite3.connect(db.as_uri() + "?mode=ro", uri=True)) as conn:
        row = conn.execute(
            """SELECT payload_json FROM orchestration_v2_projection_messages
            WHERE thread_id=? AND role='user' ORDER BY created_at DESC LIMIT 1""",
            (thread,),
        ).fetchone()
        if not row or not active:
            return False
        command = f"benchmark {directory.name} {','.join(names)}"
        if authorized(json.loads(row[0]), active, thread, command):
            return time.time() < data["expires"]
        # The next human message cancels the session, even if the operator changes
        # their mind in ordinary prose. CI and delegated completions do not spend it.
        row = conn.execute(
            """SELECT payload_json FROM orchestration_v2_projection_messages
            WHERE thread_id=? AND role='user' AND json_extract(payload_json,'$.createdBy')='user'
            ORDER BY created_at DESC LIMIT 1""",
            (thread,),
        ).fetchone()
        request = conn.execute(
            """SELECT payload_json FROM orchestration_v2_projection_runtime_requests
            WHERE thread_id=? AND kind='user_input' ORDER BY created_at DESC LIMIT 1""",
            (thread,),
        ).fetchone()
        return bool(
            row
            and request
            and names == list(data["profiles"])
            and confirmed(json.loads(row[0]), json.loads(request[0]), active, thread, label(directory, data))
            and time.time() < data["expires"]
        )
