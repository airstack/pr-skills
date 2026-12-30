"""Bounded HTTP requests. A response is useful only with the request's nonce."""

import hashlib
import hmac
import http.client
import http.server
import ipaddress
import json
import os
import socket
import socketserver
import queue
import threading
import time
from urllib.parse import urlsplit

from aos.core import Failure, uid
from . import LIMIT, SERIES, VERSION, encode

PROTOCOL = 1


def address(value):
    ip = ipaddress.IPv4Address(value)
    if not ip.is_loopback and ip not in ipaddress.IPv4Network("100.64.0.0/10"):
        raise ValueError("Use a Tailscale address")
    return str(ip)


def endpoint(url):
    parsed = urlsplit(url)
    if parsed.scheme != "http" or parsed.path not in ("", "/") or parsed.query or parsed.fragment or parsed.username:
        raise ValueError("Expected http://address:port")
    return address(parsed.hostname), parsed.port or 7317


def sign(secret, body, *fields):
    prefix = encode(fields) + b"\n"
    return hmac.new(bytes.fromhex(secret), prefix + body, hashlib.sha256).hexdigest()


class Remote:
    def __init__(self, url, token):
        self.host, self.port = endpoint(url)
        self.machine, self.secret = token.split(".")
        if len(bytes.fromhex(self.secret)) != 32:
            raise ValueError("Invalid token")
        self.generation = 0
        self.pool = queue.LifoQueue(4)

    def close(self):
        while not self.pool.empty():
            self.pool.get_nowait()[1].close()

    def request(self, path, data=None, *, method="POST", sending=None, receipts=(), ended=False):
        body = encode(data or {})
        if len(body) > LIMIT:
            raise ValueError("Request exceeds 2 MB")
        nonce = uid()
        generation = str(self.generation)
        headers = {"Machine": self.machine, "Generation": generation, "Nonce": nonce,
                   "Protocol": str(PROTOCOL), "Series": SERIES, "Version": VERSION,
                   "Signature": sign(self.secret, body, method, path, generation, nonce, SERIES, PROTOCOL, VERSION)}
        if receipts:
            headers["Receipts"] = ",".join(receipts)
        if ended:
            headers["Ended"] = "1"
        headers["Proof"] = sign(self.secret, b"", nonce, len(body), headers["Signature"],
                                headers.get("Receipts"), headers.get("Ended"))
        try:
            stamp, conn = self.pool.get_nowait()
            if time.monotonic()-stamp >= 4:
                conn.close()
        except queue.Empty:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=4)
        try:
            if not conn.sock:
                conn.connect()
            conn.sock.settimeout(15 if path == "/v1/link" else 25+len(body)/15000)
            if sending:
                sending()
            conn.request(method, path, body, headers)
            reply = conn.getresponse()
            raw = reply.read()
            expected = sign(self.secret, raw, nonce, reply.status)
            if not hmac.compare_digest(expected, reply.getheader("Signature", "")):
                raise ConnectionError("No signed answer")
            result = json.loads(raw)
            try:
                self.pool.put_nowait((time.monotonic(), conn))
            except queue.Full:
                conn.close()
            return reply.status, result
        except BaseException:
            conn.close()
            raise


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        if self.server.gate:
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    def log_message(self, *args):
        pass

    def handle_one_request(self):
        self.connection.settimeout(5)
        self.gated = False
        if self.server.gate:
            if not self.server.gate.acquire(False):
                self.close_connection = True
                return
            self.gated = True
            self.timer = threading.Timer(5, self.expire)
            self.timer.daemon = True
            self.timer.start()
        try:
            super().handle_one_request()
        finally:
            self.release()

    def expire(self):
        if self.gated:
            try:
                self.connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def release(self):
        if self.gated:
            self.gated = False
            self.timer.cancel()
            self.server.gate.release()

    streaming = False

    def progress(self, timeout):
        # The local CLI can learn the actual role timeout before the wait ends.
        if not self.streaming:
            self.send_response(200)
            self.send_header("Connection", "close")
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            self.streaming = self.close_connection = True
        self.wfile.write(encode(dict(armed=timeout)) + b"\n")

    def do_POST(self):
        secret = None
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 <= size <= LIMIT or "Transfer-Encoding" in self.headers:
                self.send_error(413)
                return
            app = self.server.app
            machine = None
            if self.gated and self.headers["Proof"]:
                machine, expected = app.authenticate(self, size)
                self.release()
                self.connection.settimeout(25)
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError
            if self.gated:
                machine, expected = app.authenticate(self, size, body)
            if machine:
                if not hmac.compare_digest(expected(body), self.headers["Signature"] or ""):
                    self.close_connection = True
                    raise ValueError
                secret = machine["secret"]
                self.release()
            self.connection.settimeout(25)
            data = json.loads(body or b"{}")
            status, result = app.handle(self, machine, data)
        except Failure as exc:
            status, result = 503, dict(error=exc.code, message=exc.details.get("message", exc.code))
        except (KeyError, TypeError, ValueError, AttributeError, RecursionError, OverflowError, IndexError):
            status, result = 400, dict(error="Invalid request")
        if self.gated:
            self.close_connection = True
        raw = encode(result)
        if self.streaming:
            self.wfile.write(raw + b"\n")
            return
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        if secret:
            self.send_header("Signature", sign(secret, raw, self.headers["Nonce"], status))
        self.end_headers()
        self.wfile.write(raw)

    do_GET = do_POST


class Server:
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def handle_error(self, request, client_address):
        import sys
        if not isinstance(sys.exception(), (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


class Local(Server, socketserver.ThreadingUnixStreamServer):
    gate = None

    def __init__(self, path, app):
        self.app = app
        path.unlink(missing_ok=True)
        super().__init__(str(path), Handler)
        os.chmod(path, 0o600)


class TCP(Server, socketserver.ThreadingTCPServer):
    def __init__(self, host, port, app):
        self.app = app
        self.gate = threading.BoundedSemaphore(16)
        super().__init__((address(host), port), Handler)


def disconnected(handler):
    import select
    sock = handler.connection
    return bool(select.select([sock], [], [], 0)[0] and not sock.recv(1, socket.MSG_PEEK))


def start(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def contact(boot):
    return dict(mono=time.monotonic(), wall=time.time(), boot=boot)
