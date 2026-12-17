"""test-broker-usage.py — an `AOS_TEST_USAGE_CMD` adapter for test-broker (#93, #110).

    test-broker-usage.py [--runs] [--format aos-test-usage] --days <n> --repo <owner/repo>

Set it in `.aos-pr-skills/config/pr-skills.env`:

    AOS_TEST_USAGE_CMD=".aos-pr-skills/aos --operator events session test-broker-usage -- --runs"

It runs `test-broker usage --runs --json --days <n> --repo <owner/repo>`, checks that the reply is one JSON object,
and prints it as is: test-broker's own schema, `test-broker-usage/2` (airstack/test-broker#60). This script maps no field (#110).

`--runs` is accepted: the runs are always listed. `--format aos-test-usage` is accepted and ignored, so a
`AOS_TEST_USAGE_CMD` line written for the #93 adapter keeps working. Another `--format` value is a bad argument.

Exit 0 with the JSON on stdout. Exit 1 with one line on stderr when test-broker is not on the PATH, its call fails,
or it prints no JSON object; the digest then prints "No data: …". Exit 2 on a bad argument.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys

FORMAT = "aos-test-usage"


def fail(msg: str) -> int:
    print(f"test-broker-usage.py: {msg}", file=sys.stderr)
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="test-broker-usage.py", description=__doc__.splitlines()[0]
    )
    ap.add_argument("--days", required=True, type=int)
    ap.add_argument("--repo", required=True)
    ap.add_argument(
        "--runs", action="store_true", help="accepted: the runs are always listed"
    )
    ap.add_argument(
        "--format",
        choices=[FORMAT],
        help="accepted and ignored: the output is test-broker's own",
    )
    a = ap.parse_args()
    if not shutil.which("test-broker"):
        return fail("test-broker is not on the PATH")
    argv = [
        "test-broker",
        "usage",
        "--runs",
        "--json",
        "--days",
        str(a.days),
        "--repo",
        a.repo,
    ]
    try:
        out = subprocess.run(
            argv, check=False, capture_output=True, text=True, timeout=110
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return fail(f"test-broker usage did not finish: {type(exc).__name__}")
    if out.returncode != 0:
        return fail(
            f"test-broker usage exited {out.returncode}: {(out.stderr or out.stdout).strip()[:120]}"
        )
    try:
        data = json.loads(out.stdout)
    except ValueError:
        return fail("test-broker usage printed no JSON")
    if not isinstance(data, dict):
        return fail("test-broker usage printed JSON that is not an object")
    print(json.dumps(data))
    return 0


if __name__ == "__main__":
    sys.exit(main())
