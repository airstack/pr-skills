"""Resolve required pages in the primary checkout before opening a read snapshot."""

import re
from hashlib import blake2b
from pathlib import Path

from aos.core import jsonc, layout
from aos.core.api import Refused, Wire, encode
from aos.core.local_config import primary
from aos.core.types import Head
from aos.distribution.release import file_at, skill_files


class Page(Wire):
    path: str
    digest: Head
    text: str


def fingerprint(value):
    return blake2b(encode(value), digest_size=20).hexdigest()


def section(body, heading):
    """Select one unambiguous ATX section, ignoring headings inside code fences."""
    lines = body.splitlines(keepends=True)
    start = end = level = fence = None
    for index, line in enumerate(lines):
        if fence:
            if re.fullmatch(r" {0,3}" + fence[0] + f"{{{len(fence)},}}" + r"\s*", line):
                fence = None
            continue
        if mark := re.match(r" {0,3}(```+|~~~+)", line):
            fence = mark[1]
            continue
        if title := re.match(r" {0,3}(#{1,6})\s+(.+)", line):
            if level and len(title[1]) <= level and end is None:
                end = index
            if re.sub(r"\s+#+\s*$", "", title[2]).strip() == heading:
                if start is not None:
                    raise Refused("protocol.ambiguous_heading")
                start, level = index, len(title[1])
    if start is None:
        raise Refused("protocol.missing_page")
    return "".join(lines[start:end])


def required(home, role):
    shared = configured(home, role, "config.jsonc") or []
    local = configured(home, role, "config.local.jsonc") or []
    return list(dict.fromkeys(shared + local))


def configured(home, role, filename):
    config = file_at(home, layout.directory(home) + "/config/" + filename)
    if not config.exists():
        return None
    policy = jsonc.loads(config.read_bytes())
    if not isinstance(policy, dict):
        raise Refused("protocol.invalid_policy")
    roles = policy.get("roles", {})
    if not isinstance(roles, dict):
        raise Refused("protocol.invalid_policy")
    keys = {
        "security-reviewer": (
            "security-reader",
            "security-reviewer",
            "review-reader",
            "reviewer",
        ),
        "reviewer": ("review-reader", "reviewer"),
    }.get(role, (role,))
    for key in (*keys, "*"):
        entry = roles.get(key, {})
        if not isinstance(entry, dict):
            raise Refused("protocol.invalid_policy")
        if "requiredReads" in entry:
            names = entry["requiredReads"]
            if not isinstance(names, list) or not all(
                isinstance(x, str) for x in names
            ):
                raise Refused("protocol.invalid_policy")
            return names
    return None


def resolve(root, role):
    """An unpaired development runtime has no installed reading policy."""
    try:
        common = root.parent
        home = primary(common)
        if (common / "aos-install/pending").exists():
            raise Refused("protocol.install_pending")
        tag, locked = skill_files(home)
        skill = f".agents/skills/pr-{role}/SKILL.md"
        if not tag and not file_at(home, skill).exists():
            return None, ()
        # Queue is a coordination identity without a distributed role skill.
        names = []
        if tag and role != "queue" and skill not in locked:
            raise Refused("protocol.missing_page")
        shared = ".agents/skills/pr-protocol/"
        if tag:
            names.extend([shared + "protocol.md", shared + "runtime/t3.md"])
            if role in {"director", "work-on-issue", "queue"}:
                names.append(shared + "landing.md")
            if role in {"reviewer", "security-reviewer"}:
                names.append(shared + "review/reviewer.md")
            if role == "security-reviewer":
                names.append(shared + "review/security.md")
        names.extend(required(home, role))
        pages = []
        for name in dict.fromkeys(names):
            if name == "@builtin":
                continue  # Built-in supplements are already included.
            if name == "@runbook":
                name = f"{layout.directory(home)}/policy/{role}.md"
            path, sep, heading = name.partition("#")
            if role in {"reviewer", "security-reviewer"} and path in {
                ".agents/skills/pr-reviewer/SKILL.md",
                ".agents/skills/pr-security-reviewer/SKILL.md",
            }:
                continue
            if path == skill or (
                role == "queue" and path == ".agents/skills/pr-coordinator/SKILL.md"
            ):
                continue
            rel = Path(path)
            if (
                rel.is_absolute()
                or ".." in rel.parts
                or path != rel.as_posix()
                or rel.suffix.lower() != ".md"
                or (sep and not heading)
            ):
                raise Refused("protocol.invalid_page")
            if tag and path.startswith(".agents/skills/"):
                if path not in locked:
                    raise Refused("protocol.missing_page")
                text = locked[path][0].decode()
            else:
                text = file_at(home, path).read_text(encoding="utf-8")
            if heading:
                text = section(text, heading)
            if not text.strip():
                raise Refused("protocol.missing_page")
            pages.append(Page(name, fingerprint([name, text]), text))
        return tag.removeprefix("v") if tag else None, tuple(pages)
    except FileNotFoundError as error:
        raise Refused("protocol.missing_page") from error
    except (ValueError, OSError) as error:
        raise Refused("protocol.invalid_install") from error


def load(root, role):
    """Inspect the default (T3) reading list without an execution."""
    return resolve(root, role)[1]
