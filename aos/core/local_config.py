"""File-only enrollment settings shared by setup and the stdlib fleet adapter."""

import re
from pathlib import Path

FIELD = re.compile(r'^(AOS_[A-Z_]+)="([^"\n]*)"$', re.MULTILINE)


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
    shared = checkout / rel
    if not shared.is_file():
        shared = home / rel
    result = {}
    for path in (shared, home / ".aos-pr-skills/config/pr-skills.local.env"):
        if path.is_symlink():
            raise ValueError("invalid config")
        if path.is_file():
            text = path.read_text(encoding="utf8")
            result.update(FIELD.findall(text))
            if public_tags:
                # An ignored privacy setting could expose default attribution.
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
