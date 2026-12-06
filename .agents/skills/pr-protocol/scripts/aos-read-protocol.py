#!/usr/bin/env python3
"""aos-read-protocol.py — print the shared files a fleet role reads before it acts.

Usage: aos-read-protocol.py <role skill>     (for example: aos-read-protocol.py pr-merger)

Prints pr-protocol's SKILL.md, references/harness.md and the references the role's row in
the Roles table names. Each file starts with `READ|<path>|tokens=<n>` (path from the repo
root, tokens = chars/4); the last line is `READ|done|files=<n>`.
Exit 0: printed. 1: not a fleet role (`READ|unknown-role|<skill>`). 2: a file is missing.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aos_protocol  # noqa: E402


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    try:
        files = aos_protocol.required(argv[0])
    except OSError as e:
        print(f"READ|error|{e}")
        return 2
    if files is None:
        print(f"READ|unknown-role|{argv[0]}")
        return 1
    base = aos_protocol.PROTOCOL
    root = base.parents[2]  # the checkout: .agents/skills/pr-protocol -> .
    show = lambda p: p.relative_to(root) if p.is_relative_to(root) else p  # noqa: E731
    try:
        texts = [(base / f, (base / f).read_text(encoding="utf-8")) for f in files]
    except OSError as e:
        print(f"READ|error|{e}")
        return 2
    for path, text in texts:
        print(f"READ|{show(path)}|tokens={len(text) // 4}")
        print(text.rstrip("\n"))
        print()
    print(f"READ|done|files={len(texts)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
