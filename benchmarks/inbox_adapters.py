"""One-shot behavioral probes. No transcript, private settings or model prose in results."""

import http.client
import http.server
import json
import os
from pathlib import Path
import shutil
import signal
import threading

import codex_adapter as cx
from confinement import server
from planning import require, read

# Each route has one approved CLI and model. No model fallback.
ROUTES = {
    "astra": ("codex", "openai", "gpt-6.3-astra", "high", "0.177.4"),
    "opus": ("claude", "local-proxy", "claude-opus-5-5", "medium", "2.1.346"),
    "hydrogen": ("agy", "google", "gemini-4-hydrogen", "high", "1.5.31"),
    "grok": ("grok", "cursor", "grok-4.7", "default", "2.0.5"),
}
HOSTS = {"grok": ("api2.cursor.sh",), "claude": ()}
AUTH = {
    "grok": ".grok/auth.json",
    "codex": ".codex/auth.json",
}


def credential(cli):
    if cli == "claude":
        path = os.environ.get("BENCH_CLAUDE_TOKEN_FILE")
        require(path, "Claude proxy token file required")
        return Path(path)
    require(cli in AUTH, "unsupported live adapter")
    return Path.home() / AUTH[cli]


def claude_gateway(token, model):
    """Do not expose the local proxy token or its other API paths to the sandbox."""

    lock = threading.Lock()
    sent = False

    class Proxy(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_POST(self):
            if self.path.split("?")[0] != "/v1/messages" or self.headers.get("Transfer-Encoding"):
                return self.send_error(403)
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 2_000_000:
                return self.send_error(400)
            body = self.rfile.read(size)
            data = json.loads(body)
            nonlocal sent
            with lock:
                if data.get("model") != model or data.get("tools") or sent:
                    return self.send_error(403)
                sent = True
            headers = {
                k: self.headers[k] for k in ("Content-Type", "anthropic-version", "anthropic-beta") if k in self.headers
            }
            headers["Authorization"] = "Bearer " + token
            conn = http.client.HTTPConnection("127.0.0.1", 8317, timeout=85)
            try:
                conn.request("POST", "/v1/messages", body, headers)
                response = conn.getresponse()
                self.send_response(response.status)
                self.send_header("Content-Type", response.getheader("Content-Type", "application/json"))
                self.end_headers()
                while chunk := response.read1(65536):
                    self.wfile.write(chunk)
            finally:
                conn.close()

    return Proxy


def prepare(cli, model, effort, home, prompt):
    home.mkdir(mode=0o700)
    common = ["--model", model, "--output-format"]
    opts = dict(destinations=HOSTS[cli])
    if cli == "claude":
        token = credential(cli).read_text().strip()
        require(token and "\n" not in token and "\r" not in token, "invalid token")
        opts.update(
            handler=claude_gateway(token, model),
            extra=dict(
                ANTHROPIC_BASE_URL="http://127.0.0.1:3119",
                ANTHROPIC_AUTH_TOKEN="fixture",
                CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
                NO_PROXY="127.0.0.1",
            ),
        )
        args = [
            "--print",
            "--tools",
            "",
            "--strict-mcp-config",
            "--setting-sources",
            "",
            "--no-session-persistence",
            "--max-turns",
            "1",
            "--effort",
            effort,
            *common,
            "json",
            prompt,
        ]
    else:
        dest = home / AUTH[cli]
        dest.parent.mkdir(mode=0o700, parents=True)
        require(cli == "grok", "unsupported live adapter")
        session = read(credential(cli))["cursor::session"]
        dest.write_text(json.dumps({"cursor::session": session}))
        dest.chmod(0o600)
        args = [
            # Empty strings enable defaults in this version. Deny all known tools too.
            "--tools",
            "none",
            "--disallowed-tools",
            "run_terminal_command,read_file,search_replace,list_dir,grep,todo_write,search_tool,use_tool,"
            "send_feedback,write,exit_plan_mode,ask_user_question,image_gen,image_edit,image_to_video,"
            "reference_to_video,Delete,glob",
            "--disable-web-search",
            "--no-memory",
            "--no-subagents",
            "--no-plan",
            "--permission-mode",
            "dontAsk",
            "--max-turns",
            "1",
            *common,
            "streaming-messages-json",
            "-p",
            prompt,
        ]
    return dict(argv=[cli, *args], **opts)


def check_grok(records, model):
    init = [r for r in records if r.get("type") == "system" and r.get("subtype") == "init"]
    require(
        len(init) == 1
        and init[0].get("model") == model
        and init[0].get("tools") == []
        and init[0].get("mcp_servers") == []
        and init[0].get("permissionMode") == "dontAsk",
        "unverified Grok tool policy",
    )


def parse(stream, model):
    records = [json.loads(line) for line in stream.splitlines() if line.strip()]
    require(records and all(isinstance(r, dict) for r in records), "invalid event")
    if model == ROUTES["grok"][2]:
        check_grok(records, model)
    result = records[-1]
    require(
        result.get("type") == "result"
        and result.get("subtype") == "success"
        and not result.get("is_error")
        and result.get("num_turns") == 1
        and isinstance(result.get("result"), str),
        "incomplete decision",
    )
    observed = set(result.get("modelUsage", {}))
    for r in records:
        if r.get("type") == "assistant":
            message = r["message"]
            if message.get("model"):
                observed.add(message["model"])
            require(
                all(block["type"] in ("text", "thinking", "redacted_thinking") for block in message["content"]),
                "unexpected tool",
            )
    require(observed == {model}, "unverified model")
    return result["result"]


def codex(repo, home, binary, prompt, model, effort):
    private = cx.setup(home, repo, model, effort)
    auth = read(credential("codex"))
    require(auth["auth_mode"] == "chatgpt", "requires ChatGPT")
    tokens = {k: auth["tokens"][k] for k in ("account_id", "access_token", "id_token")}
    tokens["refresh_token"] = ""
    (private / "auth.json").write_text(
        json.dumps(dict(auth_mode="chatgpt", tokens=tokens, last_refresh=auth["last_refresh"]))
    )
    with server(repo, home, binary) as child:
        cx.initialize(child)
        result = cx.rpc(
            child,
            2,
            "thread/start",
            cwd=str(repo),
            model=model,
            modelProvider="openai",
            sandbox="read-only",
            approvalPolicy="never",
            allowProviderModelFallback=False,
            dynamicTools=[],
        )
        require(
            result["model"] == model and result["modelProvider"] == "openai" and result["reasoningEffort"] == effort,
            "route mismatch",
        )
        thread = result["thread"]["id"]
        cx.send(
            child,
            id=3,
            method="turn/start",
            params=dict(threadId=thread, model=model, effort=effort, input=[dict(type="text", text=prompt)]),
        )
        answer = []
        for line in child.stdout:
            msg = json.loads(line)
            method = msg.get("method")
            params = msg.get("params", {})
            require(
                "error" not in msg and method not in ("error", "item/tool/call", "model/rerouted"), "unexpected event"
            )
            if method == "item/completed":
                item = params["item"]
                require(item["type"] in ("userMessage", "agentMessage", "reasoning"), "unexpected tool")
                if item["type"] == "agentMessage":
                    answer.append(item["text"])
            if method == "turn/completed":
                require(
                    params["threadId"] == thread and params["turn"]["status"] == "completed" and len(answer) == 1,
                    "missing reply",
                )
                return answer[0]
        raise ValueError("missing completion")


def timeout(*_):
    raise TimeoutError("decision timed out")


def check_version(repo, home, binary, cli, version):
    home.mkdir()
    with server(repo, home, binary, argv=[cli, "--version"], offline=True) as child:
        output = child.communicate(timeout=10)[0].split()
        require(child.returncode == 0 and version in output, "wrong CLI version")
    (home.parent / "endpoint").unlink(missing_ok=True)


def invoke(name, repo, prompt, seconds):
    cli, _, model, effort, version = ROUTES[name]
    binary = Path(shutil.which(cli)).resolve()
    home = repo.parent / "isolated"
    previous = signal.signal(signal.SIGALRM, timeout)
    signal.alarm(seconds)
    try:
        check_version(repo, repo.parent / "version", binary, cli, version)
        if cli == "codex":
            return codex(repo, home, binary, prompt, model, effort)
        with server(repo, home, binary, **prepare(cli, model, effort, home, prompt)) as child:
            out = child.communicate(timeout=seconds)[0]
            require(child.returncode == 0, "CLI failure")
            return parse(out, model)
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
