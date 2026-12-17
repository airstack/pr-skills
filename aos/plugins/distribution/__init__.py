"""Delegate auxiliary tools to their installed, matched skill bundle."""

import subprocess
from hashlib import sha1
from pathlib import Path

from aos.core.api import Refused
from aos.distribution.release import valid_tag


def resolve(checkout: Path, skill: str, name: str):
    relative = f".agents/skills/{skill}/scripts/{name}"
    path = checkout / relative
    lock = checkout / ".aos-pr-skills/config/pr-skills.lock"
    if not lock.is_file() or lock.resolve() != lock or lock.stat().st_size > 4_194_304:
        raise Refused("distribution.lock_required")
    lines = lock.read_text().splitlines()
    tags = [s[4:] for s in lines if s.startswith("tag ")]
    if len(tags) != 1 or not valid_tag(tags[0]):
        raise Refused("distribution.matched_skills_required")
    if not path.is_file() or path.resolve() != path or path.stat().st_size > 4194304:
        raise Refused("distribution.tool_unavailable")
    body = path.read_bytes()
    # Git blob identifiers in the installed skills lock use SHA-1.
    blob = sha1(
        f"blob {len(body)}\0".encode() + body, usedforsecurity=False
    ).hexdigest()
    matches = [s for s in lines if s.startswith("file ") and s.endswith(" " + relative)]
    if matches != [f"file {blob} {relative}"]:
        raise Refused("distribution.tool_mismatch")
    return path


def run(checkout, skill, name, args):
    path = resolve(checkout.resolve(), skill, name)
    command = ["bash", path] if name.endswith(".sh") else [path]
    result = subprocess.run([*command, *args], check=False)
    return result.returncode if result.returncode >= 0 else 128 - result.returncode
