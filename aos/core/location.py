"""Resolve the local AOS directory beside the Git common directory."""

import subprocess
from pathlib import Path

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
