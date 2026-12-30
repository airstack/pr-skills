"""The installed package lives under cli/<version>/lib/aos."""

import fcntl
import os
from functools import cache
from pathlib import Path

# One command per CLI process. Detached workers receive only the trace identifiers.
trace = None
remote = None  # Only the dedicated hub worker sets this.

LIB = Path(__file__).resolve().parents[1]
RELEASE = LIB.parent
VERSION = RELEASE.name if LIB.name == "lib" and RELEASE.parent.name == "cli" else None


@cache
def release_fds():
    """Hold the installed runtime until exit. Pass the lock to detached workers."""
    if not VERSION:
        return ()
    marker = RELEASE / ".aos-release"
    try:
        fd = os.open(marker, os.O_RDONLY | os.O_NOFOLLOW)
        fcntl.flock(fd, fcntl.LOCK_SH)
        # Prune may have won the lock and renamed the tree after open().
        if not os.path.samestat(os.fstat(fd), marker.stat()):
            raise FileNotFoundError
    except OSError:
        raise SystemExit(
            f"AOS {VERSION} unavailable. Run aos setup install {VERSION}."
        ) from None
    return (fd,)

GITHUB_TIMING = {"request": 8.0, "lease": 45.0}
