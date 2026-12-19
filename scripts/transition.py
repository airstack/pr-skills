"""Replace a verified v0.8.5 installation with a paired v0.9.0 release.

The old store stays fenced and unconverted. Rollback restores the old files only.
Neither direction starts a receiver or resumes the old fleet."""

import argparse
import fcntl
import hashlib
import json
import os
import re
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aos.core.api import Refused
from aos.core.layout import directory
from aos.core.local_config import primary
from aos.core.location import location
from aos.core.preflight import has_store, migration_source
from aos.distribution.packaging import (
    HOME,
    cache,
    check_routes,
    require,
    validate_cache,
)
from aos.distribution.publication import _changes, _publish, _sync, _write
from aos.distribution.release import Release, digest, file_at, read, release, relocate
from aos.plugins.migration.fence import Fence, locked

LEGACY_HOME = ".aos-pr-skills"
LOCK = LEGACY_HOME + "/config/pr-skills.lock"
TARGET = re.compile(r"v0\.9\.0(?:-rc\.[1-9]\d*)?")
BASELINE = "dabf6923795c87542c7b6ad9624e4952e808c987"
# digest({installed path: [upstream blob ID, executable]}) for the tagged
# skills tree plus its copy of pr-protocol/tools/aos.py at .aos-pr-skills/aos.
TREE = "9d2ed81e2425eab733f1d746525a74c8fa5246f190c7da0788061fe1335190dc"


def blob(body):
    return hashlib.sha1(
        f"blob {len(body)}\0".encode() + body, usedforsecurity=False
    ).hexdigest()


def legacy(root):
    lock = read(root, LOCK)
    require(lock, "missing v0.8.5 lock")
    records = {}
    rendered = {}
    metadata = {}
    for line in lock[0].decode().splitlines():
        field, _, value = line.strip().partition(" ")
        if not field or field.startswith("#") or field == "token":
            continue
        if field in ("upstream", "tag", "commit"):
            require(field not in metadata and value, "duplicate or empty metadata")
            metadata[field] = value
            continue
        require(
            field in ("file", "rendered"),
            "resolve legacy patches or unknown lock entries",
        )
        table = records if field == "file" else rendered
        oid, _, name = value.partition(" ")
        require(
            re.fullmatch("[0-9a-f]{40}", oid)
            and name not in table
            and (
                name == LEGACY_HOME + "/aos"
                or re.fullmatch(r"\.agents/skills/pr-[\w-]+/[\w./-]+", name)
            )
            and ".." not in name.split("/")
            and Path(name).as_posix() == name,
            "invalid legacy lock entry",
        )
        table[name] = oid
    require(
        not re.fullmatch(r"v0\.[0-8]\.\d+", metadata.get("tag", ""))
        or metadata["tag"] == "v0.8.5",
        "update to v0.8.5 first, then repeat this transition",
    )
    require(
        metadata.get("tag") == "v0.8.5"
        and metadata.get("commit") == BASELINE
        and metadata.get("upstream"),
        "expected the released v0.8.5 lock",
    )
    require(
        all(n in records and n.endswith(".md") for n in rendered),
        "invalid rendered entry",
    )
    files = {LOCK: lock}
    for name, oid in records.items():
        file = read(root, name)
        require(
            file and blob(file[0]) == rendered.get(name, oid),
            f"changed legacy file: {name}",
        )
        files[name] = file
    require(
        digest({n: [oid, files[n][1]] for n, oid in records.items()}) == TREE,
        "unexpected v0.8.5 file list or modes",
    )
    return Release("", "v0.8.5", None, files)


@contextmanager
def stopped(common, pin, backup, expect):
    authority = file_at(common, "aos")
    require(not authority.exists(), "new authority already exists")
    directory = migration_source(common)
    if not has_store(directory):
        require(not backup and not expect, "missing legacy store")
        yield
        return
    require(
        backup and expect,
        "stage the migration fence first and supply --backup and --expect",
    )
    fence = Fence(directory, backup.absolute(), authority, expect, pin, common=common)
    with locked(directory):
        fence.verify("staged")
        yield


