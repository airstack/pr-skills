"""Keep scoped observability separate from archived managed installations."""

import os
import stat

STATE_ID = 1095717681


def prepare(directory, name="events.sqlite"):
    if name not in ("events.sqlite", "state.sqlite", "cache.sqlite3"):
        raise ValueError("Unexpected database name")
    require_local(os.path.dirname(os.fspath(directory)))
    try:
        os.mkdir(directory, mode=0o700)
    except FileExistsError:
        pass
    info = os.lstat(directory)
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise ValueError("Private directory required")
    if os.path.lexists(os.path.join(directory, "managed")):
        raise ValueError("Archive the previous managed installation first")
    state = os.path.join(directory, "state.sqlite")
    if name == "events.sqlite" and os.path.lexists(state):
        validate(state)
        # Check the application id without opening a second SQLite connection
        # on every native call. A newly-created, uncheckpointed store can
        # temporarily lack the header. In that case omit capture for this call.
        with open(state, "rb") as stream:
            stream.seek(68)
            if stream.read(4) != STATE_ID.to_bytes(4, "big"):
                raise ValueError("Unrecognized state store")
    path = os.path.join(directory, name)
    validate(path)
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)


def validate(path):
    path = os.fspath(path)
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            info = os.lstat(path + suffix)
        except FileNotFoundError:
            continue
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
            or info.st_nlink != 1
        ):
            raise ValueError("Private database required")


_REMOTE = frozenset(
    {b"nfs", b"nfs4", b"smb2", b"smb3", b"cifs", b"fuse.sshfs", b"9p", b"afs", b"ceph"}
)


def require_local(directory):
    """Reject known shared Linux mounts before SQLite creates sidecars."""
    try:
        device = os.stat(directory).st_dev
        target = f"{os.major(device)}:{os.minor(device)}".encode()
        with open("/proc/self/mountinfo", "rb") as mounts:
            for line in mounts:
                fields = line.split(None, 3)
                if len(fields) == 4 and fields[2] == target:
                    if fields[3].partition(b" - ")[2].partition(b" ")[0] in _REMOTE:
                        raise ValueError("SQLite capture requires a local filesystem")
                    return
    except FileNotFoundError:
        # No Linux mount table on macOS.
        return
