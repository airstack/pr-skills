#!/usr/bin/env -S uv run --script
"""known-red.py — may a red gate land as a known red (#63)? Reads a gate log and the known-red entries.

    known-red.py --log <file> --entry '<test file>::<test name>::<failure text>' [--entry ...]

While main is red for two independent causes, each fix PR's gate fails on the other cause. `pr-merge-land.sh
--known-red` names that failure, and this script decides whether the red is only that failure.

It reads failed tests in two formats, after it strips color codes and a leading `[tag] ` stream prefix:
  - pytest: the short summary lines `FAILED <file>::<name> - <text>`; the count from `N failed` and `N error(s)`
    on the final `===` line.
  - vitest: the ` FAIL  [|project| ]<file> > <describe> > … > <name>` lines in a `Failed Tests` block, with the
    next line as the text; the count from each `Tests  N failed` line.

An entry matches a failure when:
  - the file is the same, or one path ends with `/` and the other (a package-relative path);
  - the name is the same: the whole vitest ` > ` chain, or its last part;
  - the entry's text is a part of the failure's text (an error line holds numbers that change).

Exit 0 only when all of these are true:
  1. the log has a test summary with at least one failure;
  2. every failed test matches an entry;
  3. the summaries' failure count equals the number of failed tests read (each failed test is read once);
  4. no suite failed to load: no vitest `Failed Suites` block, and no pytest `ERROR` line without a test name.
Then it prints `KNOWN-RED|accepted|<entry>` for each entry that matched, `KNOWN-RED|not-seen|<entry>` for each one
that did not, and last `RESULT: OK — …`.

Exit 1: `KNOWN-RED|unmatched|<file>::<name>|<text>` for each failure no entry matches, and last `RESULT: REFUSED — …`.
Exit 2: bad usage, a bad entry, or a log that cannot be read: `RESULT: INSTRUMENT — …`.

Limit: a gate that is red for a reason that is not a test (a build or a lint step) prints no test summary. When a
known-red test also fails, the count check cannot see that other red. The merger reads the gate output.
"""

from __future__ import annotations

import argparse
import re
import sys

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
PREFIX = re.compile(r"^(\[[^\]\s]+\]) ?")
PYTEST_FAIL = re.compile(r"^FAILED (\S+?)::(.+?)(?: - (.*))?$")
PYTEST_ERROR = re.compile(r"^ERROR (\S+)")
PYTEST_FINAL = re.compile(r"^=+ .*\bin [0-9.]+s\b.*=+$")
VITEST_BLOCK = re.compile(r"Failed (Tests|Suites) \d+")
VITEST_FAIL = re.compile(r"^\s*FAIL\s+(?:\|[^|]+\|\s+)?(\S+) > (.+?)\s*$")
VITEST_COUNT = re.compile(r"^\s*Tests\s+(\d+) failed\b")


def streams(raw: list[str]) -> list[list[str]]:
    """The log's lines, split by their `[tag] ` prefix: parallel shards write into one log, so a failure's next
    line is read in its own stream. Lines with no tag form one stream."""
    out: dict[str, list[str]] = {}
    for line in raw:
        line = ANSI.sub("", line.rstrip("\r\n"))
        m = PREFIX.match(line)
        out.setdefault(m.group(1) if m else "", []).append(line[m.end() :] if m else line)
    return list(out.values())


def parse(lines: list[str], fails: dict[tuple[str, str], str]) -> tuple[int, bool, list[str]]:
    """One stream: adds its failed tests ((file, name) -> text) to `fails`. Returns the summaries' failure count,
    whether a summary was seen, and the reasons the red cannot be read as test failures only."""
    count, seen, bad = 0, False, []
    block = ""
    for i, line in enumerate(lines):
        if m := VITEST_BLOCK.search(line):
            block = m.group(1)
            if block == "Suites":
                bad.append("a vitest suite failed to load (a Failed Suites block)")
            continue
        if m := VITEST_COUNT.match(line):
            count += int(m.group(1))
            seen = True
            block = ""
            continue
        if line.lstrip().startswith("Tests ") and " passed" in line and "failed" not in line:
            seen = True
            continue
        if block == "Tests" and (m := VITEST_FAIL.match(line)):
            text = next((x.strip() for x in lines[i + 1 :] if x.strip()), "")
            fails.setdefault((m.group(1), m.group(2)), text)
            continue
        if m := PYTEST_FAIL.match(line):
            fails.setdefault((m.group(1), m.group(2)), m.group(3) or "")
            continue
        if m := PYTEST_ERROR.match(line):
            bad.append(f"a pytest error outside a test: {line.strip()}")
            continue
        if PYTEST_FINAL.match(line):
            seen = True
            for n, word in re.findall(r"(\d+) (failed|errors?)\b", line):
                count += int(n)
                if word.startswith("error"):
                    bad.append(f"pytest counted {n} error(s): {line.strip()}")
    return count, seen, bad


def same_file(a: str, b: str) -> bool:
    return a == b or a.endswith("/" + b) or b.endswith("/" + a)


def same_name(entry: str, name: str) -> bool:
    return entry == name or entry == name.split(" > ")[-1]


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--log", required=True)
    ap.add_argument("--entry", action="append", default=[])
    args = ap.parse_args(argv)
    entries = []
    for e in args.entry:
        parts = e.split("::")
        if len(parts) < 3 or not parts[0].strip() or not "::".join(parts[1:-1]).strip() or not parts[-1].strip():
            print(f"RESULT: INSTRUMENT — a known-red entry needs '<test file>::<test name>::<failure text>': {e}")
            return 2
        entries.append((e, parts[0].strip(), "::".join(parts[1:-1]).strip(), parts[-1].strip()))
    if not entries:
        print("RESULT: INSTRUMENT — no known-red entry")
        return 2
    try:
        with open(args.log, encoding="utf-8", errors="replace") as fh:
            raw = fh.readlines()
    except OSError as exc:
        print(f"RESULT: INSTRUMENT — cannot read the gate log: {exc}")
        return 2

    found: dict[tuple[str, str], str] = {}
    count, seen, bad = 0, False, []
    for stream in streams(raw):
        c, s, b = parse(stream, found)
        count, seen, bad = count + c, seen or s, bad + b
    fails = [(f, n, t) for (f, n), t in found.items()]
    matched: dict[str, bool] = {e[0]: False for e in entries}
    unmatched = []
    for f, n, t in fails:
        hit = next((e for e in entries if same_file(e[1], f) and same_name(e[2], n) and e[3] in t), None)
        if hit:
            matched[hit[0]] = True
        else:
            unmatched.append((f, n, t))
    for f, n, t in unmatched:
        print(f"KNOWN-RED|unmatched|{f}::{n}|{t.replace('|', '/')}")
    why = ""
    if bad:
        why = bad[0]
    elif not seen or count == 0:
        why = "the log has no test summary with a failure: the red is not a test failure this check can read"
    elif unmatched:
        why = f"{len(unmatched)} failed test(s) match no known-red entry"
    elif count != len(fails):
        why = f"the summaries count {count} failed test(s), and {len(fails)} were read"
    if why:
        print(f"RESULT: REFUSED — {why}")
        return 1
    for e, hit in matched.items():
        print(f"KNOWN-RED|{'accepted' if hit else 'not-seen'}|{e}")
    print(f"RESULT: OK — {len(fails)} failed test(s), each a known red")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
