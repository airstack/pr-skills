"""Claude discovers the installed skills relative to each Git checkout."""

import os

TARGET = "../.agents/skills"
LINK = ".claude/skills"


def inspect(root, *, installing=False):
    parent = root / ".claude"
    link = parent / "skills"
    target = root / ".agents/skills"
    result = {"path": LINK, "target": TARGET}
    try:
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            state = "conflict"
        elif (root / ".agents").is_symlink() or target.is_symlink():
            state = "unsafe_target"
        elif link.is_symlink():
            if os.readlink(link) != TARGET:
                state = "conflict" if link.exists() else "broken"
            else:
                state = "ok" if installing or target.is_dir() else "broken"
        elif link.exists():
            state = "conflict"
        elif installing or target.is_dir():
            state = "missing"
        else:
            state = "missing_target"
    except (OSError, RuntimeError):
        state = "unreadable"
    result["state"] = state
    if state == "missing":
        result["next"] = (
            "Create .claude/skills -> ../.agents/skills on apply."
            if installing
            else "Preview aos --operator setup repair-skills, then repeat with --apply."
        )
    elif state != "ok":
        result["next"] = (
            "Inspect .claude/skills and .agents/skills manually. Preserve custom files and links. Recheck with aos --operator setup check."
        )
    return result


def create(root):
    """Pin the actual directory and use exclusive creation even after a race."""
    report = inspect(root)
    if report["state"] != "missing":
        return report
    parent = root / ".claude"
    parent.mkdir(exist_ok=True)
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        try:
            os.symlink(TARGET, "skills", dir_fd=fd)
        except FileExistsError:
            pass
    finally:
        os.close(fd)
    return inspect(root)
