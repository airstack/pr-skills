#!/usr/bin/env python3
"""aos-setup.py — is this repo and machine set up for model picks? (#90)

    aos-setup.py check [--role <role skill>] [--launched-by <role>]

No MCP. The loader (`aos-read-protocol.py`) runs the same check in-process. One line per true state, a stop state
first:
  SETUP|ok
  SETUP|missing-machine|stop|run /pr-setup-machine       config.json exists, config.local.json does not
  SETUP|broken|stop|<what>                               a file does not parse, its schema is newer than this tool,
                                                         or a machine migration refused
  SETUP|<stop state>|go|launched by <role>               the same, in a seat another role started: it goes on
  SETUP|missing-policy|note|run /pr-setup ...            no config.json: the built-in policy
  SETUP|policy-changed|note|roles=<a,b>: ...             a role's entry differs from config.local.json's roleHashes
  SETUP|stale|note|<why>: run /pr-setup-machine          discovery older than AOS_MACHINE_STALE_DAYS (14), an older
                                                         schema, or pr-skills newer than the file
  SETUP|degraded|note|<instance>/<model> <class> until <time>   mark-failed, or a disabled instance in use
  SETUP|unknown-model|note|<models>: ...                 config.json names a model in no catalog and on no instance
  SETUP|compaction|note|<role>: <what>: fix config.json  a `compaction` value that does not parse, or a compact point
                                                         at or above a role model's catalog `contextWindow` (#115)
  SETUP|tools|note|<tool>: no file <path>: ...           a repo `tools` entry whose `run` names no file (#117)
A stop state stops only a session the owner started: no `--launched-by`, and not a setup skill.
Exit 0: go on. 1: stop (tell the owner what the line says). 2: usage.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aos_models  # noqa: E402


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="aos-setup.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check")
    p.add_argument("--role", default="")
    p.add_argument("--launched-by", default=None)
    a = ap.parse_args(argv)
    lines, stop = aos_models.setup_lines(a.role, a.launched_by)
    for line in lines:
        print(line)
    return 1 if stop else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
