"""Read private report settings without opening any fleet state."""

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
    from aos.core.local_config import primary, settings

    return settings(primary(base), root)


def aos_dir(root, cfg):
    return common(root) / "aos-reports"
