"""Local disk accounting and checkout plans. No hooks, links or removals."""

import fnmatch
import os
import stat
import time
from pathlib import Path

from aos.core.api import Refused

from .dependencies import DEPENDENCIES, linked_dependencies
from .local import Local, folder, git


def measure(path):
    """Count unique allocated blocks without traversing symlinks or other devices."""
    seen = set()
    count = size = skipped = newest = 0
    if path:
        device = path.lstat().st_dev
        pending = [path]
        while pending:
            item = pending.pop()
            info = item.lstat()
            if info.st_dev != device:
                skipped += 1
                continue
            if info.st_ino in seen:
                continue
            seen.add(info.st_ino)
            size += info.st_blocks * 512
            newest = max(info.st_mtime, newest)
            if stat.S_ISDIR(info.st_mode):
                pending.extend(item.iterdir())
            else:
                count += 1
    return {"bytes": size, "files": count, "other_devices": skipped}, newest


def display(path):
    return path.decode("utf8", "backslashreplace")


class Plans(Local):
    def existing(self, *parts):
        try:
            root = self.base(create=False)
            for part in parts:
                root = folder(root, part, False)
            return root
        except FileNotFoundError:
            return None

    def size(self, name, warn_gib):
        self.access("inspect")
        root = Path(self.inspect(name)["path"]) if name else self.existing("trees")
        stats, _ = measure(root)
        return {
            **stats,
            "tree": name,
            "warn_gib": warn_gib,
            "warning": bool(warn_gib and stats["bytes"] >= warn_gib * (1 << 30)),
        }

    def dirty(self, base_branch, limit):
        self.access("inspect")
        root = self.primary()
        branch = git(root, "branch", "--show-current").rstrip(b"\n")
        rows = git(
            root, "status", "--porcelain=v1", "-z", "--untracked-files=all"
        ).split(b"\0")
        count = 0
        files = []
        changes = iter(rows)
        for row in changes:
            if not row:
                break
            if b"R" in row[:2] or b"C" in row[:2]:
                next(changes)  # In -z format the destination comes first.
            count += 1
            if count <= limit:
                files.append({"path": display(row[3:]), "status": display(row[:2])})
        linked = sorted(linked_dependencies(root))
        return {
            "branch": display(branch) or None,
            "expected": base_branch,
            "dirty": bool(count or linked or branch != os.fsencode(base_branch)),
            "files": files,
            "count": count,
            "omitted": count - len(files),
            "linked_dependencies": linked[:limit],
            "linked_count": len(linked),
            "linked_omitted": max(0, len(linked) - limit),
            **(
                {
                    "next": "Inspect the links and reinstall dependencies separately in each affected checkout using the project lockfile."
                }
                if linked
                else {}
            ),
        }

    def prepare(self, name):
        info = self.inspect(name)
        reasons = [key for key in ("dirty", "branch") if info[key]]
        if info["original"] != info["head"]:
            reasons.append("head_changed")
        return {
            **info,
            "clean_start": not reasons,
            "reasons": reasons,
            "setup": "manual",
            "hooks_run": False,
        }

    def link(self, name, patterns):
        if any(not p or "/" in p or "\\" in p or p in (".", "..") for p in patterns):
            raise Refused("workspace.top_level_patterns_only")
        target = Path(self.inspect(name)["path"])
        root = self.primary()
        # Include ignored local files. A staged deletion remains in HEAD.
        tracked = set(git(root, "ls-files", "-z").split(b"\0"))
        tracked.update(git(root, "ls-tree", "--name-only", "-z", "HEAD").split(b"\0"))
        tracked.update(git(target, "ls-files", "-z").split(b"\0"))
        tracked.update(git(target, "ls-tree", "--name-only", "-z", "HEAD").split(b"\0"))
        candidates = []
        for source in sorted(root.iterdir()):
            key = source.name
            if (
                key in (*DEPENDENCIES, ".git", ".aos-work")
                or os.fsencode(key) in tracked
            ):
                continue
            if not any(fnmatch.fnmatchcase(key, p) for p in patterns):
                continue
            if stat.S_ISREG(source.lstat().st_mode) and not os.path.lexists(
                target / key
            ):
                candidates.append(display(os.fsencode(key)))
        return {"tree": name, "plan_only": True, "candidates": candidates}

    def prune(self, days):
        self.access("inspect")
        parent = self.existing("trees", self.seat)
        trees = []
        for path in sorted(parent.iterdir()) if parent else ():
            if path.name.startswith("."):
                continue
            try:
                self.cleanup(path.name)
                status = "eligible"
            except Refused as exc:
                status = str(exc)
            except OSError:
                status = "workspace.unverified"
            trees.append({"name": display(os.fsencode(path.name)), "status": status})
        scratch = self.existing("scratch", "seat", self.seat)
        stats, newest = measure(scratch)
        return {
            "plan_only": True,
            "trees": trees,
            "private_scratch": {
                **stats,
                "days": days,
                "review": bool(newest and newest <= time.time() - days * 86400),
            },
        }
