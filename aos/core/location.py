"""Linux local storage. Fail closed on unrecognized mounts, even for sidecars."""

import os
import re
import stat
from pathlib import Path

LOCAL = {"ext2", "ext3", "ext4", "xfs", "btrfs", "tmpfs", "zfs", "f2fs"}
RESERVE = 256 << 20


def sqlite_uri(path):
    """Escape SQLite URI delimiters in an absolute Linux filename."""
    if not path.is_absolute():
        raise ValueError("Expected an absolute SQLite path")
    return "file:" + str(path).replace("%", "%25").replace("?", "%3F").replace("#", "%23")


def mounts():
    result = {}
    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        mount = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m[1], 8)), line.split()[4])
        result[Path(mount)] = line.split(" - ")[1].split()[0]
    return result


def check(path, table, *, directory=False):
    mount = next(p for p in (path, *path.parents) if p in table)
    if table[mount] not in LOCAL or path.resolve() != path or path.is_symlink():
        raise ValueError(f"Use a private local home: {path}")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        not expected(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
        or (not directory and info.st_nlink != 1)
    ):
        raise ValueError(f"Unsafe storage: {path}")


def private(path, table, create=False):
    check(path, table, directory=True)
    if any((parent / ".git").exists() for parent in (path, *path.parents)):
        raise ValueError(f"Storage inside checkout: {path}")
    if create:
        path.mkdir(mode=0o700, exist_ok=True)
        check(path, table, directory=True)
    if not path.is_dir():
        raise ValueError(f"Missing {path}, repair project")


def database(path, table):
    check(path.parent, table, directory=True)
    for suffix in ("", "-shm", "-wal", "-journal"):
        check(Path(str(path) + suffix), table)


def provision(root, *, reserve=True):
    table = mounts()
    for folder in (
        "",
        "state",
        "events",
        "messages",
        "messages/bodies",
        "messages/attachments",
        "backups",
        "logs",
    ):
        private(root / folder, table, True)
    if not reserve:
        return
    with (root / "state/reserve").open("xb") as reserve:
        os.fchmod(reserve.fileno(), 0o600)
        os.posix_fallocate(reserve.fileno(), 0, RESERVE)
        os.fsync(reserve.fileno())
