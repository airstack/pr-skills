#!/usr/bin/env -S uv run --script
"""aos-skills-migrate.py — run the pr-skills migrations this checkout needs (#86).

    aos-skills-migrate.py [--repo|--machine]

Run it from the target repo, in the checkout the update is made in. Each migration (`../migrations/NNNN-<name>.py`,
`aos_migrate.py` says what one holds) has a repo part, a machine part, or both. In id order, it runs each part whose
state check is true. Default: both parts.
  --repo     only repo parts: committed files in this checkout. The update PR carries them to every machine.
  --machine  only machine parts: gitignored files in the primary checkout. They only create or copy files.
It writes files and commits nothing. A second run finds nothing to do.

Output, one line per part it ran:
  MIGRATE|applied|<id>|repo|<what it did>
  MIGRATE|applied|<id>|machine|<what it did>
  MIGRATE|none                                    nothing was needed
  MIGRATE|refused|<id>|<part>|<reason>            it stops there; the reason says what to do
  MIGRATE|error|<id or ->|<part or ->|<detail>    a broken read; it stops there
Exit: 0 done (or nothing needed); 1 a refusal; 2 a broken read.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import aos_env  # noqa: E402
import aos_migrate  # noqa: E402


def out(line: str) -> None:
    print(line, flush=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="aos-skills-migrate.py", description=__doc__.splitlines()[0])
    which = ap.add_mutually_exclusive_group()
    which.add_argument("--repo", action="store_true", help="only repo parts")
    which.add_argument("--machine", action="store_true", help="only machine parts")
    a = ap.parse_args(argv)
    parts = ["repo"] if a.repo else ["machine"] if a.machine else list(aos_migrate.PARTS)

    root = aos_env.checkout_root(Path.cwd())
    primary = aos_env.primary_root(Path.cwd())
    if root is None or primary is None:
        out("MIGRATE|error|-|-|not a git checkout: run it from the target repo")
        return 2
    try:
        migrations = aos_migrate.load()
    except Exception as e:  # noqa: BLE001 - a migration that does not load is a broken read
        out(f"MIGRATE|error|-|-|{type(e).__name__}: {e}")
        return 2

    applied = 0
    for m in migrations:
        for part in parts:
            if not m.has(part):
                continue
            base = root if part == "repo" else primary
            try:
                if not m.needed(part, base):
                    continue
                detail = m.apply(part, base)
                if m.needed(part, base):
                    raise aos_migrate.Refused("still needed after it ran: fix the state by hand, then run it again")
            except aos_migrate.Refused as e:
                out(f"MIGRATE|refused|{m.id}|{part}|{e}")
                return 1
            except Exception as e:  # noqa: BLE001 - any other error is a broken read: exit 2, never a traceback
                out(f"MIGRATE|error|{m.id}|{part}|{type(e).__name__}: {e}")
                return 2
            out(f"MIGRATE|applied|{m.id}|{part}|{detail}")
            applied += 1
    if not applied:
        out("MIGRATE|none")
    return 0


if __name__ == "__main__":
    sys.exit(main())