def transition(root, source, *, backup=None, expect=None, rollback=False, apply=None):
    root, source = root.resolve(), source.resolve()
    require(
        not any(os.getenv(k) for k in ("AOS_AGENT", "AOS_SEAT", "AOS_EXECUTION")),
        "use an unbound operator shell",
    )
    common = location(root).parent
    require(root == primary(common), "use the primary checkout")
    require(
        not source.is_relative_to(root) and not cache().resolve().is_relative_to(root),
        "use a separate prepared package and cache",
    )
    after = release(source, home=HOME)
    require(
        TARGET.fullmatch(after.tag or ""),
        "expected a paired v0.9.0 release or candidate",
    )
    layout = directory(root)
    dest = file_at(root, layout)
    for state in (root / ".aos", root / LEGACY_HOME / "state"):
        if has_store(state):
            require(
                not (dest.is_relative_to(state) or state.is_relative_to(dest)),
                "legacy state overlaps installation, choose a separate AOS_DIR in .aos.env",
            )
    after = relocate(after, layout)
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
    if apply is None:
        with stopped(common, after.runtime, backup, expect):
            return plan(root, home, after, expect, rollback)[0]
    home.mkdir(mode=0o700, exist_ok=True)
    with file_at(home, "lock").open("a") as lock, TemporaryDirectory(dir=home) as tmp:
        tmp = Path(tmp)
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not rollback:
            validate_cache(
                cache() / after.runtime, source / HOME / "runtime", after.runtime
            )
            check_routes(root, after.runtime)
        with stopped(common, after.runtime, backup, expect):
            report, old, changes, record = plan(root, home, after, expect, rollback)
            require(apply == report["digest"], "stale transition plan, preview again")
            snapshot = file_at(home, "legacy-" + old.id)
            if not snapshot.exists():
                stage = tmp / "legacy"
                for name, file in old.files.items():
                    _write(tmp / "file", stage / name, file)
                require(legacy(stage).id == old.id, "damaged legacy snapshot")
                stage.rename(snapshot)
                _sync(home)
            require(legacy(snapshot).id == old.id, "damaged legacy snapshot")
            data = (json.dumps(record).encode(), False)
            _write(tmp / "journal", home / "pending", data)
            _publish(root, tmp, changes)
            require(
                (
                    legacy(root).id == old.id
                    if rollback
                    else release(root).id == after.id
                ),
                "transition verification failed",
            )
            _write(tmp / "journal", home / "legacy-transition", data)
            (home / "pending").unlink()
            _sync(home)
            return dict(report, applied=True)


def plan(root, home, after, expect, rollback):
    require(
        not rollback or not file_at(home, "config-transition").exists(),
        "restore configuration with scripts/migrate_config.py --rollback first",
    )
    journal = read(home, "pending")
    prior = journal or (read(home, "legacy-transition") if rollback else None)
    if prior:
        saved = json.loads(prior[0])
        require(
            saved.get("action") in ("transition", "undo-transition"),
            "finish the pending setup update first",
        )
        require(
            saved["candidate"] == after.id and saved["source"] == expect,
            "repeat with the original package and evidence",
        )
        require(
            rollback or saved["action"] == "transition",
            "finish the interrupted --rollback",
        )
        require(re.fullmatch("[0-9a-f]{64}", saved["legacy"]), "bad legacy reference")
        old = legacy(file_at(home, "legacy-" + saved["legacy"]))
        require(old.id == saved["legacy"], "damaged legacy snapshot")
    else:
        require(not rollback, "no saved v0.8.5 installation")
        old = legacy(root)
    if not rollback and not journal:
        dest = file_at(root, directory(root))
        # An interrupted rollback can leave empty directories behind.
        require(
            not dest.exists()
            or (
                dest.is_dir()
                and all(not p.is_symlink() and p.is_dir() for p in dest.rglob("*"))
            ),
            "unmanaged files in destination, choose another AOS_DIR",
        )
    before, target = (after, old) if rollback else (old, after)
    changes = _changes(root, before, target, interrupted=bool(journal))
    record = {
        "action": "undo-transition" if rollback else "transition",
        "source": expect,
        "candidate": after.id,
        "legacy": old.id,
    }
    report = {
        "action": record["action"],
        "applied": False,
        "changed": len(changes),
        "digest": digest([record, bool(journal)]),
        "interrupted": bool(journal),
    }
    return report, old, changes, record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--from", dest="source", type=Path, required=True)
    parser.add_argument("--backup", type=Path)
    parser.add_argument("--expect")
    parser.add_argument("--rollback", action="store_true")
    parser.add_argument("--apply", metavar="DIGEST")
    args = vars(parser.parse_args())
    try:
        print(json.dumps(transition(args.pop("repo_root"), **args)))
    except (ValueError, Refused, OSError, TypeError, KeyError) as exc:
        sys.exit(f"Transition stopped. {exc}")


if __name__ == "__main__":
    main()
