"""One explicitly initialized authority per local Git common directory."""

import os
import pwd
import sqlite3
import stat
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from .api import Refused


def location(checkout):
    try:
        path = subprocess.check_output(
            [
                "git",
                "-C",
                str(checkout),
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
    except subprocess.SubprocessError as exc:
        raise Refused("fleet.git_required") from exc
    if not path or not Path(path).is_absolute():
        raise Refused("fleet.invalid_location")
    common = Path(path).resolve()
    fs = subprocess.run(
        ["stat", "-f", "-c", "%T", str(common)],
        capture_output=True,
        check=False,
        text=True,
        timeout=5,
    )
    if fs.returncode or fs.stdout.strip() in {
        "nfs",
        "nfs4",
        "smb2",
        "cifs",
        "fuse.sshfs",
        "9p",
        "afs",
        "ceph",
    }:
        raise Refused("fleet.local_filesystem_required")
    return common / "aos"


def host_path():
    path = Path(
        os.environ.get(
            "AOS_HOST_FILE",
            Path(pwd.getpwuid(os.getuid()).pw_dir) / ".local/state/aos/host",
        )
    )
    if not path.is_absolute():
        raise Refused("host.absolute_path_required")
    return path


def host(create=False):
    path = host_path()
    if create:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            with os.fdopen(
                os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
            ) as f:
                f.write(str(uuid4()) + "\n")
                f.flush()
                os.fsync(f.fileno())
        except FileExistsError:
            pass
    try:
        info = path.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != os.getuid()
            or info.st_mode & 0o077
        ):
            raise Refused("host.private_file_required")
        return str(UUID(path.read_text().strip()))
    except (OSError, ValueError) as exc:
        raise Refused("host.enroll_required") from exc


def initialize(root, repository, node, registry, decode):
    from .preflight import require_empty

    require_empty(root.parent)
    if host_path().resolve().is_relative_to(root.parent):
        raise Refused("host.file_inside_git")
    if root.exists() or root.is_symlink():
        raise Refused("fleet.already_enrolled_or_partial")
    if not node or not repository:
        raise Refused("fleet.repository_required")
    with TemporaryDirectory(dir=root.parent, prefix=".aos-init-") as temp:
        staging = Path(temp) / "aos"
        meta = stage(staging, root, repository, node, registry, decode)
        staging.rename(root)
    return meta


def stage(staging, destination, repository, node, registry, decode, *, populate=None):
    """Build an unpublished authority. The caller owns cutover checks and rename."""
    from .engine import Authority
    from .identity import OPERATOR
    from .local_config import primary, settings
    from .store import Store

    machine = host()
    home = primary(destination.parent)
    alias = settings(home, home).get("AOS_MACHINE_ALIAS") or None
    if staging.exists() or staging.is_symlink() or not node or not repository:
        raise Refused("fleet.invalid_staging")
    with closing(Store(staging, decode)) as store:
        authority = Authority(store, registry, OPERATOR)
        with store.db as db:
            db.execute(
                "CREATE TABLE enrollment(singleton INTEGER PRIMARY KEY CHECK(singleton=1),host TEXT,repo TEXT,node TEXT,location TEXT,format INTEGER,primary_alias TEXT)"
            )
            db.execute(
                "INSERT INTO enrollment VALUES(1,?,?,?,?,1,?)",
                (machine, repository.lower(), node, str(destination), alias),
            )
        if populate is not None:
            populate(authority)
        meta = authority.state.describe()
    (staging / "managed").write_text(meta["fleet"] + "\n")
    return meta


def check(root, db, pin=None):
    row = db.execute(
        "SELECT host,repo,node,location,format,fleet,pin FROM enrollment CROSS JOIN authority"
    ).fetchone()
    if (
        not row
        or row[4] != 1
        or row[0] != host()
        or row[3] != str(root)
        or row[5] != (root / "managed").read_text().strip()
    ):
        raise Refused("fleet.enrollment_mismatch")
    if pin and row[6] != pin:
        raise Refused("writer_pin_mismatch")
    return row[1], row[2]


def inspect(root, pin=None):
    if not root.is_dir() or not (root / "managed").is_file():
        raise Refused("fleet.unenrolled")
    info = root.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise Refused("fleet.private_directory_required")
    path = root / "state.sqlite"
    if path.is_symlink() or not path.is_file():
        raise Refused("fleet.store_missing")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        return check(root, db, pin)
