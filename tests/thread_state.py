"""Shared state and transport-neutral log for the stub CLI and loopback MCP."""
import json
import os
from pathlib import Path
import sys


def count(thread):
    path = Path(os.environ["TEST_CALLS"]).with_suffix("." + thread)
    return path.stat().st_size if path.exists() else 0


def call(command, arg, *args):
    log = Path(os.environ["TEST_CALLS"])
    with log.open("a") as f:
        print(json.dumps([command, arg, *args]), file=f)
    mode = os.environ["TEST_MODE"]
    projects = json.loads(os.environ.get("TEST_PROJECTS", "{}"))
    if mode == "fail-" + command:
        return {"error": {"code": "private"}}

    def state(thread):
        sent = count(thread)
        running = mode == "running" or (sent and mode not in ("stuck", "quick"))
        return {
            "model": "m-b", "providerInstanceId": "fixture",
            "threadId": thread, "projectId": projects.get(thread, "other"), "settledAt": "yesterday",
            "status": "running" if running else "waiting" if mode.startswith("waiting") else mode if mode in ("waiting", "starting", "queued", "preparing", "cancelled", "interrupted") else "completed",
            "settled": not running and mode not in ("unsettled", "snoozed", "cancelled", "interrupted") and not (sent and mode == "stuck"),
            "snoozed": mode == "snoozed",
            "archived": mode == "archived", "pendingRequestCount": int(mode == "question"),
            "waitingForInput": mode == "input", "blockedOnThreadWait": mode in ("blocked","waiting-blocked"),
            "pendingBackgroundTasks": ["task"] if mode in ("background","waiting-background") else [],
            "latestRunId": "new" if sent and mode != "stuck" else "old",
            "activeRunId": "next" if running or mode in ("active","waiting","waiting-background") else None,
        }

    if command == "list":
        ids = os.environ.get("LIST_IDS", "target").split()
        if projects:
            ids = [key for key, path in projects.items() if path == arg]
        elif arg == "other" and "LIST_IDS" not in os.environ:
            ids = ["target", "elsewhere"]
        return {"threads": [{k: v for k, v in state(key).items() if k != "latestRunId"} for key in ids]}
    if command == "send":
        with log.with_suffix("." + arg).open("ab") as f:
            f.write(b"x")
        return {"threadId": arg, "messageId": "message", "runId": "new", "status": "queued", "delivery": "queued"}
    if mode == "deleted":
        return {"error": {"code": "thread_not_found"}}
    return {"thread": state(arg)}


def main():
    assert "T3CODE_THREAD_ID" not in os.environ or not os.environ.get("DETACHED")
    args = sys.argv[1:]
    if args[:2] == ["mcp", "url"]:
        return {"url": os.environ["TEST_URL"]}
    if args[:2] == ["auth", "session"]:
        with Path(os.environ["TEST_CALLS"]).with_suffix(".auth").open("a") as f:
            print(args[2], file=f)
        if args[2] == "issue":
            assert args[args.index("--ttl")+1] == "5m" and "access:write" in args
            return dict(sessionId="temporary", token="session-private")
        return {}
    if args[:2] == ["project", "list"]:
        return {"projects": []}
    _, command, arg, *args = args
    if command == "list":
        assert arg == "--project" and args[-1] == "--json"
        return call("list", args[0])
    if command == "show":
        assert args == ["--json", "--messages", "0"]
        return call("read", arg)
    assert command == "send"
    return call("send", arg, *args)


def stub(directory):
    exe = directory / "t3"
    exe.write_text(f"#!{sys.executable}\nimport sys,json\nsys.path.insert(0,{str(Path(__file__).parent)!r})\n"
                   "from thread_state import main\nr=main()\nsys.stdout.write(json.dumps(r))\nsys.exit(7 if 'error' in r else 0)\n")
    exe.chmod(0o755)
