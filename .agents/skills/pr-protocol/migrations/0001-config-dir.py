"""0001-config-dir — move the root config files into `.aos-pr-skills/` (#86).

Before: `.aos-pr-skills.env` and `.aos-pr-skills.lock` at the repo root, state in `.aos/`.
After:  `.aos-pr-skills/config/pr-skills.env` and `pr-skills.lock`, `.aos-pr-skills/.gitignore`, state in
        `.aos-pr-skills/state/` unless `AOS_DIR` pins it.

This is the one place that knows the old paths. Runtime code never reads them.

Repo part. Needed: a committed root env or lock file exists, or `.aos-pr-skills/.gitignore` does not.
  1. Resolve the env and lock paths as aos-skills-update.py did before (`AOS_PR_SKILLS_ENV`, `AOS_SKILLS_LOCK`).
     A file at a path a setting names stays there: the setting still names it.
  2. `git mv` each other committed root env or lock file to `.aos-pr-skills/config/`.
  3. Write `.aos-pr-skills/.gitignore`. When the root `.gitignore` ignores the old env or lock file, the new one
     ignores the file at its new path too. The repo keeps its choice, and the machine part's copy does not show as an
     untracked file in the primary checkout.
  4. If the root `.gitignore` names `.aos/` and the committed env file has no `AOS_DIR` line, add `AOS_DIR=".aos"`.
     The committed `.gitignore` decides, so the result is the same on every machine. Running seats keep their state.
  5. Leave the root `.gitignore` as it is. Its old lines keep `.aos/` and a gitignored root env file ignored.
Machine part. Needed: the primary checkout has a root env file that git does not track, and no
`.aos-pr-skills/config/pr-skills.env`.
  1. Copy the old file to the new path. Leave the old file: seats on old branches still read it.
  2. Pin the state dir in the copy, by the rule of repo step 4. Only this machine has that env file.
Never move `.aos/` itself. The repo moves it later, by a change to `AOS_DIR` while no watch runs.
"""

from __future__ import annotations

import os
import re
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


def _named(root: Path) -> set[Path]:
    """The env and lock paths a setting names, as the old updater resolved them."""
    named = set()
    if env := os.environ.get("AOS_PR_SKILLS_ENV"):
        named.add(Path(env).expanduser().resolve())
    cfg = aos_env.read_env(Path(env) if env else root / OLD_ENV)
    if lock := os.environ.get("AOS_SKILLS_LOCK") or cfg.get("AOS_SKILLS_LOCK"):
        p = Path(lock).expanduser()
        named.add((p if p.is_absolute() else root / p).resolve())
    return named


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


def _ignores_old_state(root: Path) -> bool:
    return _root_ignores(root, ".aos")


def _gitignore(root: Path) -> str:
    rel = aos_env.HOME + "/"
    kept = [new[len(rel) :] for old, new in ((OLD_ENV, aos_env.ENV_REL), (OLD_LOCK, aos_env.LOCK_REL))
            if _root_ignores(root, old)]  # fmt: skip
    return GITIGNORE + (KEPT_IGNORED + "".join(f"{k}\n" for k in kept) if kept else "")


def _pin(env: Path, root: Path) -> bool:
    """Add `AOS_DIR=".aos"` to `env` when the root `.gitignore` names `.aos/` and `env` has no `AOS_DIR` line."""
    text = env.read_text(encoding="utf-8")
    if not _ignores_old_state(root) or HAS_AOS_DIR.search(text):
        return False
    env.write_text(text + ("" if text.endswith("\n") or not text else "\n") + PIN, encoding="utf-8")
    return True


def repo_needed(root: Path) -> bool:
    return bool(_committed_root_files(root)) or not (root / aos_env.GITIGNORE_REL).is_file()


def repo_apply(root: Path) -> str:
    done = []
    for old, new in _committed_root_files(root):
        if (root / new).exists():
            raise aos_migrate.Refused(f"both {old} and {new} exist: keep one, git rm the other, then run it again")
        (root / new).parent.mkdir(parents=True, exist_ok=True)
        aos_migrate.git("mv", "--", old, new, cwd=root)
        done.append(f"moved {old} to {new}")
    gi = root / aos_env.GITIGNORE_REL
    if not gi.is_file():
        gi.parent.mkdir(parents=True, exist_ok=True)
        gi.write_text(_gitignore(root), encoding="utf-8")
        done.append(f"wrote {aos_env.GITIGNORE_REL}")
    env = root / aos_env.ENV_REL
    if env.is_file() and aos_migrate.tracked(root, aos_env.ENV_REL) and _pin(env, root):
        done.append('pinned AOS_DIR=".aos"')
    return "; ".join(done) or "nothing to change"


def machine_needed(primary: Path) -> bool:
    old = primary / OLD_ENV
    return old.is_file() and not (primary / aos_env.ENV_REL).exists() and not aos_migrate.tracked(primary, OLD_ENV)


def machine_apply(primary: Path) -> str:
    new = primary / aos_env.ENV_REL
    new.parent.mkdir(parents=True, exist_ok=True)
    data = (primary / OLD_ENV).read_bytes()
    try:
        with new.open("xb") as f:  # create only: never overwrite
            f.write(data)
    except FileExistsError:
        return f"{aos_env.ENV_REL} exists: left as it is"
    done = [f"copied {OLD_ENV} to {aos_env.ENV_REL}"]
    if _pin(new, primary):
        done.append('pinned AOS_DIR=".aos"')
    return "; ".join(done)
