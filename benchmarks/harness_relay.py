"""Runs inside the harness container only. It moves bytes and decides nothing (#199).

`gateway PORT -- ARGV...` listens on loopback PORT, relays each connection to the gateway
socket and runs the harness. `tools` relays its own stdio to the host tool socket. That is how
a harness starts its MCP server. The host on the far side of each socket enforces every rule.
"""

import os
import select
import socket
import socketserver
import subprocess
import sys
import threading

GATEWAY = "/run/bench/gateway.sock"
TOOLS = "/run/bench/tools.sock"


def relay(a, b):
    while True:
        ready, _, _ = select.select([a, b], [], [], 300)
        if not ready:
            return
        for sock in ready:
            data = sock.recv(65536)
            if not data:
                return
            (b if sock is a else a).sendall(data)


class Bridge(socketserver.BaseRequestHandler):
    def handle(self):
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(GATEWAY)
            relay(self.request, s)


def tools():
    with socket.socket(socket.AF_UNIX) as s:
        s.connect(TOOLS)
        fds = [0, s.fileno()]
        while fds:
            for fd in select.select(fds, [], [], 300)[0]:
                data = os.read(fd, 65536)
                if not data:
                    if fd == 0:
                        s.shutdown(socket.SHUT_WR)
                        fds.remove(0)
                        continue
                    return
                if fd == 0:
                    s.sendall(data)
                else:
                    os.write(1, data)


def main(argv):
    if argv[:1] == ["tools"]:
        return tools()
    port, sep, *command = argv[1:]
    if argv[0] != "gateway" or sep != "--" or not command:
        return 2
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    with socketserver.ThreadingTCPServer(("127.0.0.1", int(port)), Bridge) as bridge:
        bridge.daemon_threads = True
        threading.Thread(target=bridge.serve_forever, daemon=True).start()
        return subprocess.call(command)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
