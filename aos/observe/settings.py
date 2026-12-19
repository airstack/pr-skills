"""Invocation settings resolved once at snapshot time."""

import os

# Importing re costs more than the rest of the native settings path. The
# patterns stay out of the import and the common calls need no pattern.
_VALID_LEVELS = frozenset(("off", "error", "warn", "info", "debug", "trace"))
_VER_RE = None
_STAGE = {"a": 0, "alpha": 0, "b": 1, "beta": 1, "rc": 2}


def version_tuple(text):
    """Parse version text to (major, minor, patch, stage, revision) or None.

    stage: alpha=0, beta=1, rc=2, stable=3. Normalizes v prefix and
    equivalent rc spellings (0.9.0rc20 == v0.9.0-rc.20). Build suffixes
    after + are stripped for comparison. Dev and post versions return None.
    """
    if not isinstance(text, str):
        return None
    global _VER_RE
    if _VER_RE is None:
        import re

        _VER_RE = re.compile(
            r"^v?(\d+)\.(\d+)\.(\d+)"
            r"(?:[-.]?(a(?:lpha)?|b(?:eta)?|rc)\.?(\d+))?"
            r"(?:\+[^\s]*)?$",
            re.IGNORECASE,
        )
    m = _VER_RE.match(text.strip())
    if not m:
        return None
    major, minor, patch = int(m[1]), int(m[2]), int(m[3])
    pre = (m[4] or "").lower()
    rev = int(m[5] or 0)
    if not pre:
        return (major, minor, patch, 3, 0)
    stage = _STAGE.get(pre)
    if stage is None:
        return None
    return (major, minor, patch, stage, rev)


_LOWER = "abcdefghijklmnopqrstuvwxyz"
_NAME = frozenset(_LOWER + "0123456789_")
_TAG = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZ" + _LOWER + "0123456789._-")


def _tag(value):
    """Match [A-Za-z0-9._-]{1,64} in full."""
    return 0 < len(value) <= 64 and _TAG.issuperset(value)


def _component(value):
    """Match [a-z][a-z0-9_]* in full."""
    return bool(value) and value[0] in _LOWER and _NAME.issuperset(value)


def _hint(name):
    value = os.getenv(name, "")
    if (
        0 < len(value) <= 64
        and value.isascii()
        and all(c.isalnum() or c in "._+-" for c in value)
    ):
        return value
    return None


def _skills_tag(home):
    try:
        from aos.core import layout

        lock = os.path.join(layout.config(home), "pr-skills.lock")
        if not os.path.isfile(lock) or os.path.islink(lock):
            return None
        with open(lock, encoding="utf-8", errors="replace") as stream:
            lines = stream.read().splitlines()
        for line in lines:
            if line.startswith("tag "):
                tag = line[4:].strip()
                return tag if tag else None
    except (OSError, ValueError):
        pass
    return None


def snapshot(root):
    """Resolve invocation settings once; never raises.

    Returns (directory, resource, context, levels):
      directory  Path  common/aos via native.accounts.directories
      resource   dict  aos_version, skills_version, event_tag, machine, repository
                       and optional warning key when event_tag is unknown
      context    dict  contexts schema minus _id, all values strings or None
      levels     dict  'default' + component names mapped to level strings
    """
    from pathlib import Path

    directory, resource, context, levels = resolve(root)
    return Path(directory), resource, context, levels


def resolve(root):
    """Use filesystem strings on the native launcher path."""

    # Resolve the git common directory and derive the store path.
    common_path = None
    try:
        from aos.native.accounts import directories

        _, common_str = directories(str(root))
        common_path = os.fspath(common_str)
    except (OSError, ValueError, RuntimeError):
        pass
    if common_path is None:
        common_path = os.path.join(root, ".git")
    directory = os.path.join(common_path, "aos")

    # Read config settings from the primary checkout.
    cfg = {}
    warning = None
    home = None
    try:
        from aos.core.local_config import primary
        from aos.core.local_config import settings as read_settings

        if os.path.basename(common_path) == ".git" and not os.path.lexists(
            os.path.join(common_path, "pr-skills-primary")
        ):
            home = os.path.dirname(common_path)
        else:
            from pathlib import Path

            home = primary(Path(common_path))
        cfg = read_settings(home, root, runtime=True)
    except (OSError, ValueError) as exc:
        warning = (
            "config.invalid_event_tag"
            if "eventTag" in str(exc)
            else "config.unreadable"
        )

    # AOS and skills currently ship together.
    # Skills tag from the installed lock file.
    skills_version = _skills_tag(home) if home is not None else None

    # Event tag: validate the AOS_EVENT_TAG config setting.
    raw_tag = cfg.get("AOS_EVENT_TAG", "")
    if warning:
        event_tag = "unknown"
    elif not raw_tag:
        event_tag = "default"
    elif _tag(raw_tag):
        event_tag = raw_tag
    else:
        event_tag = "unknown"
        warning = "config.invalid_event_tag"

    resource = {
        "aos_version": skills_version or "dev",
        "skills_version": skills_version,
        "event_tag": event_tag,
        "machine": cfg.get("AOS_MACHINE_ALIAS") or None,
        "repository": cfg.get("AOS_REPOSITORY") or None,
    }
    if warning:
        resource["warning"] = warning

    # A T3 thread can host several agents. Only a harness session identifies
    # the local transcript. Never use these values in public signatures.
    session = _hint("AOS_SESSION_ID")
    harness = _hint("AOS_PUBLIC_HARNESS")
    if not session:
        claude = _hint("CLAUDE_CODE_SESSION_ID")
        codex = _hint("CODEX_SESSION_ID") or _hint("CODEX_THREAD_ID")
        if bool(claude) != bool(codex):
            native = "claude" if claude else "codex"
            if not harness or harness == native:
                harness, session = native, claude or codex

    # Context fields correspond to the contexts table schema minus _id.
    context = {
        "participant": _hint("AOS_PUBLIC_AGENT"),
        "role": _hint("AOS_SKILL"),
        "skill": _hint("AOS_SKILL"),
        "lane": _hint("AOS_LANE"),
        "harness": harness,
        "session": session,
        "worktree": str(root),
    }

    # Validated telemetry levels from the configuration catalog.
    levels = {}
    for key, value in cfg.items():
        level = value.lower()
        if level not in _VALID_LEVELS:
            continue
        if key == "AOS_LOG_LEVEL":
            levels["default"] = level
        elif key.startswith("AOS_LOG_") and key != "AOS_LOG_LEVEL":
            component = key[8:].lower()
            if _component(component):
                levels[component] = level

    return directory, resource, context, levels
