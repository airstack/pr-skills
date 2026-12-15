"""Offline read broker worker. It runs only inside the disposable probe container (#199).

The trusted runner passes this source with -c. It speaks one JSON object per line on stdio.
The first line carries the fixture files as data. The worker writes them under ./fixture
and serves three fixed operations on those files only: list, read and search.
It never runs a command, follows a link or opens a path outside its own allowlist.
Errors are fixed codes. Raw error text never leaves the container.
The runner checks every reply against its own copy of the fixture and counts the bytes itself.
"""

import base64
import json
import os
import stat
import sys

RESULT = 65536  # Largest read or snippet total in one reply.
REQUEST = 1024  # Largest request line.
SETUP = 1 << 20  # Largest setup line.
PATTERN = 64  # Longest literal search pattern.
HITS = 16  # Most search hits in one reply.
SNIPPET = 160  # Bytes kept from each matching line.


def plain(path):
    return (
        type(path) is str
        and 0 < len(path) <= 200
        and path.isascii()
        and path.isprintable()
        and all(p not in ("", ".", "..") for p in path.split("/"))
    )


def opened(root, path):
    """Open a regular allowlisted file without following links. Return its bytes."""
    fd = os.open(os.path.join(root, path), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("special")
        data = b""
        while chunk := os.read(fd, RESULT):
            data += chunk
            if len(data) > SETUP:
                raise OSError("size")
        return data
    finally:
        os.close(fd)


def serve(request, root, paths):
    op = request.get("op")
    keys = dict(list={"id", "op"}, read={"id", "op", "path", "start", "length"}, search={"id", "op", "pattern"})
    if op not in keys or set(request) != keys[op] or type(request["id"]) is not int:
        return dict(error="request")
    if op == "list":
        return dict(paths=sorted(paths))
    if op == "read":
        path, start, length = request["path"], request["start"], request["length"]
        if type(start) is not int or type(length) is not int or start < 0 or not 0 < length <= RESULT:
            return dict(error="request")
        if not plain(path) or path not in paths:
            return dict(error="path")
        try:
            data = opened(root, path)
        except OSError:
            return dict(error="file")
        chunk = data[start : start + length]
        return dict(data=base64.b64encode(chunk).decode(), eof=start + len(chunk) >= len(data))
    pattern = request["pattern"]
    if type(pattern) is not str or not 0 < len(pattern) <= PATTERN or not (pattern.isascii() and pattern.isprintable()):
        return dict(error="request")
    hits, truncated = [], False
    for path in sorted(paths):
        try:
            data = opened(root, path)
        except OSError:
            return dict(error="file")
        for number, line in enumerate(data.split(b"\n"), 1):
            if pattern.encode() in line:
                if len(hits) == HITS:
                    truncated = True
                    break
                hits.append(dict(path=path, line=number, text=base64.b64encode(line[:SNIPPET]).decode()))
    return dict(hits=hits, truncated=truncated)


def main():
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    line = stdin.readline(SETUP + 1)
    setup = json.loads(line) if len(line) <= SETUP else None
    if type(setup) is not dict or not setup or not all(plain(p) and type(t) is str for p, t in setup.items()):
        raise SystemExit("setup")
    os.mkdir("fixture", 0o700)
    root = os.path.realpath("fixture")
    for path, text in setup.items():
        target = os.path.join(root, path)
        os.makedirs(os.path.dirname(target), 0o700, exist_ok=True)
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400)
        with os.fdopen(fd, "wb") as f:
            f.write(base64.b64decode(text, validate=True))
    paths = frozenset(setup)
    stdout.write(b'{"ready":true}\n')
    stdout.flush()
    while line := stdin.readline(REQUEST + 1):
        try:
            request = json.loads(line) if len(line) <= REQUEST else None
        except ValueError:
            request = None
        if type(request) is not dict:
            # A malformed or oversized line ends the session. The runner reports it.
            stdout.write(b'{"error":"request"}\n')
            stdout.flush()
            return
        if request == {"op": "end"}:
            return
        reply = serve(request, root, paths)
        stdout.write(json.dumps(dict(id=request.get("id"), **reply)).encode() + b"\n")
        stdout.flush()


if __name__ == "__main__":
    main()
