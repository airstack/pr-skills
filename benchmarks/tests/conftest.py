"""Shared fixtures for the benchmark tests."""

import os
import stat
from pathlib import Path

import pytest


@pytest.fixture(scope="session", autouse=True)
def writable_scratch(tmp_path_factory):
    """The seat worker makes its installed skills read-only, as in the container (#199).

    Only thaw this worker's synthetic installations. Other workers and earlier pytest runs
    may still be using their scratch directories.
    """
    yield
    restore_installs(tmp_path_factory.getbasetemp())


def restore_installs(root):
    for top, dirs, _ in os.walk(root):
        if Path(top).parts[-2:] == ("consumer", ".agents") and "skills" in dirs:
            dirs.remove("skills")
            skills = Path(top) / "skills"
            if skills.is_symlink():
                continue
            for folder, _, _ in os.walk(skills):
                info = os.lstat(folder)
                if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & stat.S_IWUSR:
                    os.chmod(folder, info.st_mode | stat.S_IWUSR)
