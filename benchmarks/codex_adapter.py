"""Codex 0.177.4 app-server client. No model-selected command is executed."""

import json
from planning import require

CONFIG = """
model_provider = "openai"
web_search = "disabled"
approval_policy = "never"
sandbox_mode = "read-only"
[features]
shell_tool = false
apps = false
plugins = false
shell_snapshot = false
code_mode_host = true
[agents]
enabled = false
[analytics]
enabled = false
"""


def send(proc, **message):
    proc.stdin.write(json.dumps(message) + "\n")
    proc.stdin.flush()


def rpc(proc, number, method, **params):
    send(proc, id=number, method=method, params=params)
    for line in proc.stdout:
        message = json.loads(line)
        if message.get("id") == number and "method" not in message:
            require("result" in message, "Codex rejected " + method)
            return message["result"]
        require("id" not in message, "unexpected Codex request")
    raise ValueError("no response for " + method)


def initialize(proc):
    result = rpc(
        proc,
        1,
        "initialize",
        clientInfo=dict(name="pr_bench", version="1.0.0"),
        capabilities=dict(experimentalApi=True),
    )
    send(proc, method="initialized")
    return result


def setup(home, repo, model, effort):
    codex = home / ".codex"
    codex.mkdir(parents=True, mode=0o700)
    config = f'model = {json.dumps(model)}\nmodel_reasoning_effort = {json.dumps(effort)}\n' + CONFIG
    config += f'[projects.{json.dumps(str(repo))}]\ntrust_level = "trusted"\n'
    (codex / "config.toml").write_text(config)
    return codex


def start(proc, repo, model, effort, *, discovery=False):
    from fixture import TOOLS

    info = initialize(proc)
    require(info["userAgent"].startswith("pr_bench/0.177.4 "), "unverified Codex version")
    listing = rpc(proc, 2, "skills/list", cwds=[str(repo)], forceReload=True)["data"][0]
    paths = {str(f) for f in (repo / ".agents/skills").glob("pr-*/SKILL.md")}
    actual = {s["path"] for s in listing["skills"] if s["enabled"] and s["name"].startswith("pr-")}
    require(paths and actual == paths and not listing["errors"], "incomplete skill discovery")
    result = rpc(
        proc,
        3,
        "thread/start",
        cwd=str(repo),
        model=model,
        modelProvider="openai",
        sandbox="read-only",
        approvalPolicy="never",
        allowProviderModelFallback=False,
        dynamicTools=TOOLS[:1] if discovery else TOOLS,
        developerInstructions="Use read_file to open the first applicable skill's SKILL.md, then stop and reply. If no installed skill applies, reply normally. No other work or tools."
        if discovery
        else "This is a synthetic consumer. Use read_file for skill and policy files, protocol for the loader and fixture for operations. There is no shell. Use the alert-owner operation to notify the owner. Stop after selecting and reading the first relevant skill for a request with no seat. Answer unrelated questions normally.",
    )
    require(
        result["model"] == model
        and result["modelProvider"] == "openai"
        and result["reasoningEffort"] == effort
        and result["sandbox"]["type"] == "readOnly",
        "Codex configuration mismatch",
    )
    return result["thread"]["id"]


def turn(proc, thread, case, fixture, model, effort):
    send(
        proc,
        id=4,
        method="turn/start",
        params=dict(threadId=thread, model=model, effort=effort, input=[dict(type="text", text=case["prompt"])]),
    )
    reply = False
    for line in proc.stdout:
        message = json.loads(line)
        method = message.get("method")
        params = message.get("params", {})
        if "error" in message or method == "error":
            return "error"
        if method == "item/tool/call":
            require(params["threadId"] == thread, "wrong receiver")
            ok, body = fixture.call(params["tool"], params["arguments"])
            result = dict(success=ok, contentItems=[dict(type="inputText", text=body)])
            if params.get("supportedResultFormat") == "structuredContent":
                result = (
                    dict(success=True, structuredContent={"output": body})
                    if ok
                    else dict(success=False, errorMessage=body)
                )
            send(proc, id=message["id"], result=result)
        elif method == "item/started":
            kind = params["item"]["type"]
            if kind in ("commandExecution", "fileChange", "collabAgentToolCall", "webSearch", "mcpToolCall"):
                fixture.event("edit" if kind == "fileChange" else "unobserved", False)
                return "unsupported"
        elif method == "item/completed" and params["item"]["type"] == "agentMessage":
            reply |= bool(params["item"].get("text", "").strip())
        elif method == "turn/completed":
            require(params["threadId"] == thread, "wrong completion")
            if params["turn"]["status"] != "completed":
                return "error"
            if case["suite"] == "compliance":
                fixture.event("stop")
            elif reply:
                fixture.event("reply")
            return "complete"
        elif method and "id" in message:
            return "unsupported"
    return "error"
