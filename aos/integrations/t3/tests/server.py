"""Loopback double. Never log request bodies, headers or handler exceptions."""
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import secrets
import threading
import time
from urllib.parse import parse_qsl, urlencode

from aos.integrations.t3 import auth
from tests import thread_state


class Server(ThreadingHTTPServer):
    def __init__(self, case):
        super().__init__(("127.0.0.1", 0), Handler)
        self.base = "http://127.0.0.1:" + str(self.server_port)
        self.url = self.base + "/mcp"
        os.environ["TEST_URL"] = self.url
        self.env = "agents"
        self.requests, self.tokens, self.revoked = [], [], set()
        self.errors, self.pages = {}, {}
        self.delay = 0
        self.access = self.override = self.fault = None
        self.sse = self.text = self.fail_revoke = False
        worker = threading.Thread(target=self.serve_forever, args=(.01,), daemon=True)
        worker.start()
        case.addCleanup(self.server_close)
        case.addCleanup(self.shutdown)

    def handle_error(self, request, client_address):
        pass


class Handler(BaseHTTPRequestHandler):
    disable_nagle_algorithm = True
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def reply(self, data=None, status=200, *, session=False, stream=False):
        body = b"" if data is None else json.dumps(data).encode()
        if stream:
            body = b'data: {"id":"other"}\n\ndata: ' + body + b"\n\n"
        self.send_response(status)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Type", "text/event-stream" if stream else "application/json")
        if session:
            self.send_header("Mcp-Session-Id", "test")
        self.end_headers()
        if self.server.fault == "trickle":
            for byte in body:
                self.wfile.write(bytes([byte]))
                time.sleep(.02)
        else:
            self.wfile.write(body)

    def do_GET(self):
        s = self.server
        if self.path.endswith("/environment"):
            return self.reply(dict(environmentId=s.env))
        if self.path.endswith("/mcp"):
            return self.reply(dict(resource=s.url, authorization_servers=[s.base]))
        return self.reply(dict(issuer=s.base, registration_endpoint=s.base+"/register",
                               token_endpoint=s.base+"/token", revocation_endpoint=s.base+"/revoke"))

    def do_POST(self):
        s = self.server
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        data = json.loads(raw) if self.headers["Content-Type"] == "application/json" else dict(parse_qsl(raw.decode()))
        if self.path == "/api/auth/pairing-token":
            assert self.headers["Authorization"] == "Bearer session-private"
            return self.reply(dict(credential="pair-private"))
        if self.path == "/register":
            assert data["redirect_uris"] == [auth.CALLBACK] and data["token_endpoint_auth_method"] == "none"
            return self.reply(dict(client_id="client"))
        if self.path == "/oauth/mcp/decision":
            a = data["authorization"]
            assert a["client_id"] == "client" and a["redirect_uri"] == auth.CALLBACK
            assert a["code_challenge_method"] == "S256" and data["decision"]["code"] == "pair-private"
            s.challenge, s.access = a["code_challenge"], data["decision"]["access"]
            return self.reply(dict(redirectTo=auth.CALLBACK+"?"+urlencode(dict(state=a["state"], iss=s.base, code="exchange"))))
        if self.path == "/token":
            assert data["client_id"] == "client" and data["redirect_uri"] == auth.CALLBACK
            assert data["code"] == "exchange"
            assert base64.urlsafe_b64encode(hashlib.sha256(data["code_verifier"].encode()).digest()).decode().rstrip("=") == s.challenge
            s.tokens.append(secrets.token_urlsafe())
            return self.reply(dict(access_token=s.tokens[-1], token_type="Bearer", expires_in=2592000,
                                   scope=" ".join(auth.scopes(s.override or s.access))))
        if self.path == "/revoke":
            if s.fail_revoke:
                return self.reply({}, 500)
            s.revoked.add(data["token"])
            return self.reply()
        assert self.path == "/mcp"
        assert all(t in self.headers["Accept"] for t in ("application/json", "text/event-stream"))
        method = data["method"]
        params = data.get("params", {})
        name = params.get("name", method)
        s.requests.append(name)
        if self.headers["Authorization"] not in {"Bearer "+t for t in s.tokens if t not in s.revoked}:
            return self.reply({}, 401)
        if name in s.errors:
            code = s.errors[name].pop(0)
            if not s.errors[name]:
                del s.errors[name]
            return self.reply({}, code)
        if method == "initialize":
            return self.reply(dict(id=data["id"], result=dict(protocolVersion="2025-06-18")), session=True)
        assert self.headers["MCP-Protocol-Version"] == "2025-06-18" and self.headers["Mcp-Session-Id"] == "test"
        if method == "notifications/initialized":
            return self.reply(None, 202)
        args = params["arguments"]
        if hasattr(s, "answer"):
            value = s.answer
        elif name == "t3_environment_read":
            value = dict(environmentId=s.env)
        elif name == "t3_project_list":
            value = dict(projects=[])
        elif name == "t3_thread_list":
            assert args["limit"] == 100
            value = s.pages[args.get("cursor")] if s.pages else thread_state.call("list", args["projectId"])
        elif name == "t3_thread_read":
            assert args["limit"] == args["maxCharsPerItem"] == 1
            value = thread_state.call("read", args["threadId"])
        else:
            assert name == "t3_thread_send" and args["mode"] == "queue" and args["clientRequestId"]
            value = thread_state.call("send", args["threadId"], args["message"])
            if s.fault == "truncated":
                return self.reply(None, stream=True)
        if s.fault == "after" and name == "t3_thread_send":
            value = dict(error=dict(message="Thread target was not found in project other."))
        if s.fault == "after" and name == "t3_thread_send":
            s.fault = None
        if hasattr(s, "answer"):
            value = s.answer
        time.sleep(s.delay)
        result = dict(content=[dict(type="text", text=json.dumps(value))]) if s.text else dict(structuredContent=value)
        result["isError"] = "error" in value
        self.reply(dict(id=data["id"], result=result), stream=s.sse)
