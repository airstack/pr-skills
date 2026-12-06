#!/usr/bin/env -S uv run --script
"""known-red.py — may a red gate land as a known red (#63)? Reads a gate log and the known-red entries.

    known-red.py --log <file> --entry '<test file>::<test name>::<failure text>' [--entry ...]

While main is red for two independent causes, each fix PR's gate fails on the other cause. `pr-merge-land.sh
--known-red` names that failure, and this script decides whether the red is only that failure.

It reads failed tests in two formats, after it strips color codes and a leading `[tag] ` stream prefix. Each
`[tag]` stream is read on its own: parallel shards write into one log.
  - pytest: a run starts at `test session starts`, or with `-q` at its first progress line (`..F`), and ends at
    its final line (`N failed, … in 0.1s`). Its failures are the short summary lines `FAILED <file>::<name> - <text>`. `rootdir:` gives the
    root of the file paths.
  - vitest: a run starts at ` RUN  v<version> <root>` and ends at its `Tests  …` line. Its failures are the
    ` FAIL  [|project| ]<file> > <describe> > … > <name>` lines in a `Failed Tests` block, with the next line as
    the text. A summary or FAIL line outside a run is a recap: it may only repeat what the runs read.

An entry matches a failure when all three are true:
  - the file is the path the log prints, or that path with folders in front (a repo-relative path for a
    package-relative one) that also end the failure's full path (root + path). A bare file name never matches;
  - the name is the same: the whole vitest ` > ` chain, or the whole pytest name after the file;
  - the entry's text (at least 10 characters) is a part of the failure's text: an error line holds numbers that
    change.

Exit 0 only when all of these are true:
  1. the summaries count at least one failure;
  2. every failed test matches an entry;
  3. each summary's count equals the failures read in its run, and the total equals the different failed tests;
  4. every run that started has its summary (a killed worker prints none); a `[tag]` stream with no run shows
     no error (a shard that died before its run); no `Killed`, `Terminated` or `Segmentation fault` line; and
     outside every run, no line where a runner word (shard, worker, job, process, step, gate, suite, command)
     comes before `timed out`, `aborted`, `cancelled` or `killed` (a runner names a shard it stopped). A vitest
     run may end at `No test files found, exiting with code 0`;
  5. no suite failed to load and nothing ran outside a test: no vitest `Failed Suites` block, `Unhandled Errors`
     block or `Errors  N error` line, and no pytest `ERROR` line or error count;
  6. a FAIL line or summary outside every run (a wrapper's recap) names only failures the runs read, and counts
     no more of them.
Then it prints `KNOWN-RED|accepted|<entry>` for each entry that matched, `KNOWN-RED|not-seen|<entry>` for each one
that did not, and last `RESULT: OK — …`.

Exit 1: `KNOWN-RED|unmatched|<file>::<name>|<text>` for each failure no entry matches, and last `RESULT: REFUSED — …`.
Exit 2: bad usage, a bad entry, or a log that cannot be read: `RESULT: INSTRUMENT — …`.

`pr-merge-land.sh` runs each gate on its own when `--known-red` is set, so a log holds one gate. Limit: inside one
gate, a step that is not a test (a build or lint step) and fails after the tests prints no test summary, so this
check cannot see it. Output of a test runner it does not parse (TAP `not ok`, go test, jest) is not seen either.
A tagged console line that says `error` or `failed` outside a run is read as a shard that died: it fails closed.
The merger reads the gate output.
"""

from __future__ import annotations

