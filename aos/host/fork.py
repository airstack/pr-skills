"""Edit a release in a clone. Only a committed snapshot runs in the project."""

import json
import re
import subprocess
from pathlib import Path

from aos import VERSION
from aos.core.store import SCHEMA

from . import config, installation, pin, projects


def git(directory, *args):
    result = subprocess.run(["git", "-C", directory, *args], capture_output=True, text=True)
    if result.returncode:
        raise ValueError(f"{result.stderr.strip()} Check the clone and release tag, then run aos setup fork.")
    return result.stdout.rstrip()


def clone(root, record, data, directory, base, dry_run):
    lines = []
    if directory.exists():
        if not (directory / ".git").exists():
            raise ValueError(f"{directory} already exists. Run aos setup fork DIR with a new path.")
        lines.append(git(directory, "status", "--short", "--branch"))
        lines.append(git(directory, "log", "-1", "--oneline"))
    else:
        version = pin.version(base.removeprefix("v"))
        lines.append(f"{'Would clone' if dry_run else 'Cloned'} AOS v{version} in {directory}")
        if not dry_run:
            git(root, "clone", "--quiet", "--no-checkout", "--branch", f"v{version}",
                f"https://github.com/{installation.REPO}.git", str(directory))
            git(directory, "switch", "-c", "aos-fix", f"refs/tags/v{version}")
            if directory.is_relative_to(root):
                exclude = record.parent / "info/exclude"
                exclude.parent.mkdir(exist_ok=True)
                pattern = re.sub(r"([\\*?\[ ])", r"\\\1", str(directory.relative_to(root)))
                with exclude.open("a") as out:
                    print(f"\n/{pattern}/", file=out)
            data.update(directory=str(directory), base=version)
            installation.write(record, json.dumps(data))
    lines.extend([f"Read {directory / 'AGENTS.md'} and {directory / 'guides/fork.md'}.",
                  "Edit, test and commit in the clone. In the project run aos setup fork apply."])
    return dict(directory=str(directory), preview=dry_run), lines, []


def manage_fork(args, dry_run):
    path = installation.project_file(Path.cwd())
    root = path.parents[2]
    common = config.git_layout(root)[0]
    record = common / "aos-fork.json"
    current = pin.project_pin(config.load(path).get("aos"))
    if args.operation == "drop":
        if not dry_run:
            installation.write(root / ".aos/aos", installation.shim(current, root), 0o755)
        return dict(pin=current, preview=dry_run), [
            f"{'Would restore' if dry_run else 'Restored'} pin {current}. Kept the clone and its commits."
        ], []

    data = config.load(record) if record.exists() else {}
    directory = Path(data.get("directory", root / ".aos/cli"))
    if args.operation != "apply":
        if args.operation:
            directory = (root / args.operation).resolve()
        base = args.base or (VERSION or current).split("-fork.")[0]
        return clone(root, record, data, directory, base, dry_run)

    if not (directory / ".git").exists():
        raise ValueError(f"No clone at {directory}. Run aos setup fork.")
    commit = git(directory, "rev-parse", "HEAD")
    dirty = git(directory, "status", "--porcelain", "--untracked-files=all")
    if dirty:
        raise ValueError(f"Commit or stash these changes in {directory}, then run aos setup fork apply:\n{dirty}")
    store = git(directory, "show", f"{commit}:aos/core/store.py")
    schema = re.search(r"^SCHEMA\s*=\s*(\d+)\s*$", store, re.M)
    if not schema or int(schema[1]) != SCHEMA:
        raise ValueError(f"Restore state schema {SCHEMA} in aos/core/store.py, commit and run aos setup fork apply.")
    tag = git(directory, "describe", "--tags", "--abbrev=0", "--match", "v[0-9]*", commit)
    # Multiple tags can name the same release commit.
    if data.get("base") and git(directory, "rev-parse", f"v{data['base']}^{{commit}}") == git(
            directory, "rev-parse", f"{tag}^{{commit}}"):
        tag = "v" + data["base"]
    version = f"{pin.version(tag[1:])}-fork.{commit[:12]}"
    count = int(git(directory, "rev-list", "--count", f"{tag}..{commit}"))
    with installation.runtime(version, dry_run, source=directory, commit=commit):
        if not dry_run:
            projects.pin_roots(root)
            data.update(applied=str(directory), commits=count)
            installation.write(record, json.dumps(data))
            installation.write(root / ".aos/aos", installation.shim(version, root), 0o755)
    return dict(version=version, commit=commit, preview=dry_run), [
        f"{'Would apply' if dry_run else 'Applied'} AOS {version} to {root}."
    ], []
