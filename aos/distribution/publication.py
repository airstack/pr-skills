"""Select a prepared pair by publishing its pin last. No enrollment or fleet reads."""

import fcntl
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory

from aos.core.layout import directory
from aos.core.local_config import primary

from . import discovery
from .packaging import cache, check_routes, prepare, require
from .release import candidate_for, digest, file_at, read, release


def _sync(directory):
    fd = os.open(directory, os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(temp, target, file):
    """The temporary path is private, outside the worktree and on the same disk."""
    if file is None:
        target.unlink()
    else:
        body, executable = file
        target.parent.mkdir(parents=True, exist_ok=True)
        with temp.open("xb") as output:
            output.write(body)
            os.fchmod(output.fileno(), 0o755 if executable else 0o644)
            output.flush()
            os.fsync(output.fileno())
        temp.replace(target)
    _sync(target.parent)


def _snapshot(home, bundle, tmp, layout):
    if bundle is None:
        return
    path = home / bundle.id
    if path.exists():
        require(
            not path.is_symlink() and release(path, home=layout).id == bundle.id,
            "damaged rollback snapshot",
        )
        return
    staging = tmp / "release"
    for name, file in bundle.files.items():
        _write(tmp / "new", staging / name, file)
    require(release(staging, home=layout).id == bundle.id, "damaged staged release")
    staging.rename(path)
    _sync(home)


def _restore(home, key, layout):
    if key is None:
        return None
    require(
        isinstance(key, str) and re.fullmatch("[0-9a-f]{64}", key),
        "invalid rollback reference",
    )
    bundle = release(file_at(home, key), home=layout)
    require(bundle.id == key, "damaged rollback snapshot")
    return bundle


def _changes(root, before, after, *, interrupted=False):
    old = before.files if before else {}
    new = after.files if after else {}
    # Do not overwrite any user change, including one made after an interruption.
    layout = directory(root)
    pin = layout + "/runtime.sha256"
    lock = layout + "/config/pr-skills.lock"
    changes = []
    for name in sorted(
        old.keys() | new.keys(), key=lambda name: (name == pin, name == lock, name)
    ):
        current = read(root, name)
        require(
            current == old.get(name) or (interrupted and current == new.get(name)),
            f"unmanaged or changed file: {name}",
        )
        if current != new.get(name):
            changes.append((name, current, new.get(name)))
    return changes


def _publish(root, tmp, changes):
    for name, original, file in changes:
        require(read(root, name) == original, f"file changed during update: {name}")
        _write(tmp / "new", file_at(root, name), file)


def _plan(root, home, source, action):
    layout = directory(root)
    pending = read(home, "pending")
    if pending:
        journal = json.loads(pending[0])
        require(
            journal.get("action") not in {"transition", "undo-transition"},
            "finish the 0.8.5 transition with scripts/transition.py",
        )
        prior = _restore(home, journal["before"], layout)
        candidate = _restore(home, journal["after"], layout)
        if journal.get("action") == "rollback":
            require(
                action == "rollback",
                "repeat setup update --rollback to finish recovery",
            )
            before, after = prior, candidate
        elif action == "rollback":
            require(
                prior is not None,
                "interrupted init, repeat setup init with the original candidate",
            )
            before, after = candidate, prior
        else:
            require(
                (action == "init") == (prior is None)
                and candidate_for(source, root).id == candidate.id,
                "finish the interrupted install or run setup update --rollback",
            )
            before, after = prior, candidate
    else:
        if action == "init":
            dest = file_at(root, layout)
            require(
                not dest.exists() or (dest.is_dir() and not any(dest.iterdir())),
                "existing installation or unrelated files, use setup update or choose another AOS_DIR",
            )
            require(
                not (root / ".aos-pr-skills/config/pr-skills.lock").exists(),
                "migrate the existing installation first",
            )
            before = None
        else:
            before = release(root)
        if action == "rollback":
            saved = read(home, "previous")
            require(saved, "no previous release")
            journal = json.loads(saved[0])
            require(
                before.id == journal["after"] and journal["before"],
                "no matching previous release",
            )
            after = _restore(home, journal["before"], layout)
        else:
            after = candidate_for(source, root)
            require(
                not before or not before.skills or after.skills,
                "a paired installation requires its matching skills",
            )
    changes = _changes(root, before, after, interrupted=bool(pending))
    transition = {
        "action": action,
        "before": before.id if before else None,
        "after": after.id,
    }
    report = {
        "action": action,
        "applied": False,
        "digest": digest((action, transition, bool(pending))),
        "current": before.summary if before else None,
        "candidate": after.summary,
        "changed": len(changes),
        "interrupted": bool(pending),
        "guidance": "Review the release notes and migration guide. Pause the entire fleet before a hard cutover. End old sessions and start fresh ones with the installed skills. Scoped work needs no enrollment or binding.",
    }
    if action == "init" and after.skills:
        report["claude_skills"] = discovery.inspect(root, installing=True)
        report["digest"] = digest((report["digest"], report["claude_skills"]))
    return report, transition, before, after, changes


def install(root, common, source, action, apply=None):
    root = Path(root).resolve()
    require(root == primary(common), "use the primary checkout")
    require(
        action in {"init", "update", "rollback"}
        and (source is None) == (action == "rollback"),
        "select a local candidate or --rollback",
    )
    home = file_at(common, "aos-install")
    require(
        not home.exists()
        or (
            home.is_dir()
            and home.stat().st_uid == os.getuid()
            and not home.stat().st_mode & 0o077
        ),
        "install history must be private",
    )
    require(
        not cache().resolve().is_relative_to(root),
        "runtime cache must be outside the checkout",
    )
    if apply is None:
        return _plan(root, home, source, action)[0]
    home.mkdir(mode=0o700, exist_ok=True)
    with file_at(home, "lock").open("a") as lock, TemporaryDirectory(dir=home) as tmp:
        tmp = Path(tmp)
        fcntl.flock(lock, fcntl.LOCK_EX)
        report, transition, before, after, changes = _plan(root, home, source, action)
        require(apply == report["digest"], "stale installation plan, preview again")
        layout = directory(root)
        _snapshot(home, before, tmp, layout)
        _snapshot(home, after, tmp, layout)
        require(
            prepare(home / after.id, home=layout) == after.runtime,
            "prepared runtime mismatch",
        )
        check_routes(root, after.runtime)
        if changes or report["interrupted"]:
            # Persist a change of direction before undoing a partial update.
            _write(
                tmp / "journal",
                home / "pending",
                (json.dumps(transition).encode(), False),
            )
            _publish(root, tmp, changes)
            if action == "init":
                from .defaults import seed

                report["created"] = seed(root)
                if after.skills:
                    report["claude_skills"] = discovery.create(root)
            require(
                release(root).id == after.id,
                "installation changed, inspect and recover",
            )
            _write(
                tmp / "journal",
                home / "previous",
                (json.dumps(transition).encode(), False),
            )
            (home / "pending").unlink()
            _sync(home)
        return dict(report, applied=True)
