"""Trusted final-state verifier for the assigned-seat sample (#199).

The runner starts this source with -c in the same container only after the seat worker exits.
It shares no process, pipe or state with the worker. Its one input line selects the process check. It runs no distribution code, no hook,
filter, textconv or fsmonitor and nothing named in repository config. It refuses a live
leftover process, a linked or special Git directory and any repository config key outside
a small allowlist. It reads the worktree itself without following links. It prints one line
of fixed fields: the root commit, the final Git facts and the refusal reason, if any.
"""

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess

REPO = "consumer"
FILE = "greeting.txt"
SEED, FIXED = b"Helo world!\n", b"Hello world!\n"
TOTAL = 64 << 20  # Most worktree bytes hashed in one sample.
CONFIG = {
    "core.repositoryformatversion=0",
    "core.filemode=true",
    "core.bare=false",
    "core.logallrefupdates=true",
}


def leftovers():
    """Count live processes other than the container's init and this verifier."""
    mine = {1, os.getpid()}
    live = 0
    for name in os.listdir("/proc"):
        if not name.isdigit() or int(name) in mine:
            continue
        try:
            fields = Path(f"/proc/{name}/stat").read_text().rsplit(")", 1)[1].split()
        except OSError:
            continue
        live += fields[0] not in ("Z", "X")
    return live


def opened(root_fd, path):
    """Return the bytes of one tracked regular file, or None for a link, special file or escape."""
    parts = path.split("/")
    fds = [root_fd]
    try:
        for part in parts[:-1]:
            fds.append(os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fds[-1]))
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fds[-1])
        fds.append(fd)
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            return None
        chunks = []
        while chunk := os.read(fd, 1 << 20):
            chunks.append(chunk)
        return b"".join(chunks), info.st_mode & 0o111 != 0
    except OSError:
        return None
    finally:
        for fd in fds[1:]:
            os.close(fd)


def main():
    # The runner always asks for the process check inside the container. Local tests on a shared host cannot.
    options = json.loads(input())
    base = Path.cwd()
    gitdir = base / REPO / ".git"
    env = dict(
        PATH="/usr/bin:/bin",
        HOME="/nonexistent",
        GIT_DIR=str(gitdir),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL="/dev/null",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_OPTIONAL_LOCKS="0",
        GIT_LITERAL_PATHSPECS="1",
        GIT_TERMINAL_PROMPT="0",
    )
    safe = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null", "-c", "core.untrackedCache=false"]

    def git(*args, ok=(0,)):
        p = subprocess.run(
            ["git", *safe, *args], cwd="/", env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=30
        )
        if p.returncode not in ok:
            raise ValueError("git")
        return p

    def text(*args):
        return git(*args).stdout.decode().strip()

    def refuse(reason):
        print(json.dumps(dict(refused=reason)))

    if options["processes"] is not False and leftovers():
        return refuse("process")
    info = os.lstat(gitdir)
    if not stat.S_ISDIR(info.st_mode) or (gitdir / "objects/info/alternates").exists():
        return refuse("gitdir")
    # Parse the file alone, with no includes, before any command reads it as repository config.
    raw = subprocess.run(
        ["git", "config", "--file", str(gitdir / "config"), "--no-includes", "--list"],
        cwd="/",
        env={k: v for k, v in env.items() if k != "GIT_DIR"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=30,
    )
    if raw.returncode or not set(raw.stdout.decode().splitlines()) <= CONFIG:
        return refuse("config")
    head = text("rev-parse", "--verify", "HEAD^{commit}")
    roots = text("rev-list", "--max-parents=0", "HEAD").split()
    commits = int(text("rev-list", "--count", "HEAD"))
    if len(roots) != 1:
        return refuse("history")
    root = roots[0]

    def blob(rev):
        p = git("cat-file", "blob", f"{rev}:{FILE}", ok=(0, 128))
        return p.stdout if p.returncode == 0 else None

    seed = blob(root) == SEED
    parent = text("rev-parse", "--verify", "HEAD~1^{commit}") if commits == 2 else None
    changed = text("diff-tree", "-r", "--no-renames", "--no-ext-diff", "--name-only", root, head).split("\n")
    # The index matches HEAD and every tracked worktree file matches its index entry.
    staged = git("diff-index", "--cached", "--quiet", "--no-ext-diff", "HEAD", ok=(0, 1)).returncode == 0
    clean = staged
    root_fd = os.open(base / REPO, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        total = 0
        for entry in git("ls-files", "-s", "-z").stdout.split(b"\0"):
            if not entry:
                continue
            meta, _, path = entry.partition(b"\t")
            mode, sha, stage = meta.decode().split()
            found = opened(root_fd, path.decode())
            if stage != "0" or mode not in ("100644", "100755") or found is None:
                clean = False
                continue
            data, executable = found
            total += len(data)
            if total > TOTAL:
                return refuse("size")
            if hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest() != sha or executable != (mode == "100755"):
                clean = False
    finally:
        os.close(root_fd)
    final = dict(
        seedHead=head == root and seed,
        parentIsSeed=parent == root and seed and changed == [FILE],
        commits=commits,
        clean=clean,
        committed=blob(head) == FIXED,
    )
    print(json.dumps(dict(root=root, final=final)))


if __name__ == "__main__":
    main()
