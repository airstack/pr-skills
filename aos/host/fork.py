"""Edit a release in a clone. Only a committed snapshot runs in the project."""

import json
import os
import re
import shlex
import subprocess
import tempfile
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
    existing = directory.exists()
    if existing:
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
            data["base"] = version
    if not dry_run and (not existing or data.get("directory") != str(directory)):
        if directory.is_relative_to(root):
            exclude = record.parent / "info/exclude"
            exclude.parent.mkdir(exist_ok=True)
            pattern = re.sub(r"([\\*?\[ ])", r"\\\1", str(directory.relative_to(root)))
            if not exclude.exists() or f"/{pattern}/" not in exclude.read_text().splitlines():
                with exclude.open("a") as out:
                    print(f"\n/{pattern}/", file=out)
        if existing:
            data.pop("base", None)
        data["directory"] = str(directory)
        installation.write(record, json.dumps(data))
    lines.extend([f"Read {directory / 'AGENTS.md'} and run aos read aos:fork.md.",
                  "Edit, test and commit in the clone. In the project run aos setup fork apply."])
    return dict(directory=str(directory), preview=dry_run), lines, []


def check_start(release, version, root):
    # Dry run opens project state without starting sync. Skip the log writer too.
    for args in (["--version"], ["seat", "list", "--dry-run"]):
        command = "aos " + " ".join(args[:2])
        try:
            result = subprocess.run([release / "aos", *args], cwd=root, capture_output=True,
                                    text=True, timeout=15, env=dict(os.environ, _AOS_FORK_CHECK="1"))
        except subprocess.TimeoutExpired:
            error = f"{command} did not finish in 15 seconds."
        else:
            if not result.returncode and (args[0] != "--version" or result.stdout.strip() == f"aos v{version}"):
                continue
            detail = result.stderr.strip() or result.stdout.strip() or f"exit {result.returncode}"
            # AOS prints its message first and JSON last. A traceback ends with its message.
            lines = detail.splitlines()
            error = f"{command} failed. {next((x for x in lines if x.startswith('error: ')), lines[-1])}"
        if not error.endswith((".", "!", "?")):
            error += "."
        raise ValueError(f"{error} Fix the clone, commit and run aos setup fork apply.")


def manage_fork(args, dry_run):
    path = installation.project_file(Path.cwd())
    root = path.parents[2]
    common = config.git_layout(root)[0]
    record = common / "aos-fork.json"
    if not path.exists():
        raise ValueError("Return to the project and run aos setup fork there.")
    current = pin.project_pin(config.load(path).get("aos"))
    if args.operation == "drop":
        lines = [f"{'Would restore' if dry_run else 'Restored'} pin {current}. Kept the clone and its commits."]
        fallback = pin.release(VERSION or current)
        if pin.SERIES.fullmatch(current):
            selected = installation.previous(current)
            fallback = selected or fallback
            if not selected:
                tag = fallback if pin.series(fallback) == current else current + ".PATCH"
                lines.append(f"No release selected for {current}. From a release checkout run "
                             f"scripts/install.sh {shlex.quote(str(root))} v{tag}.")
        elif not installation.installed_commit(config.home() / "cli" / current):
            lines.append(f"AOS {current} is missing. Run scripts/install.sh {shlex.quote(str(root))} v{current}.")
        if not dry_run:
            installation.write(root / ".aos/aos", installation.shim(current, root, fallback), 0o755)
        return dict(pin=current, preview=dry_run), lines, []

    data = config.load(record) if record.exists() else {}
    directory = Path(data.get("directory", root / ".aos/cli"))
    if args.operation != "apply":
        if args.operation:
            directory = (root / args.operation).resolve()
        base = args.base or pin.release(VERSION or current)
        return clone(root, record, data, directory, base, dry_run)

    cli = config.home() / "cli"
    recovery = VERSION
    if not recovery or "-fork." in recovery:
        pinned = installation.previous(current) if pin.SERIES.fullmatch(current) else current
        candidates = (installation.shim_recovery(root), data.get("recovery"), pinned, VERSION and pin.release(VERSION))
        recovery = next((v for v in candidates if v and pin.VERSION.fullmatch(v)
                         and "-fork." not in v and installation.installed_commit(cli / v)), None)
        if not recovery:
            raise ValueError("Run setup fork apply from an installed release launcher.")
    launcher = cli / recovery / "aos"
    drop = f"{shlex.quote(str(launcher))} setup fork drop"
    try:
        version, commit, count = apply(root, directory, record, data, current, recovery, dry_run)
    except (OSError, ValueError) as error:
        raise ValueError(f"{error} The project launcher did not change. To restore the pin, run {drop}") from None
    return dict(version=version, commit=commit, preview=dry_run, drop=drop, commits=count), [
        f"{'Would apply' if dry_run else 'Applied'} AOS {version} from {directory} · {count} local commit{'' if count == 1 else 's'}",
        f"To restore the pin, run {drop}"
    ], []