import argparse
import re
import sys

ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
PREFIX = re.compile(r"^(\[[^\]\s]+\]) ?")
MIN_TEXT = 10
PYTEST_START = re.compile(r"^=+ test session starts =+$")
PYTEST_ROOT = re.compile(r"^rootdir: ([^,\s]+)")
PYTEST_FAIL = re.compile(r"^FAILED (\S+?)::(.+?)(?: - (.*))?$")
PYTEST_ERROR = re.compile(r"^ERROR (\S+)")
# The final line, with or without `-q`: `=== 1 failed, 3 passed in 0.12s ===` or `1 failed, 3 passed in 0.12s`.
PYTEST_FINAL = re.compile(r"^=*\s*\d+ (failed|passed|errors?|skipped|xfailed|xpassed|deselected)\b.*\bin [0-9.]+s\b")
VITEST_START = re.compile(r"^\s*RUN\s+v\d\S*\s+(\S+)")
VITEST_BLOCK = re.compile(r"Failed (Tests|Suites) \d+")
VITEST_FAIL = re.compile(r"^\s*FAIL\s+(?:\|[^|]+\|\s+)?(\S+) > (.+?)\s*$")
VITEST_FILES = re.compile(r"^\s*Test Files\s+")
VITEST_TESTS = re.compile(r"^\s*Tests\s+(?:(\d+) failed\b)?")
# pytest -q prints no start line: its first progress line (`..F`) starts the run.
PYTEST_PROGRESS = re.compile(r"^[.FEsxX]+(\s+\[\s*\d+%\])?$")
KILLED = re.compile(r"^\s*(Killed|Terminated|Segmentation fault)\b")
# A tagged stream with no run is console output (`[svc] warn …`), unless it shows an error: a shard that died.
ERRORISH = re.compile(
    r"\b(error|fail(ed|ure)?|killed|crash(ed)?|exited|timed out|time ?out|aborted|cancell?ed)\b", re.I
)
# A run that never ended is often named only by its runner, outside every run: `shard s2 timed out after 1800s`.
# A runner word must come first: a recap repeats a test's own `Error: Test timed out in 5000ms.`
STOPPED = re.compile(
    r"\b(shard|worker|job|process|step|gate|suite|command)\b[^.]*\b(timed out|aborted|cancell?ed|killed)\b", re.I
)
# vitest with a filter that matches no file prints this in place of a summary.
VITEST_NONE = re.compile(r"No test files found, exiting with code (\d+)")
VITEST_UNHANDLED = re.compile(
    r"⎯\s*Unhandled Errors?\s*⎯|Vitest caught \d+ unhandled errors?|^\s*Errors\s+\d+ errors?\b"
)


def streams(raw: list[str]) -> dict[str, list[str]]:
    """The log's lines, split by their `[tag] ` prefix: parallel shards write into one log, so a failure's next
    line is read in its own stream. Lines with no tag form the stream `""`."""
    out: dict[str, list[str]] = {}
    for line in raw:
        line = ANSI.sub("", line.rstrip("\r\n"))
        m = PREFIX.match(line)
        out.setdefault(m.group(1) if m else "", []).append(line[m.end() :] if m else line)
    return out


def parse(
    tag: str, lines: list[str], fails: dict[tuple[str, str], tuple[str, str]], recap: list[tuple[str, str, str]]
) -> tuple[int, list[str]]:
    """One stream. Adds its failed tests ((full path, name) -> (path as printed, text)) to `fails`. Returns the failures its
    summaries count, and the reasons the red cannot be read as known test failures only.

    Each test run is read from its start (vitest `RUN v…`, pytest `test session starts`) to its summary. A run
    whose summary never comes (a killed worker), a summary whose count differs from the failures read in its run,
    or a tagged stream with no run that shows an error (a shard that died before its run) is a reason. A FAIL
    line or a vitest summary outside a run (a wrapper's recap) goes to `recap`: ("fail", path, name) or
    ("count", n, where), checked against the runs once every stream is read."""
    count, bad = 0, []
    where = f"stream {tag}" if tag else "the untagged output"
    root, open_run, run_fails, summaries, block, has_run = "", "", 0, 0, "", False

    def close(n: int) -> None:
        nonlocal count, open_run, run_fails, summaries, block
        if n != run_fails:
            bad.append(f"{where}: a summary counts {n} failed test(s), and {run_fails} were read in its run")
        count += n
        open_run, run_fails, block = "", 0, ""
        summaries += 1

    def full(path: str) -> str:
        return f"{root.rstrip('/')}/{path}" if root and not path.startswith("/") else path

    for i, line in enumerate(lines):
        if KILLED.match(line):
            bad.append(f"{where}: a process was killed: {line.strip()}")
            continue
        if VITEST_UNHANDLED.search(line):
            bad.append(f"{where}: vitest reports an unhandled error: {line.strip()}")
            continue
        start = VITEST_START.match(line)
        if start or PYTEST_START.match(line):
            if open_run:
                bad.append(f"{where}: a test run ended with no summary")
            open_run, run_fails, block, has_run = ("vitest" if start else "pytest"), 0, "", True
            root = start.group(1) if start else root
            continue
        if not open_run and STOPPED.search(line) and not VITEST_FAIL.match(line) and not PYTEST_FAIL.match(line):
            bad.append(f"{where}: a run was stopped: {line.strip()}")
            continue
        if (m := VITEST_NONE.search(line)) and open_run == "vitest":
            if m.group(1) != "0":
                bad.append(f"{where}: a vitest run found no test files and exited {m.group(1)}")
            close(0)
            continue
        if PYTEST_PROGRESS.match(line):
            if not open_run:
                open_run, run_fails, block, has_run = "pytest", 0, "", True
            continue
        if m := PYTEST_ROOT.match(line):
            root = m.group(1)
            continue
        if m := VITEST_BLOCK.search(line):
            block = m.group(1)
            if block == "Suites":
                bad.append(f"{where}: a vitest suite failed to load (a Failed Suites block)")
            continue
        if VITEST_FILES.match(line):
            continue
        # A vitest summary or FAIL line counts only inside a run. Outside one it is a recap: it may only repeat
        # what the runs read.
        if m := VITEST_TESTS.match(line):
            if open_run == "vitest" and (" passed" in line or m.group(1)):
                close(int(m.group(1) or 0))
            elif open_run != "vitest" and (k := re.search(r"(\d+) failed\b", line)) and int(k.group(1)):
                recap.append(("count", k.group(1), where))
            continue
        if open_run != "vitest" and (m := VITEST_FAIL.match(line)):
            recap.append(("fail", m.group(1), m.group(2)))
            continue
        if open_run == "vitest" and block == "Tests" and (m := VITEST_FAIL.match(line)):
            text = next((x.strip() for x in lines[i + 1 :] if x.strip()), "")
            fails.setdefault((full(m.group(1)), m.group(2)), (m.group(1), text))
            run_fails += 1
            continue
        if m := PYTEST_FAIL.match(line):
            fails.setdefault((full(m.group(1)), m.group(2)), (m.group(1), m.group(3) or ""))
            run_fails += 1
            continue
        if PYTEST_ERROR.match(line):
            bad.append(f"{where}: a pytest error outside a test: {line.strip()}")
            continue
        if open_run != "vitest" and PYTEST_FINAL.match(line):
            n = 0
            for k, word in re.findall(r"(\d+) (failed|errors?)\b", line):
                n += int(k)
                if word.startswith("error"):
                    bad.append(f"{where}: pytest counted {k} error(s): {line.strip()}")
            close(n)
    if open_run:
        bad.append(f"{where}: a test run ended with no summary")
    if tag and not summaries and not has_run and any(ERRORISH.search(x) for x in lines):
        bad.append(f"{where}: an error and no test run (a shard that stopped before its run)")
    elif tag and not summaries and has_run and not open_run:
        bad.append(f"{where}: no test summary")
    return count, bad


