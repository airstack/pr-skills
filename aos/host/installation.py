"""Materialize Git release tags once and write checkout launchers."""

import compileall
import fcntl
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from contextlib import contextmanager
from pathlib import Path

from aos.core import location
from aos.docs.standard import STANDARD_ALIASES

from . import config, pin, projects

DOC_DEFAULTS = {
    "docs": config.DOCS,
    "docAliases": dict({name: f"aos:starters/{name}.md" for name in STANDARD_ALIASES}, protocol="pr:protocol.md"),
}

REPO = "airstack/pr-skills"


def target(tag, series=None):
    if series and tag is None:
        try:
            tags = subprocess.check_output(
                ["gh", "api", "--paginate", f"repos/{REPO}/releases",
                 "--jq", ".[] | select(.draft == false and .prerelease == false) | .tag_name"],
                text=True, stderr=subprocess.DEVNULL,
            )
        except OSError, subprocess.CalledProcessError:
            raise ValueError(f"Cannot list releases for {series}. Specify a release tag.") from None
        versions = [t[1:] for t in tags.splitlines()
                    if re.fullmatch(rf"v{re.escape(series)}\.[0-9]+", t)]
        if not versions:
            raise ValueError(f"No stable release for {series}")
        tag = "v" + max(versions, key=lambda v: int(v.split(".")[2]))
    if tag is None:
        try:
            tag = subprocess.check_output(
                [
                    "gh",
                    "release",
                    "view",
                    "--repo",
                    REPO,
                    "--json",
                    "tagName",
                    "--jq",
                    ".tagName",
                ],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
        except OSError, subprocess.CalledProcessError:
            raise ValueError(
                "Cannot read the latest GitHub release. Specify a release tag."
            ) from None
        if not tag.startswith("v"):
            raise ValueError("Expected a v* release tag")
    version = pin.version(tag.removeprefix("v"))
    if series:
        check_series(series, version)
    return version


def supports_series(version):
    return number(version) >= (0, 10, 1)


# The first release that knows seats on other machines.
MACHINES = (0, 10, 37)


def number(version):
    return tuple(map(int, version.split("-")[0].split(".")))


def service_file(service, series):
    base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "systemd/user" / f"aos-{service}-{series}.service"


def service_enabled(service, series):
    """Whether a unit runs this machine home. A trial home of the same user can have its own."""
    try:
        text = service_file(service, series).read_text()
    except FileNotFoundError:
        return False
    return json.dumps("AIRSTACK_AOS_HOME=" + str(config.home()).replace("%", "%%"), ensure_ascii=False) in text


def check_machines(version, project=None):
    """An older release could retire seats on another machine, or give their live work away.

    It also has no `serve` and `link` commands, so systemd would restart an enabled service forever.
    """
    if number(version) >= MACHINES:
        return
    check_allowed(version, project)
    if not project:
        for service in ("serve", "link"):
            if service_enabled(service, pin.series(version)):
                raise ValueError(f"AOS {version} cannot run the enabled aos {service} service. "
                                 f"Run aos {service} disable first.")


def check_allowed(version, project):
    folder = config.home() / "serve" / pin.series(version)
    if not (folder / "machines").is_dir():
        return
    from aos.core import machines

    # An unreadable record can belong to an allowed machine.
    names = sorted(record["name"] if record else key for key, record in machines.records(folder).items()
                   if not record or (project in record["projects"] if project else record["projects"]))
    if names:
        raise ValueError(f"AOS {version} does not know seats on other machines, and this hub allows {', '.join(names)}. "
                         f"Run aos serve remove {names[0]} first.")


def check_series(series, version):
    if pin.series(pin.version(version)) != series:
        raise ValueError(f"AOS {version} is outside series {series}")
    if not supports_series(version):
        raise ValueError(f"AOS {version} cannot read a series pin. "
                         f'Run scripts/install.sh "$PWD" v{version} --exact instead.')
    check_machines(version)


def selection(series):
    return config.home() / "cli" / f"selected-{series}"


def selected(series):
    path = selection(series)
    if not os.path.lexists(path):
        return None
    if not path.is_symlink() and path.is_file():
        value = path.read_bytes()
        version = value.rstrip(b"\n").decode("ascii", errors="replace")
        if (pin.VERSION.fullmatch(version) and pin.release(version) == version and pin.series(version) == series
                and supports_series(version) and value == (version + "\n").encode()
                and installed_commit(path.parent / version)):
            return version
    raise ValueError(f"Invalid AOS selection at {path}")


def previous(series):
    """An explicit install or update can repair an unreadable selection."""
    try:
        return selected(series)
    except (ValueError, OSError):
        return None


def select(series, version):
    """Publish only a complete installation under the registration lock."""
    path = selection(series)
    check_series(series, version)
    if pin.release(version) != version or not installed_commit(path.parent / version):
        raise ValueError(f"Cannot select AOS {version} for {series}")
    write(path, version + "\n", prefix=".install-")


MARKER = "# AOS checkout launcher"


def shim(version, root, fallback=None):
    pin.project_pin(version)
    resolve = ""
    if pin.SERIES.fullmatch(version):
        fallback = pin.version(fallback or selected(version))
        command = f"scripts/install.sh {shlex.quote(str(root))} v{fallback}"
        if pin.series(fallback) != version:
            command = f"scripts/install.sh {shlex.quote(str(root))} v{version}.PATCH"
        resolve = f"""
series=$version
file=$home/cli/selected-$series
invalid() {{
    printf '%s\\n' "Invalid AOS selection at $file." {shlex.quote(f"From the release checkout run {command}, then aos setup update for the newest patch")} >&2
    exit 1
}}
if [ -L "$file" ]; then invalid; fi
if [ ! -e "$file" ]; then
    printf '%s\\n' {shlex.quote(f"No AOS {version} selected. From the release checkout run {command}")} >&2
    exit 1
fi
[ -f "$file" ] && [ -r "$file" ] || invalid
{{
    IFS= read -r version || invalid
    if IFS= read -r extra || [ -n "$extra" ]; then invalid; fi
}} < "$file" || invalid
case $version in
    0.10.0|0.10.0-*|*-fork.*|*[!0-9A-Za-z.-]*) invalid ;;
    "$series".[0-9]*) ;;
    *) invalid ;;
esac
dir=$home/cli/$version
[ -f "$dir/aos" ] && [ -x "$dir/aos" ] || invalid
[ ! -L "$dir" ] && [ ! -L "$dir/aos" ] || invalid
[ -f "$dir/.aos-release" ] && [ ! -L "$dir/.aos-release" ] || invalid
IFS= read -r tag < "$dir/.aos-release" && [ "$tag" = "v$version" ] || invalid
"""
    if "-fork." in version:
        recovery = pin.version(fallback or pin.release(version))
        resolve = f"\nrecovery={recovery}"
        unavailable = 'echo "AOS $version unavailable. Run \\"$home/cli/$recovery/aos\\" setup fork drop." >&2'
    else:
        unavailable = 'echo "AOS $version unavailable. Run aos setup install $version using an installed version, or scripts/install.sh \\"$root\\" v$version from the release checkout." >&2'
    return f"""#!/bin/sh
{MARKER}
set -eu
version={version}
home=${{AIRSTACK_AOS_HOME:-${{HOME:+$HOME/.airstack/aos}}}}
case $home in
/*) ;;
"") echo "Set AIRSTACK_AOS_HOME or HOME to an absolute path." >&2; exit 1 ;;
*)
    echo "AOS home $home is not absolute. Set AIRSTACK_AOS_HOME or HOME to an absolute path." >&2
    exit 1
    ;;
esac{resolve}
release=$home/cli/$version
if [ ! -f "$release/aos" ] || [ ! -x "$release/aos" ]; then
    root={shlex.quote(str(root))}
    {unavailable}
    exit 1
fi
exec "$release/aos" "$@"
"""


def shim_version(root):
    """The exact pin or series written in a launcher, or None without one."""
    local = root / ".aos/aos"
    if local.resolve() != local or (local.exists() and not local.is_file()):
        raise ValueError(f"Invalid path: {local}")
    if not local.exists():
        return None
    # The launcher names its version on one `version=` line. Prune keeps it.
    match = re.search(r"^version=(\S+)$", local.read_text(errors="replace"), re.M)
    if match:
        return pin.project_pin(match[1])
    raise ValueError(f"Unrecognized launcher: {local}")


def shim_recovery(root):
    local = root / ".aos/aos"
    if local.is_file():
        match = re.search(r"^recovery=(\S+)$", local.read_text(errors="replace"), re.M)
        if match:
            return pin.version(match[1])


def applied_fork(common):
    try:
        data = config.load(common / "aos-fork.json")
        if (Path(data["applied"]) / ".git").exists():
            return data
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return {}


def machine_launcher(python):
    # Resolve a symlinked launcher, for example one in ~/bin, to its release.
    return f"""#!/bin/sh
set -eu
launcher=$0
[ ! -L "$launcher" ] || launcher=$(readlink -f -- "$launcher")
python={shlex.quote(str(python))}
if [ ! -f "$python" ] || [ ! -x "$python" ]; then
    echo "Python 3.15 unavailable at $python. Restore Python at this path, or stop sessions using this version, remove ${{launcher%/*}} and reinstall it with scripts/install.sh." >&2
    exit 1
fi
export PYTHONPATH="${{launcher%/*}}/lib"
exec "$python" -BP -m aos.entry "$@"
"""


def installed_commit(root):
    marker = root / ".aos-release"
    if (
        root.is_symlink()
        or any(path.is_symlink() for path in root.rglob("*"))
        or not marker.is_file()
        or not (root / "aos").is_file()
        or not os.access(root / "aos", os.X_OK)
    ):
        return None
    fields = marker.read_text().splitlines()
    if (
        len(fields) == 2
        and fields[0] == "v" + root.name
        and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", fields[1])
    ):
        return fields[1]
    return None


def release_commit(source, version, work):
    """Peel the exact tag once. Archive the resolved commit even if the tag moves."""
    ref = f"refs/tags/v{version}"
    try:
        if source is None:
            source = work / "git"
            source.mkdir()
            for args in (
                ["init", "-q"],
                [
                    "fetch",
                    "--depth=1",
                    "--no-tags",
                    f"https://github.com/{REPO}.git",
                    f"{ref}:{ref}",
                ],
            ):
                subprocess.run(
                    ["git", "-C", source, *args],
                    check=True,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        commit = subprocess.check_output(
            ["git", "-C", source, "rev-parse", "--verify", ref + "^{commit}"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        return source, commit
    except subprocess.CalledProcessError:
        raise ValueError(
            f"Cannot read release v{version}. Check the tag and repository access."
        ) from None


def extract(source, commit, work):
    try:
        with (work / "tag.tar").open("wb") as out:
            subprocess.run(
                [
                    "git",
                    "-C",
                    source,
                    "archive",
                    "--format=tar",
                    commit,
                    "aos",
                    "skills",
                    "guides",
                ],
                stdout=out,
                stderr=subprocess.DEVNULL,
                check=True,
            )
        release = work / "release"
        with tarfile.open(work / "tag.tar") as archive:
            for member in archive:
                if not (member.isfile() or member.isdir()):
                    raise ValueError(f"Unexpected link or special file in {commit}")
                archive.extract(member, release, filter="data")
        (release / "lib").mkdir()
        (release / "aos").rename(release / "lib/aos")
        return release
    except subprocess.CalledProcessError, tarfile.TarError:
        raise ValueError(f"Cannot extract release commit {commit}") from None


@contextmanager
def runtime(version, dry_run, *, source=None, python=None, verify=False, commit=None):
    """Call under the registration lock for writes. A preview uses only scratch space."""
    base = config.home() / "cli"
    table = location.mounts()
    location.check(base, table, directory=True)
    dest = base / version
    installed = installed_commit(dest)
    if installed:
        if source is not None or verify:
            if commit is None:
                with tempfile.TemporaryDirectory() as tmp:
                    _, commit = release_commit(source, version, Path(tmp))
            if installed != commit:
                raise ValueError(
                    f"Release tag v{version} moved from {installed} to {commit}. "
                    "The installed runtime is unchanged."
                )
        yield dest, False
        return
    if dest.exists() or dest.is_symlink():
        raise ValueError(f"Unrecognized installation at {dest}")
    if not dry_run:
        location.private(base, table, True)
        if shutil.disk_usage(base).free < 5 << 30:
            raise ValueError("Need at least 5 GiB free for installation")
    with tempfile.TemporaryDirectory(
        dir=None if dry_run else base, prefix=".install-"
    ) as tmp:
        if commit is None:
            source, commit = release_commit(source, version, Path(tmp))
        release = extract(source, commit, Path(tmp))
        if dry_run:
            yield release, True
            return
        (release / ".aos-release").write_text(f"v{version}\n{commit}\n")
        (release / "aos").write_text(machine_launcher(python or sys.executable))
        (release / "aos").chmod(0o755)
        if not compileall.compile_dir(release / "lib", quiet=2, ddir=str(dest / "lib")):
            # compileall suppresses diagnostics. Locate the syntax error only on failure.
            for path in (release / "lib").rglob("*.py"):
                name = path.relative_to(release / "lib")
                try:
                    compile(path.read_bytes(), str(name), "exec")
                except SyntaxError as error:
                    source_line = f"{name}:{error.lineno}" if error.lineno else str(name)
                    raise ValueError(f"{source_line}: {error.msg}. Fix the file and retry.") from None
            raise ValueError(f"Cannot precompile AOS {version}")
        release.rename(dest)
        yield dest, True


def write(path, text, mode=0o644, *, prefix=None):
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=prefix, mode="wb", delete=False) as out:
        out.write(text.encode() if isinstance(text, str) else text)
    try:
        os.chmod(out.name, mode)
        os.replace(out.name, path)
    finally:
        Path(out.name).unlink(missing_ok=True)


def project_file(cwd):
    path = config.primary(cwd) / "project.jsonc"
    if path.resolve() != path:
        raise ValueError("Linked configuration")
    return path


def set_pin(path, version):
    """Replace only the top-level value, preserving comments and nested settings."""
    if pin.release(version) != version:
        raise ValueError("Use a release for the project pin. Run aos setup fork apply for a fork.")
    data = config.load(path) if path.exists() else {}
    if data.get("aos") == version:
        return
    text = path.read_text() if path.exists() else "{}\n"
    clean = pin.TOKEN.sub(
        lambda m: " " * len(m[0]) if m[0].startswith("/") else m[0], text
    )
    start = clean.index("{") + 1
    if "aos" not in data:
        end = start
        value = f'"aos": "{version}"' + (", " if data else "")
    else:
        pin.project_pin(data["aos"])
        decoder = json.JSONDecoder()
        while True:
            key, offset = decoder.raw_decode(
                clean, len(clean) - len(clean[start:].lstrip())
            )
            start = clean.index(":", offset) + 1
            start = len(clean) - len(clean[start:].lstrip())
            _, end = decoder.raw_decode(clean, start)
            if key == "aos":
                break
            start = clean.index(",", end) + 1
        value = json.dumps(version)
    write(
        path,
        text[:start] + value + text[end:],
        path.stat().st_mode & 0o777 if path.exists() else 0o644,
    )


def prepare(path, version, fallback=None):
    root = path.parents[2]
    ignore = root / ".gitignore"
    local = root / ".aos/aos"
    for file in (ignore, local):
        if file.is_symlink() or (file.exists() and not file.is_file()):
            raise ValueError(f"Invalid path: {file}")
    previous = local.read_bytes() if local.exists() else None
    if previous is not None and MARKER.encode() not in previous.splitlines():
        raise ValueError(f"Unrecognized launcher: {local}")
    projects.pin_roots(root)
    content = ignore.read_text() if ignore.exists() else ""
    if ".aos/aos" not in content.splitlines():
        with ignore.open("a") as out:
            if content and not content.endswith("\n"):
                print(file=out)
            print(".aos/aos", file=out)
    path.parent.mkdir(parents=True, exist_ok=True)
    set_pin(path, version)
    settings = config.load(path)
    missing = "".join(
        f'"{key}": {json.dumps(value)}, '
        for key, value in DOC_DEFAULTS.items() if key not in settings
    )
    if missing:
        text = path.read_text()
        start = pin.TOKEN.sub(lambda m: " " * len(m[0]) if m[0].startswith("/") else m[0], text).index("{") + 1
        write(path, text[:start] + missing + text[start:],
              path.stat().st_mode & 0o777)
    if previous and re.search(rb"^version=\S+-fork\.", previous, re.M):
        print(f"Fork {shim_version(root)} stays active. Run aos setup fork drop to restore the pin.")
        return
    content = shim(version, root, fallback).encode()
    if previous != content or not os.access(local, os.X_OK):
        write(local, content, 0o755)


def checkout_pins():
    """Map each version to the checkouts that pin it or whose launcher runs it."""
    pins, warnings = {}, []
    for root in projects.pin_roots():
        name = root
        try:
            path = Path(root) / ".aos/config/project.jsonc"
            if path.resolve() != path:
                raise ValueError("Linked configuration")
            data = config.load(path)
            version = pin.project_pin(data.get("aos"))
            if isinstance(data.get("id"), str) and config.NAME.fullmatch(data["id"]):
                name = data["id"]
            pins.setdefault(version, set()).add(name)
        except (ValueError, OSError) as error:
            warnings.append(f"Skipped {root}: {error}")
        try:
            if launcher := shim_version(Path(root)):
                pins.setdefault(launcher, set()).add(name)
                if "-fork." in launcher:
                    if recovery := shim_recovery(Path(root)):
                        pins.setdefault(recovery, set()).add(name)
        except (ValueError, OSError) as error:
            warnings.append(f"Skipped launcher in {root}: {error}")
    return pins, warnings


def inventory(prune, dry_run):
    pins, warnings = checkout_pins()
    rows, cleanup = [], []
    base = config.home() / "cli"
    location.check(base, location.mounts(), directory=True)
    selections = {}
    for path in base.glob("selected-*"):
        series = path.name.removeprefix("selected-")
        if not pin.SERIES.fullmatch(series):
            continue
        try:
            version = selected(series)
        except (ValueError, OSError) as error:
            warnings.append(f"{error}. Repair the selection before pruning.")
            prune = False
            continue
        if version:
            selections[version] = series
            pins.setdefault(version, set()).update(pins.get(series, ()))
    for folder in sorted(base.glob("*")):
        if folder.is_symlink():
            continue
        if prune and folder.name.startswith(".install-") and folder.is_file():
            cleanup.append(folder.name)
            if not dry_run:
                folder.unlink()
        if not folder.is_dir():
            continue
        version = folder.name
        if not pin.VERSION.fullmatch(version):
            # Install and prune hold the registration lock, so these are abandoned.
            if prune and version.startswith((".remove-", ".install-")):
                cleanup.append(version)
                if not dry_run:
                    shutil.rmtree(folder)
            continue
        commit = installed_commit(folder)
        if not commit:
            continue
        names = sorted(pins.get(version, ()))
        with (folder / ".aos-release").open() as marker:
            try:
                fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
                running = False
            except BlockingIOError:
                running = True
            remove = prune and version not in selections and not names and not running
            rows.append(
                dict(
                    version=version,
                    commit=commit,
                    selected=selections.get(version),
                    projects=names,
                    running=running,
                    remove=remove,
                )
            )
            if remove and not dry_run:
                retired = base / f".remove-{version}-{secrets.token_hex(8)}"
                folder.rename(retired)
                shutil.rmtree(retired)
    return rows, warnings, cleanup
