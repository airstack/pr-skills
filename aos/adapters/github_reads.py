"""One GitHub connection for the bounded reads of a poll process."""

import json
import os
from pathlib import Path
import re
import signal
import subprocess
import threading
import time
from urllib.parse import urljoin, urlsplit

from .github import APIError, api, decode


HOST = "api.github.com"


def standard_route():
    if os.getenv("GH_HOST"):
        return False
    if any(value and key.lower() in ("http_proxy", "https_proxy", "all_proxy")
           for key, value in os.environ.items()):
        return False
    config = os.getenv("XDG_CONFIG_HOME") or Path.home() / ".config"
    root = Path(os.getenv("GH_CONFIG_DIR") or Path(config) / "gh")
    # gh writes empty defaults. Leave custom routing and ambiguous values to gh.
    for name in ("config.yml", "hosts.yml"):
        try:
            lines = (root / name).read_bytes().splitlines()
        except FileNotFoundError:
            continue
        except OSError:
            return False
        empty = None
        for line in lines:
            content = line.lstrip()
            if not content or content.startswith(b"#"):
                continue
            indent = len(line) - len(content)
            if empty is not None and indent > empty:
                return False
            empty = None
            if re.search(rb"\b(http_unix_socket|api_host)\b", content):
                if not re.fullmatch(rb"""(?:http_unix_socket|api_host)\s*:\s*(?:''|"")?""", content.rstrip()):
                    return False
                empty = indent
    return True


def remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise APIError("transport unavailable", diagnostic="GitHub timeout")
    return left


def expired(*_):
    raise APIError("transport unavailable", diagnostic="GitHub timeout")


def connect(timeout):
    # Socket timeouts do not bound DNS. Only the caller can send a request.
    from http.client import HTTPSConnection, HTTPException

    ready = threading.Condition()
    finished = abandoned = False
    connection = None

    def open_socket():
        nonlocal connection, finished
        conn = None
        try:
            conn = HTTPSConnection(HOST, timeout=timeout)
            conn.connect()
        except (OSError, HTTPException, ValueError):
            if conn:
                conn.close()
            conn = None
        with ready:
            if abandoned and conn:
                conn.close()
            else:
                connection = conn
                finished = True
                ready.notify()

    with ready:
        threading.Thread(target=open_socket, daemon=True).start()
        try:
            ready.wait_for(lambda: finished, timeout)
            return connection
        finally:
            abandoned = True


def reason(body, token):
    try:
        data = json.loads(body)
    except (ValueError, RecursionError):
        return ""
    if isinstance(data, dict) and isinstance(data.get("message"), str):
        return data["message"].replace(token.decode(), "[redacted]")
    return ""


class Reads:
    token = None
    connection = None

    def login(self, deadline):
        self.token = b""
        if not standard_route():
            return
        try:
            login = subprocess.run(
                ["gh", "auth", "token", "--hostname", "github.com", "--no-refresh"],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=remaining(deadline),
            )
        except (OSError, subprocess.TimeoutExpired):
            return
        if not login.returncode and re.fullmatch(rb"[!-~]+", login.stdout.strip()):
            self.token = login.stdout.strip()

    def __call__(self, path, method="GET", data=None, timeout=8, headers=(), *, account=None, response=None):
        query = (path == "graphql" and method == "POST" and isinstance(data, dict)
                 and data.get("query", "").startswith("query(") and "mutation" not in data["query"])
        get = method == "GET" and path.startswith("repos/") and data is None
        if (account is not None or not (query or get) or threading.current_thread() != threading.main_thread()
                or signal.getitimer(signal.ITIMER_REAL)[0]):
            return api(path, method, data, timeout, headers, account=account, response=response)

        deadline = time.monotonic() + timeout
        if self.token is None:
            self.login(deadline)
        if self.token:
            result = self.read(path, method, data, headers, deadline)
            if result and result[0] != 401:
                status, head, body = result
                message = reason(body, self.token) if status > 299 and status != 304 else ""
                return decode(path, method, data, headers, response, str(status), head, body, reason=message)
            # gh may renew an expired token or have a different trust store.
            self.token = b""
            if self.connection:
                self.connection.close()
        return api(path, method, data, remaining(deadline), headers, response=response)

    def read(self, path, method, data, headers, deadline):
        # Polls run in the main thread of a dedicated process. Socket timeouts
        # alone would let a slow response reset the budget on every read.
        previous = signal.signal(signal.SIGALRM, expired)
        try:
            signal.setitimer(signal.ITIMER_REAL, remaining(deadline))
            result = self.request(path, method, data, headers, deadline)
            remaining(deadline)
            return result
        except APIError:
            if self.connection:
                self.connection.close()
            raise
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
            signal.signal(signal.SIGALRM, previous)

    def request(self, path, method, data, headers, deadline):
        from http.client import HTTPException
        from ssl import SSLCertVerificationError

        fields = {"Accept": "*/*", "X-GitHub-Api-Version": "2022-11-28",
                  "User-Agent": "AOS", "Authorization": b"token " + self.token}
        for header in headers:
            key, value = header.split(":", 1)
            fields[key] = value.strip()
        body = None
        if data is not None:
            fields["Content-Type"] = "application/json; charset=utf-8"
            body = json.dumps(data).encode()
        target = "/" + path
        retry = True
        redirects = 0
        while True:
            reused = self.connection is not None and self.connection.sock is not None
            try:
                if not reused:
                    self.connection = connect(remaining(deadline) / 2)
                    if self.connection is None:
                        return None
                conn = self.connection
                conn.timeout = remaining(deadline)
                if conn.sock:
                    conn.sock.settimeout(conn.timeout)
                conn.request(method, target, body, fields)
                with conn.getresponse() as result:
                    payload = result.read()
                    if method != "GET" or result.status not in (301, 302, 303, 307, 308):
                        return result.status, result.headers.as_string(maxheaderlen=0).encode(), payload
                    location = result.getheader("Location")
                    redirects += 1
                    if not location or redirects >= 10:
                        raise APIError("invalid GitHub redirect")
                    url = urlsplit(urljoin(f"https://{HOST}{target}", location))
                    if url.scheme != "https" or url.netloc.lower() not in (HOST, HOST + ":443"):
                        raise APIError("invalid GitHub redirect")
                    target = url._replace(scheme="", netloc="", fragment="").geturl() or "/"
            except SSLCertVerificationError:
                return None
            except (OSError, HTTPException, ValueError) as exc:
                if reused and retry and isinstance(exc, ConnectionError):
                    self.connection.close()
                    self.connection = None
                    retry = False
                    continue
                raise APIError("transport unavailable", diagnostic=f"HTTPS {type(exc).__name__}") from None
