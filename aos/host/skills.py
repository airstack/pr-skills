"""Manage only the files owned by the consumer's committed skills manifest."""

import hashlib
import json
import os
import re
from pathlib import Path

from . import config, pin
lazy from . import installation


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def manifest(root):
    path = root / ".agents/skills/.aos-skills"
    if path.resolve() != path or path.is_symlink():
        raise ValueError("Linked skills manifest")
    if not path.exists():
        return None, {}, None
    data = pin.load(path)
    files = data.get("files")
    if not isinstance(files, dict) or any(
        not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value)
        for value in files.values()
    ):
        raise ValueError("Invalid skills manifest")
    pr = data.get("pr", config.DOCS["pr"])
    config.validate_docs({"docs": {"pr": pr}})
    return pin.version(data.get("version")), files, pr


def check_name(name):
    relative = Path(name)
    if (
        len(relative.parts) < 2
        or not relative.parts[0].startswith("pr-")
        or ".." in relative.parts
        or str(relative) != name
        or not name.isprintable()
    ):
        raise ValueError("Invalid skill path")


def fingerprints(source):
    return {
        str(path.relative_to(source)): digest(path)
        for path in source.glob("pr-?*/**/*")
        if path.is_file()
    }


def note(root, version, release=None):
    try:
        previous, files, _ = manifest(root)
    except OSError, ValueError:
        return "Cannot read skills manifest"
    release = release or config.home() / "cli" / version
    if previous and previous != version and files != fingerprints(release / "skills"):
        return f"skills {previous} · runtime {version} · aos setup skills update"


def destination(root):
    project = root / ".aos/config/project.jsonc"
    data = config.load(project) if project.exists() else {}
    config.validate_docs(data)
    if "pr" not in data.get("docs", {}):
        raise ValueError(config.docs_fix("pr", project))
    return data["docs"]["pr"]


def install(root, release, version, dry_run):
    source = release / "skills"
    dest = root / ".agents/skills"
    link = root / ".claude/skills"
    pr = destination(root)
    _, old, previous = manifest(root)
    protocol = "pr-protocol/protocol.md"
    kept = []
    customized = False

    def target(name):
        if name.startswith("pr-protocol/"):
            return root / pr / name.removeprefix("pr-protocol/")
        return dest / name

    for folder in (root / ".agents", dest, link.parent):
        if folder.is_symlink() or (folder.exists() and not folder.is_dir()):
            raise ValueError(f"Invalid skill directory: {folder}")
    if link.is_symlink():
        if os.readlink(link) != "../.agents/skills":
            raise ValueError(f"Unexpected Claude skill link: {link}")
    elif link.exists():
        raise ValueError(f"Local skill conflict: {link}")

    files = fingerprints(source)
    conflicts = []
    for name in sorted(old.keys() | files.keys()):
        check_name(name)
        if previous and previous != pr and name in old and name.startswith("pr-protocol/"):
            if os.path.lexists(root / previous / name.removeprefix("pr-protocol/")):
                raise ValueError(f"docs.pr changed from {previous} to {pr}. Run git mv "
                                 f"{previous} {pr}, then rerun aos setup skills update.")
        path = target(name)
        if (path.is_symlink() or any(
                folder.is_symlink() or (folder.exists() and not folder.is_dir())
                for folder in path.parents if folder.is_relative_to(root))
                or (path.exists() and not path.is_file())):
            conflicts.append(name)
        elif path.exists() and digest(path) not in {old.get(name), files.get(name)}:
            if name != protocol:
                conflicts.append(name)
            else:
                customized = True
                if name in files and old.get(name) != files.get(name):
                    kept.append(f"Kept customized {path}. Protocol {version} changed. "
                                f"Read {source / name}, compare it with aos read pr:protocol.md "
                                "and move the changes by hand.")
    if conflicts:
        raise ValueError("Local skill conflicts: " + ", ".join(conflicts))
    if dry_run:
        return kept
    for name in old.keys() - files.keys():
        if customized and name == protocol:
            continue
        path = target(name)
        path.unlink(missing_ok=True)
        for folder in path.parents:
            if folder in (dest, root / pr, root) or not folder.is_dir() or any(folder.iterdir()):
                break
            folder.rmdir()
    dest.mkdir(parents=True, exist_ok=True)
    for name, fingerprint in files.items():
        path = target(name)
        if customized and name == protocol:
            continue
        if not path.exists() or old.get(name) != fingerprint:
            path.parent.mkdir(parents=True, exist_ok=True)
            installation.write(
                path,
                (source / name).read_bytes(),
                (source / name).stat().st_mode & 0o777,
            )
    link.parent.mkdir(exist_ok=True)
    if not link.is_symlink():
        link.symlink_to("../.agents/skills")
    installation.write(
        dest / ".aos-skills",
        json.dumps(dict(version=version, files=files, pr=pr), sort_keys=True) + "\n",
    )
    return kept
