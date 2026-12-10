"""0001-config-dir — move the root config files into `.aos-pr-skills/` (#86).

Before: `.aos-pr-skills.env` and `.aos-pr-skills.lock` at the repo root, state in `.aos/`.
After:  `.aos-pr-skills/config/pr-skills.env` and `pr-skills.lock`, `.aos-pr-skills/.gitignore`, state in
        `.aos-pr-skills/state/` unless `AOS_DIR` pins it.

This is the one place that knows the old paths. Runtime code never reads them.

Repo part. Needed: a committed root env or lock file exists, `.aos-pr-skills/.gitignore` does not, or the env file
still has an `AOS_SKILLS_LOCK` line that names the old default lock path.
  1. Resolve the env and lock paths as aos-skills-update.py did before (`AOS_PR_SKILLS_ENV`, `AOS_SKILLS_LOCK`).
     A file at a path a setting names stays there: the setting still names it. A setting that names the old default
     path does not count.
  2. `git mv` each other committed root env or lock file to `.aos-pr-skills/config/`. Drop an `AOS_SKILLS_LOCK` line
     that names the old default lock path: the lock is now at the new default path.
  3. Write `.aos-pr-skills/.gitignore`. When the root `.gitignore` ignores the old env or lock file, the new one
     ignores the file at its new path too. The repo keeps its choice, and the machine part's copy does not show as an
     untracked file in the primary checkout.
  4. If the repo has the old layout (a root env or lock file in the index or in HEAD) and the committed env file has
     no `AOS_DIR` line, add `AOS_DIR=".aos"`. Not the root `.gitignore`: a v0.1.x install often has no `.aos/` line
     there, because the scripts write `*` to `.aos/.gitignore`. Committed files decide, so the result is the same on
     every machine. Running seats keep their state. A fresh install has no old file, so it gets no pin.
  5. Leave the root `.gitignore` as it is. Its old lines keep `.aos/` and a gitignored root env file ignored.
Machine part. Needed: the primary checkout has a root env or lock file that git does not track, and no file at its new
path.
  1. Copy each such file to its new path. Leave the old file: seats on old branches still read it.
  2. When the env copy has no `AOS_DIR` line, add `AOS_DIR=".aos"`: an old root file means the old layout (repo
     step 4). Only this machine has that env file.
Never move `.aos/` itself. The repo moves it later, by a change to `AOS_DIR` while no watch runs.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import aos_env  # noqa: E402
import aos_migrate  # noqa: E402

OLD_ENV = ".aos-pr-skills.env"
OLD_LOCK = ".aos-pr-skills.lock"
GITIGNORE = "# Written by pr-skills migration 0001-config-dir.\nstate/\nconfig/*.local.*\n"
KEPT_IGNORED = "# The root .gitignore ignored this file at its old path.\n"
PIN = '# Pinned by migration 0001-config-dir: the state dir stays where it was.\nAOS_DIR=".aos"\n'
HAS_AOS_DIR = re.compile(r"^AOS_DIR=", re.M)
LOCK_LINE = re.compile(r'^AOS_SKILLS_LOCK="([^"]*)"\n?', re.M)


def _resolve(root: Path, raw: str) -> Path:
    p = Path(raw).expanduser()
    return (p if p.is_absolute() else root / p).resolve()


def _env_text(root: Path) -> str:
    """The env file the old updater read, else the one at the new path (after a first run moved it)."""
    if named := os.environ.get("AOS_PR_SKILLS_ENV"):
        candidates = [Path(named).expanduser()]
    else:
        candidates = [root / OLD_ENV, root / aos_env.ENV_REL]
    for path in candidates:
        try:
            return path.read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
    return ""


def _named(root: Path) -> set[Path]:
    """The env and lock paths a setting names, as the old updater resolved them. A setting that names the old default
    path does not count: the file moves, and the setting line goes (`_old_lock_line`)."""
    named = set()
    if env := os.environ.get("AOS_PR_SKILLS_ENV"):
        named.add(_resolve(root, env))
    cfg = dict(aos_env.LINE.findall(_env_text(root)))
    if lock := os.environ.get("AOS_SKILLS_LOCK") or cfg.get("AOS_SKILLS_LOCK"):
        named.add(_resolve(root, lock))
    return named - {(root / OLD_ENV).resolve(), (root / OLD_LOCK).resolve()}


def _old_lock_line(root: Path) -> re.Match | None:
    """An `AOS_SKILLS_LOCK` line in the committed new env file that names the old default lock path."""
    env = root / aos_env.ENV_REL
    if not env.is_file():
        return None
    for m in LOCK_LINE.finditer(env.read_text(encoding="utf-8")):
        if _resolve(root, m.group(1)) == (root / OLD_LOCK).resolve():
            return m
    return None


def _committed_root_files(root: Path) -> list[tuple[str, str]]:
    """(old, new) for each committed root env or lock file that no setting names."""
    named = _named(root)
    return [
        (old, new)
        for old, new in ((OLD_ENV, aos_env.ENV_REL), (OLD_LOCK, aos_env.LOCK_REL))
        if (root / old).is_file() and (root / old).resolve() not in named and aos_migrate.tracked(root, old)
    ]


def _root_ignores(root: Path, name: str) -> bool:
    """Whether the committed root `.gitignore` has a line for the root file or dir `name`. Not `git check-ignore`:
    a machine's own excludes must not change the answer."""
    try:
        lines = {line.strip() for line in (root / ".gitignore").read_text(encoding="utf-8").splitlines()}
    except FileNotFoundError:
        return False
    return bool(lines & {name, f"/{name}", f"{name}/", f"/{name}/"})