def same_file(entry: str, rel: str, full: str) -> bool:
    """The entry names the failed test's file: the path the log prints, or that path with folders in front (a
    repo-relative path for a package-relative one) that also end the full path (root + path). A bare file name,
    or the path of another package, is another file."""
    return entry == rel or (entry.endswith("/" + rel) and (entry == full or full.endswith("/" + entry)))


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
        if len(parts[-1].strip()) < MIN_TEXT:
            print(f"RESULT: INSTRUMENT — a known-red failure text needs at least {MIN_TEXT} characters: {e}")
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

    found: dict[tuple[str, str], tuple[str, str]] = {}
    count, bad = 0, []
    recap: list[tuple[str, str, str]] = []
    for tag, stream in streams(raw).items():
        c, b = parse(tag, stream, found, recap)
        count, bad = count + c, bad + b
    fails = [(rel, full, n, t) for (full, n), (rel, t) in found.items()]
    for kind, a, b in recap:
        if kind == "fail" and not any(n == b and (r == a or f.endswith("/" + a)) for r, f, n, _ in fails):
            bad.append(f"a failure outside every run was never read in one: {a} > {b}")
        if kind == "count" and int(a) > len(fails):
            bad.append(f"{b}: a summary outside every run counts {a} failed test(s), and {len(fails)} were read")
    matched: dict[str, bool] = {e[0]: False for e in entries}
    unmatched = []
    for rel, f, n, t in fails:
        hit = next((e for e in entries if same_file(e[1], rel, f) and e[2] == n and e[3] in t), None)
        if hit:
            matched[hit[0]] = True
        else:
            unmatched.append((f, n, t))
    for f, n, t in unmatched:
        print(f"KNOWN-RED|unmatched|{f}::{n}|{t.replace('|', '/')}")
    why = ""
    if bad:
        why = bad[0]
    elif count == 0:
        why = "the log has no test summary with a failure: the red is not a test failure this check can read"
    elif unmatched:
        why = f"{len(unmatched)} failed test(s) match no known-red entry"
    elif count != len(fails):
        why = f"the summaries count {count} failed test(s), and {len(fails)} different ones were read"
    if why:
        print(f"RESULT: REFUSED — {why}")
        return 1
    for e, hit in matched.items():
        print(f"KNOWN-RED|{'accepted' if hit else 'not-seen'}|{e}")
    print(f"RESULT: OK — {len(fails)} failed test(s), each a known red")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
