#!/usr/bin/env python3
"""aos-read-protocol.py — list the shared files a fleet role reads before it acts, and write its runbook.

Usage: aos-read-protocol.py <role skill> [--launched-by <role>]     (for example: aos-read-protocol.py pr-merger)

Prints, in this order, so the first lines survive a cut:
  RUNTIME|harness=<h>|t3=yes|no          (aos_runtime.py)
  MIGRATE|applied|<id>|machine|<what>    a machine migration it ran first (`aos-skills-migrate.py --machine`)
  MIGRATE|refused|...                    one that refused (then `SETUP|broken`)
  SETUP|<state>[|stop|go|note|<detail>]  `aos-setup.py check`, one line per true state
  ROLE|unsupported|<role>|needs t3       a role this runtime cannot serve
  READ|<absolute path>|tokens=<n>        pr-protocol's SKILL.md, the role's references, then its runbook
  READ|done|files=<n>
Tokens are chars/4. The seat reads each file whole with its Read tool. It prints an index, not the text: the text of
several files passes the harness's Bash output limit (30k chars in Claude Code), and the seat would see only a preview.

The runbook is `<aos dir>/runtime/<harness>[-t3]-<role>-<hash8>.md`: the role's operations from `runtime/`
(aos_protocol.runbook), then its `## TOOLS` section (#117): `TOOLS|Run `<command> --help` once before the first use
of a tool.` and one `TOOL|<name>|<use>|<command>` line per tool, from the built-in tools and the repo's `tools` in
config.json. Its name ends in a hash of its text, so equal text is one file, and two checkouts with other
pieces write other files. Written atomically (a temp file, then a rename); runbooks not written for 7 days are
deleted. `--launched-by <role>`: a seat another role started (its brief says so); a setup stop state does not stop
it. It grants nothing.

Exit 0: listed. 1: not a fleet role (`READ|unknown-role|<skill>`), the role is unsupported here (`ROLE|` line), or a
`SETUP|<state>|stop|` line: the owner started this session and the setup must be fixed first (the files are still
listed). 2: usage, a file is missing, or the runbook could not be written.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aos_env  # noqa: E402
import aos_models  # noqa: E402
import aos_protocol  # noqa: E402
import aos_runtime  # noqa: E402

KEEP_DAYS = 7


MIGRATE = Path(__file__).resolve().parent / "aos-skills-migrate.py"


def migrate_machine(base: Path) -> tuple[list[str], str]:
    """Run the machine parts of the migrations (they only create or copy). Its `MIGRATE|applied|` lines, and the
    refusal or error line when one stopped it ("" when none)."""
    try:
        run = subprocess.run([sys.executable, str(MIGRATE), "--machine"], cwd=base, capture_output=True, text=True,
                             timeout=60)  # fmt: skip
    except (OSError, subprocess.SubprocessError) as e:
        return [], f"aos-skills-migrate.py did not run: {type(e).__name__}"
    lines = [ln for ln in run.stdout.splitlines() if ln.startswith("MIGRATE|") and ln != "MIGRATE|none"]
    refused = next((ln for ln in lines if ln.startswith(("MIGRATE|refused|", "MIGRATE|error|"))), "")
    if run.returncode != 0 and not refused:
        refused = f"aos-skills-migrate.py exit {run.returncode}"
    if refused.startswith("MIGRATE|"):
        _, verdict, mid, part, why = (refused.split("|", 4) + ["", "", ""])[:5]
        refused = f"{mid} {part} {verdict}: {why}"
    return lines, refused


def setup_lines(role: str, launched_by: str | None) -> tuple[list[str], bool]:
    """`MIGRATE|` lines, then `SETUP|` lines from `aos-setup.py check` (#90), and whether this session stops."""
    base = aos_models.here()
    if aos_env.checkout_root(base) is None:
        return [], False
    lines, refused = migrate_machine(base)
    try:
        setup, stop = aos_models.setup_lines(role, launched_by, base, refused)
    except Exception as e:  # noqa: BLE001 - the loader never crashes on a setup file: it says broken
        owner = not launched_by and role not in aos_models.NEVER_STOP
        setup = [f"SETUP|broken|{'stop' if owner else 'go'}|setup check failed: {type(e).__name__}"]
        stop = owner
    return lines + setup, stop


def tool_lines() -> list[str]:
    """The TOOLS lines (#117): the merged `tools` of config.json. A broken config.json gives the built-in ones."""
    try:
        policy = aos_models.read_json(aos_models.config_path(aos_models.here()))
    except aos_models.Bad:
        policy = None
    found = aos_models.tools(policy if isinstance(policy, dict) else None)
    if not found:
        return []
    return ["TOOLS|Run `<command> --help` once before the first use of a tool."] + [
        f"TOOL|{name}|{e['use']}|{e['run']}" for name, e in found.items()
    ]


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
    try:
        files = aos_protocol.required(args.role)
    except OSError as e:
        print(f"READ|error|{e}")
        return 2
    if files is None:
        print(f"READ|unknown-role|{args.role}")
        return 1
    setup, stop = setup_lines(args.role, args.launched_by)
    for line in setup:
        print(line)
    name = args.role.split(":")[-1].strip().lstrip("/")
    refused = name in aos_protocol.NEEDS_T3 and not t3
    if refused:
        print(f"ROLE|unsupported|{name}|needs t3")
    base = aos_protocol.PROTOCOL.resolve()
    try:
        sizes = [(base / f, len((base / f).read_text(encoding="utf-8"))) for f in files]
        text = aos_protocol.runbook(name, harness, t3, tools=tool_lines())
        tag = f"{harness}-t3" if t3 else harness
        path = write_runbook(text, f"{tag}-{name}-{text.rstrip().rsplit('|', 1)[1]}.md")
    except (OSError, LookupError) as e:
        print(f"READ|error|{e}")
        return 2
    for p, chars in [*sizes, (path, len(text))]:
        print(f"READ|{p}|tokens={chars // 4}")
    print(f"READ|done|files={len(sizes) + 1}")
    return 1 if refused or stop else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
