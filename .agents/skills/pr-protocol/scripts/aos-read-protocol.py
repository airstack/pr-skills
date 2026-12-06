#!/usr/bin/env python3
"""aos-read-protocol.py — list the shared files a fleet role reads before it acts.

Usage: aos-read-protocol.py <role skill>     (for example: aos-read-protocol.py pr-merger)

Lists pr-protocol's SKILL.md, references/harness.md and the references the role's row in
the Roles table names: one `READ|<absolute path>|tokens=<n>` line each (tokens = chars/4),
then `READ|done|files=<n>`. The seat reads each file whole with its Read tool. It prints an
index, not the text: the text of several files passes the harness's Bash output limit
(30k chars in Claude Code), and the seat would see only a preview.
Exit 0: listed. 1: not a fleet role (`READ|unknown-role|<skill>`). 2: a file is missing.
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
    base = aos_protocol.PROTOCOL.resolve()
    try:
        sizes = [(base / f, len((base / f).read_text(encoding="utf-8"))) for f in files]
    except OSError as e:
        print(f"READ|error|{e}")
        return 2
    for path, chars in sizes:
        print(f"READ|{path}|tokens={chars // 4}")
    print(f"READ|done|files={len(sizes)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
