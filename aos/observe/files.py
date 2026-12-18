"""Keep scoped observability separate from archived managed installations."""

import os
import stat


STATE_ID = 1095717681


def prepare(directory, name="events.sqlite"):
    if name not in ("events.sqlite", "state.sqlite", "cache.sqlite3"):
        raise ValueError("Unexpected database name")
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
