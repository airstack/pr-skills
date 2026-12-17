"""Managed worktrees are private, detached and never force-removed."""

import os
import stat
import subprocess
from pathlib import Path

import msgspec

from aos.core.api import Name, Refused
from aos.core.local_config import primary

from .dependencies import DEPENDENCIES, dependencies


def git(root, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_OPTIONAL_LOCKS="0")
    flags = [
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.fsmonitor=false",
        "-c",
        "submodule.recurse=false",
    ]
    if args[0] in {"status", "checkout"} or args[:2] == ("worktree", "remove"):
        # Git may otherwise execute local clean, smudge or process commands.
        keys = git(root, "config", "--null", "--name-only", "--list")
        drivers = {
            key.rsplit(b".", 1)[0]
            for key in keys.split(b"\0")
            if key.startswith(b"filter.") and key.count(b".") >= 2
        }
        for driver in sorted(drivers):
            for override in (".clean=", ".smudge=", ".process=", ".required=false"):
                flags.extend(["-c", os.fsdecode(driver) + override])
    try:
        return subprocess.check_output(
            ["git", "-C", root, *flags, *args],
            stderr=subprocess.DEVNULL,
            env=env,
            timeout=30,
        )
    except subprocess.SubprocessError as exc:
        raise Refused("workspace.git_failed") from exc


def folder(parent, name, create=True):
    path = parent / name
    if create:
        path.mkdir(exist_ok=True, mode=0o700)
    info = path.lstat()
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & 0o077
    ):
        raise Refused("workspace.private_directory_required")
    return path


def tracked(root):
    return git(root, "ls-files", "-z", "--", ".aos-work")


def fingerprint(repo):
    info = repo.stat()
    return f"{info.st_dev}-{info.st_ino}"


def describe(repo, managed):
    dependencies(repo)
    changes = git(
        repo,
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=all",
        *(["--ignored"] if managed else []),
    )
    head = git(repo, "rev-parse", "--verify", "HEAD").decode().strip()
    branch = git(repo, "branch", "--show-current").decode().strip()
    return {
        "path": str(repo),
        "head": head,
        "branch": branch or None,
        "dirty": bool(changes),
        "managed": managed,
    }


class Local:
    def __init__(self, ws):
        self.ws = ws

    def access(self, action, **selectors):
        with self.ws.authority() as authority:
            result = authority.call("workspace.access", {"action": action, **selectors})
            if result.exit_code:
                raise Refused(result.code)
            self.seat = result.data["seat"]
            return result.data["scope"]

    def primary(self):
        if not self.ws.managed:
            raise Refused("workspace.repository_required")
        common = self.ws.root.parent
        path = primary(common)
        self.check(path)
        return path

    def check(self, repo):
        common = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
        top = git(repo, "rev-parse", "--show-toplevel")
        if (
            Path(os.fsdecode(common.rstrip(b"\n"))).resolve() != self.ws.root.parent
            or Path(os.fsdecode(top.rstrip(b"\n"))).resolve() != repo
        ):
            raise Refused("workspace.repository_mismatch")

    def base(self, *, create=True):
        if not self.ws.managed:
            return folder(self.ws.root, "artifacts", create)
        root = self.primary()
        if tracked(root):
            raise Refused("workspace.tracked_root")
        path = folder(root, ".aos-work", create)
        ignore = path / ".gitignore"
        if create:
            try:
                with ignore.open("x") as stream:
                    stream.write("*\n")
            except FileExistsError:
                pass
        if ignore.is_symlink() or not ignore.is_file() or ignore.read_bytes() != b"*\n":
            raise Refused("workspace.invalid_ignore")
        return path

    def scratch(self, **selectors):
        scope = self.access("scratch", **selectors)
        path = folder(self.base(), "scratch")
        for part in scope.split("/"):
            path = folder(path, part)
        return {"path": str(path), "scope": scope}

    def paths(self, name, *, create=False):
        try:
            msgspec.convert(name, Name)
        except msgspec.ValidationError as exc:
            raise Refused("workspace.invalid_name") from exc
        trees = folder(self.base(create=create), "trees", create)
        parent = folder(trees, self.seat, create)
        return parent / name, parent / ("." + name + ".commit")

    def create(self, name, base):
        self.access("create")
        primary = self.primary()
        repo, marker = self.paths(name, create=True)
        if repo.exists() or repo.is_symlink() or marker.exists() or marker.is_symlink():
            raise Refused("workspace.already_exists")
        head = (
            git(
                primary, "rev-parse", "--verify", "--end-of-options", base + "^{commit}"
            )
            .decode()
            .strip()
        )
        # Refuse dependency aliases before checking out the candidate.
        links = git(primary, "ls-tree", "-rz", head)
        for entry in links.split(b"\0"):
            if entry.startswith(b"120000 "):
                path = Path(os.fsdecode(entry.split(b"\t", 1)[1]))
                if path.name in DEPENDENCIES or "node_modules" in path.parts:
                    raise Refused("workspace.linked_dependency")
        self.access("create")
        git(
            primary,
            "worktree",
            "add",
            "--detach",
            "--no-checkout",
            "--quiet",
            repo,
            head,
        )
        repo.chmod(0o700)
        self.check(repo)
        git(repo, "checkout", "--quiet", "--detach", head)
        info = describe(repo, True)
        if info["head"] != head or info["dirty"] or info["branch"]:
            raise Refused("workspace.unexpected_checkout")
        with marker.open("x") as stream:
            stream.write(f"{head} {fingerprint(repo)}\n")
        return info

    def inspect(self, name=None):
        self.access("inspect")
        if name is None:
            return describe(self.primary(), False)
        repo, marker = self.paths(name)
        folder(repo.parent, name, False)
        if (
            marker.is_symlink()
            or not marker.is_file()
            or not (repo / ".git").is_file()
            or (repo / ".git").is_symlink()
        ):
            raise Refused("workspace.unmanaged")
        self.check(repo)
        info = describe(repo, True)
        info["original"], _, stamp = marker.read_text().strip().partition(" ")
        if stamp != fingerprint(repo):
            raise Refused("workspace.replaced")
        return info

    def cleanup(self, name, yes=False):
        self.access("cleanup")
        info = self.inspect(name)
        path = Path(info["path"])
        if (
            info["dirty"]
            or info["branch"]
            or info["head"] != info["original"]
            or Path.cwd().is_relative_to(path)
        ):
            raise Refused("workspace.preserve")
        # Git status alone skips files marked assume-unchanged or skip-worktree.
        if any(
            row and not row.startswith(b"H ")
            for row in git(path, "ls-files", "-vz").split(b"\0")
        ):
            raise Refused("workspace.hidden_changes")
        admin = Path(
            os.fsdecode(git(path, "rev-parse", "--absolute-git-dir").rstrip(b"\n"))
        )
        if any(
            (admin / name).exists()
            for name in (
                "MERGE_HEAD",
                "CHERRY_PICK_HEAD",
                "REVERT_HEAD",
                "rebase-apply",
                "rebase-merge",
                "sequencer",
                "BISECT_START",
                "locked",
                "index.lock",
            )
        ):
            raise Refused("workspace.in_use")
        if yes:
            self.access("cleanup")
            git(self.primary(), "worktree", "remove", path)
            self.paths(name)[1].unlink()
        return {**info, "removed": yes}
