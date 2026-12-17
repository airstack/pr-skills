"""Exercise a local authority from a client without the package, Git or store."""

import json
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path
from time import monotonic, sleep
from uuid import uuid4

from aos.core.api import Caller
from aos.core.history import History
from aos.core.watcher import client
from aos.sdk import connect

# Only the authority receives the workspace name. The client gets the store path
# for one negative check. It cannot see the parent filesystem under /tmp or /home.
CLIENT = r"""
import sys, json, os
assert os.getcwd() == os.environ["HOME"] == "/tmp"
assert not os.path.exists(sys.argv[1])
request=json.loads(sys.argv[2])
def send(op, payload, **options):
    print(json.dumps(dict(request,op=op,payload=payload,**options)), flush=True)
    return json.loads(input())
assert send("protocol.current",{},v=2)["code"]=="unsupported_version"
assert send("protocol.current",{},caller={"seat":"d","execution":"e1"})["code"]=="caller_mismatch"
assert send("board.accept",{"board":7,"comment":9,"lane":"ops"})["code"]=="role_denied"
assert send("watch.wait",{"scope":"lane/wrong","timeout_ms":0})["outcome"]=="refused"
assert send("protocol.current",{},expect={"seat/c":999})["outcome"]=="conflict"
first=send("watch.wait",{"scope":"lane/ops","timeout_ms":3000})
assert first["code"]=="delivered",first
item=first["data"]["delivery"]
assert item["signal"]["subject"]=="board/comment-7-42"
assert send("watch.wait",{})["data"]["delivery"]==item
assert send("watch.ack",{"delivery":item["id"]})["code"]=="acked"
assert send("watch.ack",{"delivery":item["id"]})["code"]=="unchanged"
assert send("watch.wait",{})["data"]["delivery"] is None
assert send("board.read",{"order":"comment-7-42"})["data"]["read"]
"""


@contextmanager
def process(args, cwd, **pipes):
    with subprocess.Popen(args, cwd=cwd, **pipes) as child:
        try:
            yield child
        finally:
            if child.poll() is None:
                child.kill()


def run(home, cwd, req, lead):
    rpc = [
        sys.executable,
        "-I",
        "-m",
        "aos",
        "--workspace",
        home.name,
        "--as",
        "c",
        "e2",
        "--history",
        "rpc",
    ]
    sandbox = [
        "bwrap",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--tmpfs",
        "/tmp",
        "--chdir",
        "/tmp",
        "/usr/bin/python3",
        "-IS",
        "-c",
        CLIENT,
        str(home / "state.sqlite"),
        json.dumps(req),
    ]
    with process(
        rpc,
        cwd,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env={"HOME": cwd, "LANG": "C.UTF-8"},
    ) as authority:
        with process(
            sandbox,
            cwd,
            stdin=authority.stdout,
            stdout=authority.stdin,
            env={"HOME": "/tmp", "LANG": "C.UTF-8"},
        ) as isolated:
            deadline = monotonic() + 8
            while not client.status(home).get("waiting"):
                if isolated.poll() is not None or monotonic() > deadline:
                    raise RuntimeError("isolated client did not arm")
                sleep(0.02)
            order = {"board": 7, "comment": 42, "lane": "ops"}
            assert lead.call("board.accept", order).code == "committed"
            assert lead.call("board.accept", order).code == "duplicate"
            assert isolated.wait(timeout=8) == 0
        authority.stdin.close()
        assert authority.wait(timeout=5) == 0


@contextmanager
def workspace(root):
    home = root / ("pipe" + uuid4().hex)
    home.mkdir(mode=0o700)
    try:
        yield home
    finally:
        shutil.rmtree(home)


def main():
    if not shutil.which("bwrap"):
        raise SystemExit("Requires Linux bubblewrap for filesystem isolation")
    root = Path(__file__).resolve().parents[1] / "local"
    root.mkdir(mode=0o700, exist_ok=True)
    with (
        tempfile.TemporaryDirectory() as cwd,
        workspace(root) as home,
        connect(home) as op,
        connect(home, Caller("d", "e1")) as lead,
        connect(home, Caller("c", "e2")) as lane,
    ):
        assert (
            op.call(
                "seat.bind",
                {
                    "role": "director",
                    "seat": "d",
                    "execution": "e1",
                    "identity": "a",
                },
            ).code
            == "committed"
        )
        assert (
            lead.call(
                "seat.bind",
                {
                    "role": "coordinator",
                    "seat": "c",
                    "execution": "e2",
                    "identity": "b",
                    "parent": "d",
                    "lane": "ops",
                },
            ).code
            == "committed"
        )
        trace = str(uuid4())
        req = {
            "aos": 1,
            "v": 1,
            "fleet": lane.state.fleet,
            "epoch": lane.state.epoch,
            "caller": {"seat": "c", "execution": "e2"},
            "budget_ms": 5000,
            "expect": {},
            "cause": {"root": trace, "parent": trace, "depth": 1},
        }
        try:
            run(home, cwd, req, lead)
            assert not lane.call("board.inbox", {}).data["orders"]
            rows = History(home / "events.sqlite").read()["events"]
            assert any(
                r["root"] == trace and r["type"] == "operation.completed" for r in rows
            )
        finally:
            if client.status(home)["state"] == "running":
                client.request(home, "stop")
                deadline = monotonic() + 3
                while client.status(home)["state"] != "off":
                    if monotonic() > deadline:
                        raise RuntimeError("shutdown timed out")
                    sleep(0.02)
    print(
        "PASS isolated JSON client, blocking wait, retry, ack, scope, causality and version checks"
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    main()
