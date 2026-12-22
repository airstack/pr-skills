"""Disk preflight for benchmark entry points and individual trial homes."""

import shutil
from pathlib import Path


def check_space(directory=None):
    if shutil.disk_usage(directory or Path.home()).free < 5 << 30:
        raise SystemExit("Benchmark needs at least 5 GiB free")
