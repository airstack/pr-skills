"""File-only enrollment settings shared by setup and the stdlib fleet adapter."""

import os

# Native calls read these files on every run. They must not import re, so
# the pattern compiles on first access and the settings reader scans by hand.
_UPPER = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ_")


def __getattr__(name):
    if name == "FIELD":
        import re

        value = globals()["FIELD"] = re.compile(
            r'^(AOS_[A-Z_]+)="([^"\n]*)"$', re.MULTILINE
        )
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def fields(text):
    """Equivalent to FIELD.findall(text), without the regular-expression engine."""
    found = []
    for line in text.split("\n"):
        name, sep, rest = line.partition('="')
        if (
            sep
            and name.startswith("AOS_")
            and len(name) > 4
            and _UPPER.issuperset(name)
            and rest.endswith('"')
            and '"' not in rest[:-1]
        ):
            found.append((name, rest[:-1]))
    return found


def bare(common):
    """Bare repositories retain the shared-parent config convention."""
    import configparser

    cfg = configparser.ConfigParser(
        interpolation=None,
        strict=False,
        allow_no_value=True,
        inline_comment_prefixes=("#", ";"),
    )
    try:
        cfg.read(common / "config", encoding="utf-8")
        for section in cfg.sections():
            if section.lower() == "core" and cfg.has_option(section, "bare"):
                value = cfg.get(section, "bare")
                return value is None or value.strip('"').lower() in {
                    "1",
                    "true",
                    "yes",
                    "on",
                }
    except (configparser.Error, ValueError):
        return False
    return False


def primary(common):
    """A separate non-bare Git directory has no implicit primary checkout."""
    from pathlib import Path

    marker = common / "pr-skills-primary"
    if not marker.exists() and not marker.is_symlink():
        if common.name == ".git" or not (common / "HEAD").exists() or bare(common):
            return common.parent
        raise ValueError(
            "missing pr-skills-primary marker, record the primary checkout per docs/workspace.md"
        )
    try:
        if marker.is_symlink() or not marker.is_file():
            raise ValueError
        raw = marker.read_bytes().decode("utf-8").removesuffix("\n")
        if not Path(raw).is_absolute() or "\n" in raw or "\r" in raw:
            raise ValueError
        home = Path(raw).resolve(strict=True)
        dot = home / ".git"
        if dot.is_symlink() or not dot.is_file():
            raise ValueError
        import re

        match = re.fullmatch(
            r"gitdir: (.+)", dot.read_text(encoding="utf-8").rstrip("\r\n")
        )
        if not match or (home / match[1]).resolve(strict=True) != common:
            raise ValueError
        return home
    except (ValueError, OSError, RuntimeError) as exc:
        raise ValueError(
            "invalid pr-skills-primary marker, verify the primary checkout per docs/workspace.md"
        ) from exc


def settings(home, checkout, *, public_tags=False):
    rel = ".aos-pr-skills/config/pr-skills.env"
    shared = os.path.join(checkout, rel)
    if not os.path.isfile(shared):
        shared = os.path.join(home, rel)
    result = {}
    for path in (
        shared,
        os.path.join(home, ".aos-pr-skills/config/pr-skills.local.env"),
    ):
        if os.path.islink(path):
            raise ValueError("invalid config")
        if os.path.isfile(path):
            with open(path, encoding="utf8") as stream:
                text = stream.read()
            result.update(fields(text))
            if public_tags:
                # An ignored privacy setting could expose default attribution.
                import re
                import shlex

                for line in text.splitlines():
                    match = re.match(
                        r"^\s*(?:export\s+)?(AOS_SIGNATURE|AOS_TAG_MODEL_FIELDS|AOS_TAG_CONTRIBUTORS)\b(.*)",
                        line,
                    )
                    if match:
                        raw = match[2].strip()
                        if not raw.startswith("="):
                            raise ValueError("invalid public attribution setting")
                        parts = shlex.split(raw[1:], comments=True)
                        if len(parts) > 1:
                            raise ValueError("invalid public attribution setting")
                        result[match[1]] = parts[0] if parts else ""
    return result


def diagnostics(root):
    """Optional local recording must never prevent an operation."""
    try:
        home = primary(root.parent)
        return settings(home, home).get("AOS_HISTORY") == "yes"
    except (ValueError, OSError):
        return False
