"""Local offline transport. Only the service opens the database during a wait."""

import fcntl
import json
import math
import socket
import sys
from pathlib import Path
from time import monotonic, sleep

VERSION = 1
START_LIMIT = 4.0
IO_LIMIT = 2.0


def socket_path(root):
    import os
    from hashlib import blake2b

    path = root / "watch.sock"
    if len(os.fsencode(path)) < 104:
        return str(path)
    if sys.platform != "linux":
        raise OSError("workspace path too long for a local socket")
    # Resolve a short private directory for Linux paths over sockaddr_un's limit.
    digest = blake2b(os.fsencode(root.resolve()), digest_size=16).hexdigest()
    runtime = Path("/tmp") / f"aos-{os.getuid()}-{digest}"
    runtime.mkdir(mode=0o700, exist_ok=True)
    if (
        runtime.is_symlink()
        or runtime.stat().st_uid != os.getuid()
        or runtime.stat().st_mode & 0o077
    ):
        raise OSError("invalid private socket directory")
    return str(runtime / "watch.sock")


def request(root, op, *, io_limit=IO_LIMIT, **fields):
    with socket.socket(socket.AF_UNIX) as conn:
        conn.settimeout(io_limit)
        conn.connect(socket_path(root))
        conn.sendall(
            json.dumps({"version": VERSION, "op": op, **fields}).encode() + b"\n"
        )
        conn.settimeout(io_limit + fields.get("timeout", 0))
        with conn.makefile("rb") as stream:
            line = stream.readline(65536)
    if not line:
        raise ConnectionResetError("watcher exited")
    reply = json.loads(line)
    if reply.get("version") != VERSION:
        raise OSError("incompatible watcher protocol")
    if "error" in reply:
        raise OSError(reply["error"])
    return reply


def status(root, io_limit=IO_LIMIT):
    try:
        return request(root, "status", io_limit=io_limit)
    except (FileNotFoundError, ConnectionError):
        return {"state": "off"}


def launch(root, lock, *, temporary=False):
    # The worker inherits the reservation immediately, even if we are killed
    # before it starts listening. Only the worker keeps the lock after return.
    import os
    import subprocess
    from threading import Thread

    env = {"LANG": "C.UTF-8"}
    if (root / "managed").exists():
        for name in (
            "HOME",
            "PATH",
            "GH_CONFIG_DIR",
            "XDG_CONFIG_HOME",
            "XDG_RUNTIME_DIR",
            "DBUS_SESSION_BUS_ADDRESS",
        ):
            if name in os.environ:
                env[name] = os.environ[name]
        env["GH_PROMPT_DISABLED"] = "1"
    if "AOS_HOST_FILE" in os.environ:
        env["AOS_HOST_FILE"] = os.environ["AOS_HOST_FILE"]
    if temporary:
        env["AOS_TEMPORARY_WATCH"] = "1"
    fd = lock.fileno()
    child = subprocess.Popen(
        [sys.executable, "-I", "-m", "aos.worker", str(root), str(fd)],
        pass_fds=(fd,),
        cwd=Path(__file__).resolve().parents[3],
        env=env,
        start_new_session=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    Thread(target=child.wait, daemon=True).start()
    return child


def ensure(root, budget=START_LIMIT, *, temporary=False):
    root = root.absolute()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    until = monotonic() + budget
    with (root / "owner.lock").open("a") as lock:
        child = None
        while (remaining := until - monotonic()) > 0:
            result = status(root, min(IO_LIMIT, remaining))
            if result["state"] == "running":
                return result
            if child is None:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    pass
                else:
                    child = launch(root, lock, temporary=temporary)
            elif child.poll() is not None:
                raise OSError(
                    "watcher failed to start. Check the workspace and installed environment"
                )
            sleep(min(0.03, remaining))
    raise TimeoutError("watcher startup timed out")


def wait(root, scope, timeout, caller=None, **options):
    if not math.isfinite(timeout) or not 0 <= timeout <= 86400:
        raise ValueError("timeout must be finite and between 0 and 86400 seconds")
    # A warm wait needs one request. All attempts share a single deadline
    # and one startup allowance, even if ownership changes during a wait.
    deadline = monotonic() + timeout
    hard_limit = deadline + START_LIMIT
    for attempt in range(3):
        try:
            reply = request(
                root,
                "wait",
                scope=scope,
                caller=caller,
                timeout=max(0, deadline - monotonic()),
                **options,
            )
            reply.setdefault("mode", "watch")
            if reply["delivery"] is None:
                reply.setdefault(
                    "next",
                    "Run aos inbox list and aos service watcher status. Use aos watch mode manual to opt out for this execution.",
                )
            return reply
        except (FileNotFoundError, ConnectionError):
            if attempt == 2:
                raise
            ensure(
                root,
                min(START_LIMIT, hard_limit - monotonic()),
                temporary=options.get("unified", False),
            )


def background_wait(root, scope, timeout, caller=None, *, text=False, options=None):
    """Replace the CLI with this stdlib-only client so idle waits release plugin memory."""
    import os

    os.execv(
        sys.executable,
        [
            sys.executable,
            "-I",
            "-S",
            __file__,
            str(root),
            scope,
            str(timeout),
            json.dumps(caller),
            "text" if text else "json",
            json.dumps(options or {}),
        ],
    )


if __name__ == "__main__":
    # The parent has already parsed all public options via Click.
    try:
        reply = wait(
            Path(sys.argv[1]),
            sys.argv[2],
            float(sys.argv[3]),
            json.loads(sys.argv[4]) if len(sys.argv) > 4 else None,
            **(json.loads(sys.argv[6]) if len(sys.argv) > 6 else {}),
        )
    except (ValueError, OSError) as exc:
        print(
            f"Watcher unavailable: {exc}. Run aos inbox list and aos service watcher status.",
            file=sys.stderr,
        )
        raise SystemExit(2) from exc
    if sys.argv[5:6] == ["text"]:
        import runpy

        render = runpy.run_path(str(Path(__file__).resolve().parents[1] / "output.py"))[
            "render"
        ]
        print(render("watch", reply))
    else:
        print(json.dumps(reply))
