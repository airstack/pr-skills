#!/usr/bin/env python3
"""aos-read-protocol.py — list the shared files a fleet role reads before it acts, and write its runbook.

Usage: aos-read-protocol.py <role skill> [--launched-by <role>]     (for example: aos-read-protocol.py pr-merger)

Prints, in this order, so the first lines survive a cut:
  RUNTIME|harness=<h>|t3=yes|no          (aos_runtime.py)
  SETUP|<state>                          (none yet: part 5, `aos-setup.py check`, plugs in at `setup_lines`)
  ROLE|unsupported|<role>|needs t3       a role this runtime cannot serve
  READ|<absolute path>|tokens=<n>        pr-protocol's SKILL.md, the role's references, then its runbook
  READ|done|files=<n>
Tokens are chars/4. The seat reads each file whole with its Read tool. It prints an index, not the text: the text of
several files passes the harness's Bash output limit (30k chars in Claude Code), and the seat would see only a preview.

The runbook is `<aos dir>/runtime/<harness>[-t3]-<role>-<hash8>.md`: the role's operations from `runtime/`
(aos_protocol.runbook). Its name ends in a hash of its text, so equal text is one file, and two checkouts with other
pieces write other files. Written atomically (a temp file, then a rename); runbooks not written for 7 days are
deleted. `--launched-by <role>`: a seat another role started (its brief says so); part 5 skips the owner's setup
prompt for it. It grants nothing.

Exit 0: listed. 1: not a fleet role (`READ|unknown-role|<skill>`), or the role is unsupported here (`ROLE|` line;
the files are still listed). 2: usage, a file is missing, or the runbook could not be written.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aos_env  # noqa: E402
import aos_protocol  # noqa: E402
import aos_runtime  # noqa: E402

KEEP_DAYS = 7


def setup_lines(role: str, launched_by: str | None) -> list[str]:
    """`SETUP|` lines from `aos-setup.py check` (part 5, #90). None yet."""
    return []


def write_runbook(text: str, name: str) -> Path:
    """Write `text` to the runtime dir under `name`, atomically; prune runbooks not written for KEEP_DAYS."""
    d = aos_env.aos_dir(Path(__file__).resolve().parent) / "runtime"
    d.mkdir(parents=True, exist_ok=True)
    path = d / name
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        os.utime(path)  # "written" again: the prune keeps it
    else:
        fd, tmp = tempfile.mkstemp(dir=d, prefix=f".{name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    cutoff = time.time() - KEEP_DAYS * 86400
    for old in d.iterdir():
        try:
            if old != path and old.is_file() and old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            pass
    return path


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("role")
    ap.add_argument("--launched-by", default=None)
    try:
        args = ap.parse_args(argv)
    except SystemExit:
        print(__doc__.strip().splitlines()[2], file=sys.stderr)
        return 2
    harness, t3 = aos_runtime.harness(), aos_runtime.t3_on()
    print(aos_runtime.runtime_line())
    for line in setup_lines(args.role, args.launched_by):
        print(line)
    try:
        files = aos_protocol.required(args.role)
    except OSError as e:
        print(f"READ|error|{e}")
        return 2
    if files is None:
        print(f"READ|unknown-role|{args.role}")
        return 1
    name = args.role.split(":")[-1].strip().lstrip("/")
    refused = name in aos_protocol.NEEDS_T3 and not t3
    if refused:
        print(f"ROLE|unsupported|{name}|needs t3")
    base = aos_protocol.PROTOCOL.resolve()
    try:
        sizes = [(base / f, len((base / f).read_text(encoding="utf-8"))) for f in files]
        text = aos_protocol.runbook(name, harness, t3)
        tag = f"{harness}-t3" if t3 else harness
        path = write_runbook(text, f"{tag}-{name}-{text.rstrip().rsplit('|', 1)[1]}.md")
    except (OSError, LookupError) as e:
        print(f"READ|error|{e}")
        return 2
    for p, chars in [*sizes, (path, len(text))]:
        print(f"READ|{p}|tokens={chars // 4}")
    print(f"READ|done|files={len(sizes) + 1}")
    return 1 if refused else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
