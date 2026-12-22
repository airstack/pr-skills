"""Machine configuration and shared private file operations."""
import fcntl
lazy import ipaddress
import json
import os
import stat
lazy import tempfile
import time
from contextlib import contextmanager
lazy from urllib.parse import urlsplit

lazy from .transport import T3Error

ACCESS = ("read-only", "approval-required", "auto-accept-edits", "auto", "full-access")
DEFAULT = dict(enabled=False, url="local", pairing="auto", access="full-access")


def local(host):
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def normalize(url):
    if url == "local":
        url = "http://127.0.0.1:3773/mcp"
    try:
        u = urlsplit(url)
        if (not u.hostname or u.username is not None or u.query or u.fragment
                or any(c.isspace() or c == "\\" for c in url)
                or not (u.scheme == "https" or u.scheme == "http" and local(u.hostname))):
            raise ValueError
        host = f"[{u.hostname}]" if ":" in u.hostname else u.hostname
        if u.port is not None and u.port != (443 if u.scheme == "https" else 80):
            host += f":{u.port}"
        return f"{u.scheme}://{host}{u.path.rstrip('/')}"
    except (AttributeError, TypeError, ValueError):
        raise T3Error("T3 requires HTTPS or loopback HTTP") from None


def origin(url):
    return urlsplit(normalize(url))._replace(path="").geturl()


def private(root, create=False):
    if create:
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        info = root.lstat()
    except FileNotFoundError:
        return False
    if info.st_uid != os.getuid() or info.st_mode != stat.S_IFDIR | 0o700:
        raise T3Error("Unsafe T3 directory")
    return True


def machine(root):
    from aos.host.config import load
    path = root / "config.jsonc"
    data = load(path) if private(root) and path.exists() else {}
    section = data.get("mcp", {})
    if not isinstance(section, dict):
        raise T3Error("Invalid T3 settings")
    cfg = {key: section.get(key, default) for key, default in DEFAULT.items()}
    if type(cfg["enabled"]) != bool or cfg["pairing"] not in ("auto", "manual") or cfg["access"] not in ACCESS:
        raise T3Error("Invalid T3 settings")
    cfg["url"] = normalize(cfg["url"])
    return cfg


def save_machine(root, cfg):
    """Keep settings added by other installed versions when writing known keys."""
    from aos.host.config import load
    path = root / "config.jsonc"
    data = load(path) if path.exists() else {}
    data["mcp"] = data.get("mcp", {}) | cfg
    save(path, data)


def identity(cfg):
    return {k: cfg[k] for k in ("url", "access", "pairing")}


def save(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(data if isinstance(data, bytes) else json.dumps(data).encode())
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            if os.path.exists(f.name):
                os.unlink(f.name)


@contextmanager
def lock(root, name, deadline):
    private(root, True)
    with os.fdopen(os.open(root / name, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600), "r+") as file:
        while True:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise T3Error("T3 pairing is busy · try again") from None
                time.sleep(min(.025, left))
        yield
