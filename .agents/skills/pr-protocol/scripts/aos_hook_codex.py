"""Bounded lifecycle events only. Never request continuations or compact a session."""

import hashlib
import json
import os

import aos_binding
import aos_seatrec
import aos_state


def handle(event, data):
    if not isinstance(data, dict) or not data.get("session_id") or data.get("hook_event_name") != event:
        return
    if event not in ("SessionStart", "PreCompact", "PostCompact"):
        return
    d = aos_state.read()
    runs = [
        (s, r)
        for s in d["seats"].values()
        if (r := aos_binding.active(s))
        and r["session"] == data["session_id"]
        and r["harness"] == "codex"
        and r["thread"] == os.environ.get("T3CODE_THREAD_ID", "")
        and not r["subagent"]
    ]
    if len(runs) != 1 or data.get("agent_id"):
        return
    seat, run = runs[0]
    if event == "SessionStart":
        return
    path = aos_seatrec.record_path(run["session"])
    with aos_seatrec.locked(path):
        rec = aos_seatrec.load(path)
        marker = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
        if rec.get("boundary") == marker:
            return
        rec.update(boundary=marker, recover=event == "PostCompact", execution=run["id"])
        aos_seatrec.save(path, rec)
    if event == "PostCompact":
        print(
            json.dumps(
                {"systemMessage": f"Resume {seat['skill']} --seat {seat['id']} --recover. Read the handoff first."}
            )
        )
