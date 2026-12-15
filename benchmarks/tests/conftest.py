"""Shared fixtures for the benchmark tests."""

import os
import stat

import pytest


@pytest.fixture(scope="session", autouse=True)
def writable_scratch(tmp_path_factory):
    """The seat worker makes its installed skills read-only, as in the container (#199).

    Local runs keep that consumer under pytest's scratch. Restore owner write access at the end so pytest
    and the test broker can remove it. This also repairs read-only folders an earlier run left behind.
    """
    yield
    root = tmp_path_factory.getbasetemp()
    while root.parent != root and not root.name.startswith("pytest-of-"):
        root = root.parent
    if not root.name.startswith("pytest-of-"):
        root = tmp_path_factory.getbasetemp()
    for top, dirs, _ in os.walk(root, topdown=True, onerror=lambda e: None):
        for name in dirs:
            path = os.path.join(top, name)
            try:
                info = os.lstat(path)
                if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & stat.S_IWUSR:
                    os.chmod(path, info.st_mode | stat.S_IWUSR | stat.S_IXUSR)
            except OSError:
                pass
