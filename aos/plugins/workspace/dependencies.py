"""Inspect package links without walking the contents of dependency stores."""

import os
from pathlib import Path

from aos.core.api import Refused

DEPENDENCIES = ("node_modules", ".venv", "vendor", "venv")


def foreign(root, link):
    """An internal workspace package is valid. A missing or cyclic link is suspect."""
    try:
        target = link.resolve(strict=True)
    except (OSError, RuntimeError):
        return True
    if not target.is_relative_to(root) or target.is_relative_to(root / ".aos-work"):
        return True
    # A checkout created by another tool can be inside the repository too.
    while target != root:
        if (target / ".git").is_file():
            return True
        target = target.parent
    return False


def package_links(directory):
    for path in directory.iterdir():
        if path.is_symlink():
            yield path
        elif (path.name == ".bin" or path.name.startswith("@")) and path.is_dir():
            yield from (child for child in path.iterdir() if child.is_symlink())


def unreadable(error):
    raise Refused("workspace.dependency_check_failed") from error


def linked_dependencies(repo):
    """Find root and nested dependency aliases, including ignored and dangling ones."""
    for directory, folders, files in os.walk(repo, onerror=unreadable):
        root = Path(directory)
        if root != repo and (".git" in files or ".git" in folders):
            folders.clear()
            continue
        names = set(DEPENDENCIES).intersection(folders + files)
        folders[:] = [
            d for d in folders if d not in (*DEPENDENCIES, ".git", ".aos-work")
        ]
        for name in names:
            path = root / name
            if path.is_symlink():
                yield path.relative_to(repo).as_posix()
            elif name == "node_modules" and path.is_dir():
                for link in package_links(path):
                    if foreign(repo, link):
                        yield link.relative_to(repo).as_posix()


def dependencies(repo):
    if next(linked_dependencies(repo), None) is not None:
        raise Refused("workspace.linked_dependency")
