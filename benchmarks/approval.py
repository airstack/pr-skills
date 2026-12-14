"""Check the operator's message at the T3 host. The CLI alone omits message provenance."""

import json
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
    command = f"benchmark {directory.name} {','.join(names)}"
    return bool(row and authorized(json.loads(row[0]), active, thread, command) and time.time() < data["expires"])
