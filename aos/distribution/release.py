"""The updater owns only the runtime package and explicitly locked skill files."""

import hashlib
import json
import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

from aos.core.layout import directory

from .packaging import HOME, require, sha, verified_files

LOCK = f"{HOME}/config/pr-skills.lock"
PIN = f"{HOME}/runtime.sha256"


def valid_tag(tag):
    return bool(re.fullmatch(r"v0\.9\.\d+(?:-rc\.[1-9]\d*)?", tag))


def file_at(root, name):
    path = root / name
    require(
        path.resolve() == path and not path.is_symlink(), f"linked install path: {name}"
    )
    return path


def read(root, name):
    path = file_at(root, name)
    if not path.exists():
        return None
    require(path.is_file(), f"expected a regular file: {name}")
    return path.read_bytes(), bool(path.stat().st_mode & 0o100)


def skill_files(root, *, home=None):
    path = f"{home or directory(root)}/config/pr-skills.lock"
    lock = read(root, path)
    if lock is None:
        return None, {}
    files = {path: lock}
    lines = lock[0].decode().splitlines()
    tags = [s[4:] for s in lines if s.startswith("tag ")]
    require(
        len(tags) == 1 and valid_tag(tags[0]),
        "expected one v0.9.x skills tag",
    )
    for line in lines:
        if not line.startswith("file "):
            continue
        match = re.fullmatch(
            r"file ([a-f0-9]{40}) (\.agents/skills/pr-[a-z0-9-]+/.+)", line
        )
        require(match, "unsupported skill lock entry")
        blob, name = match.groups()
        require(
            name not in files
            and Path(name).as_posix() == name
            and ".." not in Path(name).parts,
            "invalid or repeated skill file",
        )
        file = read(root, name)
        require(file is not None, f"missing skill file: {name}")
        body = file[0]
        actual = hashlib.sha1(
            f"blob {len(body)}\0".encode() + body, usedforsecurity=False
        ).hexdigest()
        require(actual == blob, f"skill file mismatch: {name}")
        files[name] = file
    require(len(files) > 1, "empty skills lock")
    return tags[0], files


def digest(value):
    return sha(json.dumps(value, sort_keys=True).encode())


def fingerprint(files):
    return digest(
        {name: (sha(body), executable) for name, (body, executable) in files.items()}
    )


@dataclass(frozen=True)
class Release:
    runtime: str
    tag: str | None
    skills: str | None
    files: dict[str, tuple[bytes, bool]]

    @property
    def summary(self):
        return {"runtime": self.runtime, "tag": self.tag, "skills": self.skills}

    @cached_property
    def id(self):
        return fingerprint(self.files)


def release(root, *, home=None):
    """Only a complete, verified package may be proposed or backed up."""
    root = root.resolve()
    home = home or directory(root)
    pin, runtime = verified_files(root, home=home)
    files = {f"{home}/{name}": value for name, value in runtime.items()}
    tag, skills = skill_files(root, home=home)
    return Release(pin, tag, fingerprint(skills) if skills else None, files | skills)


def candidate_for(source, root):
    """Verify the canonical distribution before adapting its paths for this checkout."""
    return relocate(release(source, home=HOME), directory(root))


def relocate(bundle, home):
    if home == HOME:
        return bundle
    files = {}
    skills = {}
    hashes = {}
    for name, (body, mode) in bundle.files.items():
        if name == LOCK:
            continue
        if name.startswith(HOME + "/"):
            files[home + name[len(HOME) :]] = (body, mode)
            continue
        if name.endswith(".md"):
            body = body.replace(b".aos/", home.encode() + b"/")
        hashes[name] = hashlib.sha1(
            f"blob {len(body)}\0".encode() + body, usedforsecurity=False
        ).hexdigest()
        skills[name] = (body, mode)
    if skills:
        lock, mode = bundle.files[LOCK]
        lines = []
        for line in lock.decode().splitlines():
            if line.startswith("file "):
                name = line.split(" ", 2)[2]
                line = f"file {hashes[name]} {name}"
            lines.append(line)
        skills[f"{home}/config/pr-skills.lock"] = (
            ("\n".join(lines) + "\n").encode(),
            mode,
        )
    return Release(
        bundle.runtime,
        bundle.tag,
        fingerprint(skills) if skills else None,
        files | skills,
    )