def apply(root, directory, record, data, current, recovery, dry_run):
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
    tags = git(directory, "tag", "--merged", commit).splitlines()
    base = "v" + data.get("base", "")
    releases = [t for t in tags if re.fullmatch(r"v\d+\.\d+\.\d+", t) or
                (t == base and re.fullmatch(r"v\d+\.\d+\.\d+-rc\.\d+", t))]
    if not releases:
        raise ValueError("Rebase the clone onto a release tag and run aos setup fork apply.")
    tag = git(directory, "describe", "--tags", "--abbrev=0", *[f"--match={t}" for t in releases], commit)
    if base in releases and base in git(directory, "tag", "--points-at", f"{tag}^{{commit}}").splitlines():
        tag = base
    if git(directory, "diff", "--name-only", tag, commit, "--", "aos/core/schema.sql"):
        raise ValueError(f"Restore aos/core/schema.sql from {tag}, commit and run aos setup fork apply.")
    if pin.SERIES.fullmatch(current):
        installation.check_series(current, tag[1:])
    version = f"{tag[1:]}-fork.{commit[:12]}"
    count = int(git(directory, "rev-list", "--count", f"{tag}..{commit}"))
    with installation.runtime(version, dry_run, source=directory, commit=commit) as (release, _):
        if not dry_run:
            check_start(release, version, root)
            projects.pin_roots(root)
            data.update(applied=str(directory), commits=count, recovery=recovery)
            installation.write(record, json.dumps(data))
            installation.write(root / ".aos/aos", installation.shim(version, root, recovery), 0o755)
    return version, commit, count


def fork_update(root, launcher, requested, series, dry_run):
    """Compare the installed commit even if the working branch has moved."""
    record = installation.applied_fork(config.git_layout(root)[0])
    if not record:
        raise ValueError("The fork clone or its record is missing. Restore it or run aos setup fork drop.")
    version = installation.target(requested, series)
    directory = Path(record["applied"])
    commit = installation.installed_commit(config.home() / "cli" / launcher)
    base = "v" + pin.release(launcher)
    tag = "v" + version

    try:
        with tempfile.TemporaryDirectory() as tmp:
            repo = directory
            target = f"refs/tags/{tag}"
            if not git(repo, "tag", "--list", tag):
                # Compare a newer release without changing the user's clone, even in a preview.
                git(directory, "clone", "--bare", "--shared", ".", tmp)
                git(tmp, "fetch", "--no-tags", git(directory, "remote", "get-url", "origin"), target)
                repo, target = tmp, "FETCH_HEAD"
            missing = git(repo, "log", "--oneline", "--no-merges", "--right-only", "--cherry-pick",
                          f"{target}...{commit}", f"^{base}").splitlines()
    except (OSError, ValueError):
        raise ValueError(f"Kept {launcher}. Fetch {tag} in {directory} and retry, or run aos setup fork drop.") from None
    cd = f"git -C {shlex.quote(str(directory))}"
    lines = [f"Kept AOS {launcher}."]
    if missing:
        lines.extend([f"Local commits missing from {tag}:", *missing,
                      f"Run {cd} fetch origin tag {tag} and {cd} rebase {tag}, then aos setup fork apply.",
                      "Or run aos setup fork drop, then aos setup update."])
    else:
        lines.extend([f"Release {tag} contains all local commits.",
                      "Run aos setup fork drop, then aos setup update."])
    return dict(version=version, fork=launcher, missing=missing, preview=dry_run), lines, []