def _old_layout(root: Path) -> bool:
    """Whether the repo has the v0.1.x layout: a root env or lock file in the index or in HEAD. HEAD counts too, so a
    second run after a first run moved the files still finds it."""
    if any(aos_migrate.tracked(root, old) for old in (OLD_ENV, OLD_LOCK)):
        return True
    p = subprocess.run(["git", "ls-tree", "--name-only", "HEAD", "--", OLD_ENV, OLD_LOCK],
                       cwd=root, capture_output=True, text=True)  # fmt: skip
    return p.returncode == 0 and bool(p.stdout.strip())  # no HEAD yet: a fresh repo


def _gitignore(root: Path) -> str:
    rel = aos_env.HOME + "/"
    kept = [new[len(rel) :] for old, new in ((OLD_ENV, aos_env.ENV_REL), (OLD_LOCK, aos_env.LOCK_REL))
            if _root_ignores(root, old)]  # fmt: skip
    return GITIGNORE + (KEPT_IGNORED + "".join(f"{k}\n" for k in kept) if kept else "")


def _pin(env: Path) -> bool:
    """Add `AOS_DIR=".aos"` to `env` when it has no `AOS_DIR` line. The caller has found the old layout."""
    text = env.read_text(encoding="utf-8")
    if HAS_AOS_DIR.search(text):
        return False
    env.write_text(text + ("" if text.endswith("\n") or not text else "\n") + PIN, encoding="utf-8")
    return True


def repo_needed(root: Path) -> bool:
    return (
        bool(_committed_root_files(root))
        or not (root / aos_env.GITIGNORE_REL).is_file()
        or _old_lock_line(root) is not None
    )


def repo_apply(root: Path) -> str:
    done = []
    legacy = _old_layout(root)
    for old, new in _committed_root_files(root):
        if (root / new).exists():
            raise aos_migrate.Refused(f"both {old} and {new} exist: keep one, git rm the other, then run it again")
        (root / new).parent.mkdir(parents=True, exist_ok=True)
        aos_migrate.git("mv", "--", old, new, cwd=root)
        done.append(f"moved {old} to {new}")
    while m := _old_lock_line(root):
        env = root / aos_env.ENV_REL
        text = env.read_text(encoding="utf-8")
        env.write_text(text[: m.start()] + text[m.end() :], encoding="utf-8")
        done.append(f"dropped AOS_SKILLS_LOCK (it named the old path {OLD_LOCK})")
    gi = root / aos_env.GITIGNORE_REL
    if not gi.is_file():
        gi.parent.mkdir(parents=True, exist_ok=True)
        gi.write_text(_gitignore(root), encoding="utf-8")
        done.append(f"wrote {aos_env.GITIGNORE_REL}")
    env = root / aos_env.ENV_REL
    if legacy and env.is_file() and aos_migrate.tracked(root, aos_env.ENV_REL) and _pin(env):
        done.append('pinned AOS_DIR=".aos"')
    return "; ".join(done) or "nothing to change"


def _untracked_root_files(primary: Path) -> list[tuple[str, str]]:
    """(old, new) for each root env or lock file in the primary checkout that git does not track, with no file at the
    new path yet."""
    return [
        (old, new)
        for old, new in ((OLD_ENV, aos_env.ENV_REL), (OLD_LOCK, aos_env.LOCK_REL))
        if (primary / old).is_file() and not (primary / new).exists() and not aos_migrate.tracked(primary, old)
    ]


def machine_needed(primary: Path) -> bool:
    return bool(_untracked_root_files(primary))


def machine_apply(primary: Path) -> str:
    done = []
    for old, new in _untracked_root_files(primary):
        path = primary / new
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("xb") as f:  # create only: never overwrite
                f.write((primary / old).read_bytes())
        except FileExistsError:
            continue
        done.append(f"copied {old} to {new}")
        if new == aos_env.ENV_REL and _pin(path):
            done.append('pinned AOS_DIR=".aos"')
    return "; ".join(done) or "nothing to copy"
