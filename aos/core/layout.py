"""Checkout bootstrap. No shell, dotenv or policy imports on this path."""

import os
import stat


def parse(text):
    value = None
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        key, sep, raw = line.partition("=")
        if value is not None or not sep or key.strip() != "AOS_DIR":
            raise ValueError("invalid .aos.env assignment")
        value = validate(raw.strip())
    return value


def validate(value):
    for part in value.split("/"):
        if (
            not part
            or part.casefold() in (".", "..", ".git", ".agents")
            or not part.isascii()
            or any(not (c.isalnum() or c in "._-") for c in part)
        ):
            raise ValueError("invalid checkout-relative AOS_DIR")
    return value


def bounded(path, limit):
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(mode):
        raise ValueError("expected regular configuration file")
    with open(path, "rb") as f:
        raw = f.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("configuration file too large")
    return raw.decode("utf8")


def directory(root):
    if "AOS_DIR" in os.environ:
        value = validate(os.environ["AOS_DIR"])
    else:
        value = parse(bounded(os.path.join(root, ".aos.env"), 4096) or "") or ".aos"
    path = root
    for part in value.split("/"):
        path = os.path.join(path, part)
        if os.path.islink(path):
            raise ValueError("symlink in AOS_DIR")
    return value


def config(root):
    path = os.path.join(root, directory(root), "config")
    if os.path.islink(path):
        raise ValueError("symlink in config path")
    return path
