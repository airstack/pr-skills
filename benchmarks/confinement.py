"""Linux Codex isolation. A single CONNECT destination, with no host DNS inside."""

import contextlib
import os
from pathlib import Path
import select
import signal
import socket
import socketserver
import subprocess
import threading


def relay(a, b):
    while True:
        ready, _, _ = select.select([a, b], [], [], 120)
        if not ready:
            return
        for sock in ready:
            data = sock.recv(65536)
            if not data:
                return
            (b if sock is a else a).sendall(data)


class Inference(socketserver.BaseRequestHandler):
    def handle(self):
        # Never forward a hostname or port supplied by the sandbox.
        self.request.settimeout(10)
        header = b""
        while not header.endswith(b"\r\n\r\n") and len(header) < 8192:
            data = self.request.recv(1)
            if not data:
                return
            header += data
        if header.split(b"\r\n", 1)[0] != b"CONNECT chatgpt.com:443 HTTP/1.1":
            self.request.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            return
        with socket.create_connection(("chatgpt.com", 443), timeout=10) as upstream:
            self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            relay(self.request, upstream)


class Bridge(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.socket(socket.AF_UNIX) as s:
            s.connect("/endpoint")
            relay(self.request, s)


def command(repo, home, binary, endpoint):
    args = [
        "/usr/bin/bwrap",
        "--unshare-all",
        "--die-with-parent",
        "--unshare-user",
        "--disable-userns",
        "--cap-drop",
        "ALL",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--dir",
        "/etc",
        "--dir",
        "/bin",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
    ]
    for path in ("/usr/lib", "/usr/lib64", "/usr/bin/python3", "/etc/ssl/certs", "/usr/share/ca-certificates"):
        args.extend(["--ro-bind", str(Path(path).resolve()), path])
    return [
        *args,
        "--ro-bind",
        str(binary),
        "/bin/codex",
        "--ro-bind",
        str(binary.with_name("codex-code-mode-host")),
        "/bin/codex-code-mode-host",
        "--ro-bind",
        str(Path(__file__).resolve()),
        "/bridge.py",
        "--ro-bind",
        str(endpoint),
        "/endpoint",
        "--ro-bind",
        str(repo),
        str(repo),
        "--bind",
        str(home),
        "/private",
        "--chdir",
        str(repo),
        "/usr/bin/python3",
        "-I",
        "-S",
        "/bridge.py",
    ]


@contextlib.contextmanager
def server(repo, home, binary, *, offline=False):
    endpoint = home.parent / "endpoint"
    with socketserver.ThreadingUnixStreamServer(str(endpoint), Inference) as gateway:
        gateway.daemon_threads = True
        if not offline:
            threading.Thread(target=gateway.serve_forever, daemon=True).start()
        env = dict(
            HOME="/private",
            CODEX_HOME="/private/.codex",
            PATH="/bin",
            LANG="C.UTF-8",
            HTTPS_PROXY="http://127.0.0.1:3119",
            HTTP_PROXY="http://127.0.0.1:3119",
        )
        try:
            with subprocess.Popen(
                command(repo, home, binary, endpoint),
                env=env,
                start_new_session=True,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            ) as child:
                try:
                    yield child
                finally:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(child.pid, signal.SIGKILL)
        finally:
            if not offline:
                gateway.shutdown()


if __name__ == "__main__":
    with socketserver.ThreadingTCPServer(("127.0.0.1", 3119), Bridge) as bridge:
        threading.Thread(target=bridge.serve_forever, daemon=True).start()
        raise SystemExit(subprocess.call(["/bin/codex", "app-server", "--stdio", "--strict-config"]))
