"""Keep scoped observability separate from archived managed installations."""

import os
import stat


def prepare(directory):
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
    for name in ("managed", "state.sqlite"):
        if os.path.lexists(os.path.join(directory, name)):
            raise ValueError("Archive the previous managed installation first")
    path = os.path.join(directory, "events.sqlite")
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
    try:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    except FileExistsError:
        pass
    else:
        os.close(fd)
