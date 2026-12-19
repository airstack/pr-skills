"""File-only enrollment settings shared by setup and the stdlib fleet adapter."""

import os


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


def read_config(root, *, local=False):
    from . import layout

    return read_file(
        os.path.join(
            layout.config(root), "config.local.jsonc" if local else "config.jsonc"
        )
    )


def read_file(path):
    from .layout import bounded

    raw = bounded(path, 65536)
    if raw is None:
        return {}
    from . import jsonc

    data = jsonc.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("invalid configuration")  # noqa: TRY004
    return data


def settings(home, checkout, *, public_tags=False, runtime=False):
    from . import catalog

    shared = read_config(home)
    local = read_config(home, local=True)
    return catalog.settings(catalog.effective(shared, local, None if runtime else {}))


def diagnostics(root):
    """Optional local recording must never prevent an operation."""
    try:
        home = primary(root.parent)
        return settings(home, home).get("AOS_HISTORY") == "yes"
    except (ValueError, OSError):
        return False
