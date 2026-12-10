"""aos_migrate.py — load and run the migrations in `../migrations/` (#86). `aos-skills-migrate.py` is the command.

A migration is `migrations/NNNN-<name>.py`. Its id is the file name without `.py`. It has one or two parts. Each part
is a state check and an action that is safe to run twice:
  repo part     repo_needed(root) -> bool, repo_apply(root) -> str
                Committed files, in the checkout the caller sits in (`root`). It runs once, in the update worktree.
  machine part  machine_needed(primary) -> bool, machine_apply(primary) -> str
                Gitignored files in the primary checkout. It runs on every machine. It may only create or copy:
                never delete, move or overwrite a file.
An action returns a short detail for its `MIGRATE|applied|` line. It raises `Refused` to refuse; any other error
(`OSError`, a failed git command, `Broken`, a bug) is a broken read.

`AOS_MIGRATIONS_DIR` names another migrations dir. Only tests set it.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

MIGRATIONS = Path(__file__).resolve().parent.parent / "migrations"
NAME = re.compile(r"^\d{4}-[a-z0-9-]+\.py$")
PARTS = ("repo", "machine")


class Refused(Exception):
    """The migration will not run on this state. The reason says what to do."""


class Broken(Exception):
    """A read failed."""


@dataclass
class Migration:
    id: str
    module: ModuleType

    def has(self, part: str) -> bool:
        return hasattr(self.module, f"{part}_needed") and hasattr(self.module, f"{part}_apply")

    def needed(self, part: str, base: Path) -> bool:
        return bool(getattr(self.module, f"{part}_needed")(base))

    def apply(self, part: str, base: Path) -> str:
        return str(getattr(self.module, f"{part}_apply")(base))


def load(directory: Path | None = None) -> list[Migration]:
    """Every migration in `directory` (default: `AOS_MIGRATIONS_DIR`, else `MIGRATIONS`), in id order."""
    directory = directory or Path(os.environ.get("AOS_MIGRATIONS_DIR") or MIGRATIONS)
    found = []
    for path in sorted(directory.glob("*.py")):
        if not NAME.match(path.name):
            continue
        spec = importlib.util.spec_from_file_location(f"aos_migration_{path.stem.replace('-', '_')}", path)
        if spec is None or spec.loader is None:
            raise Broken(f"cannot load {path}")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        found.append(Migration(path.stem, module))
    return found


def git(*args: str, cwd: Path) -> subprocess.CompletedProcess:
    """A git command in `cwd`. A failure is a broken read."""
    p = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if p.returncode != 0:
        raise Broken(f"git {' '.join(args)}: {(p.stderr.strip().splitlines() or [''])[-1]}")
    return p


def tracked(root: Path, rel: str) -> bool:
    """Whether git tracks `rel` in the checkout `root`."""
    return bool(git("ls-files", "--", rel, cwd=root).stdout.strip())


def pending(root: Path, part: str = "repo", migrations: list[Migration] | None = None) -> list[str]:
    """The ids whose `part` is needed on `root`."""
    return [m.id for m in (load() if migrations is None else migrations) if m.has(part) and m.needed(part, root)]
