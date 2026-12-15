"""Linux CLI isolation. Fixed CONNECT destinations, with no host DNS inside."""

import contextlib
import os
import sys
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
        destinations = getattr(self.server, "destinations", ("chatgpt.com",))
        request = header.split(b"\r\n", 1)[0]
        host = next((d for d in destinations if request == f"CONNECT {d}:443 HTTP/1.1".encode()), None)
        if not host:
            self.request.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
            return
        with socket.create_connection((host, 443), timeout=10) as upstream:
            self.request.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            relay(self.request, upstream)


class Bridge(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.socket(socket.AF_UNIX) as s:
            s.connect("/endpoint")
            relay(self.request, s)


def command(repo, home, binary, endpoint, argv=None):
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
    # Only Grok needs a shell to supervise its embedded Node service.
    if argv and argv[0] == "grok":
        args.extend(["--ro-bind", "/usr/bin/dash", "/bin/sh"])
    if argv is None:
        args.extend(["--ro-bind", str(binary.with_name("codex-code-mode-host")), "/bin/codex-code-mode-host"])
        argv = ["codex", "app-server", "--stdio", "--strict-config"]
    return [
        *args,
        "--ro-bind",
        str(binary),
        "/bin/" + argv[0],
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
        *argv,
    ]


@contextlib.contextmanager
def server(repo, home, binary, *, offline=False, argv=None, destinations=("chatgpt.com",), extra=None, handler=None):
    endpoint = home.parent / "endpoint"
    with socketserver.ThreadingUnixStreamServer(str(endpoint), handler or Inference) as gateway:
        gateway.destinations = destinations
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
        env.update(extra or {})
        try:
            with subprocess.Popen(
                command(repo, home, binary, endpoint, argv),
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
        raise SystemExit(subprocess.call(["/bin/" + sys.argv[1], *sys.argv[2:]]))
