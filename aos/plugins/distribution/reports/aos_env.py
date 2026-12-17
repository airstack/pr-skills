"""Read private report settings without opening any fleet state."""

import re
import subprocess
from pathlib import Path


def common(root):
    return Path(
        subprocess.check_output(
            [
                "git",
                "-C",
                root,
                "rev-parse",
                "--path-format=absolute",
                "--git-common-dir",
            ],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    )


def config(root):
    result = {}
    try:
        base = common(root)
    except subprocess.CalledProcessError:
        return result
    for checkout, filename in (
        (root, "pr-skills.env"),
        (base.parent, "pr-skills.local.env"),
    ):
        path = checkout / ".aos-pr-skills/config" / filename
        if path.is_file():
            result.update(
                re.findall(r'^([A-Z_]+)="([^"]*)"$', path.read_text(), re.MULTILINE)
            )
    return result


def aos_dir(root, cfg):
    return common(root) / "aos-reports"
