"""Match complete pytest and Vitest runs against known failures. Advisory only."""

# Adapted from airstack/pr-skills v0.8.5, skills/pr-protocol/scripts/known-red.py.
# MIT License
#
# Copyright (c) 2026 airstack
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.

import re
from collections import Counter

LIMIT = 8 * 1024 * 1024
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
PREFIX = re.compile(r"^(\[[^\]\s]+\]) ?")
PART = re.compile(r"^GATE-PART\|([^|\s]+)\|(pass|fail|not-run)\s*$")
PLAN = re.compile(r"^GATE-PARTS\|([^|\s]+)\s*$")
MIN_TEXT = 10
PYTEST_START = re.compile(r"^=+ test session starts =+$")
PYTEST_ROOT = re.compile(r"^rootdir: ([^,\s]+)")
PYTEST_FAIL = re.compile(r"^FAILED (\S+?)::(.+?)(?: - (.*))?$")
PYTEST_ERROR = re.compile(r"^ERROR (\S+)")
# The final line, with or without `-q`: `=== 1 failed, 3 passed in 0.12s ===` or `1 failed, 3 passed in 0.12s`.
PYTEST_FINAL = re.compile(
    r"^=*\s*\d+ (failed|passed|errors?|skipped|xfailed|xpassed|deselected)\b.*\bin [0-9.]+s\b"
)
# pytest -q prints no start line: its first progress line (`..F`) starts the run.
PYTEST_PROGRESS = re.compile(r"^[.FEsxX]+(\s+\[\s*\d+%\])?$")
VITEST_START = re.compile(r"^\s*RUN\s+v\d\S*\s+(\S+)")
VITEST_BLOCK = re.compile(r"Failed (Tests|Suites) \d+")
VITEST_FAIL = re.compile(r"^\s*FAIL\s+(?:\|[^|]+\|\s+)?(\S+) > (.+?)\s*$")
VITEST_FILES = re.compile(r"^\s*Test Files\s+")
VITEST_TESTS = re.compile(r"^\s*Tests\s+(?:(\d+) failed\b)?")
# vitest with a filter that matches no file prints this in place of a summary.
VITEST_NONE = re.compile(r"No test files found, exiting with code (\d+)")
VITEST_UNHANDLED = re.compile(
    r"⎯\s*Unhandled Errors?\s*⎯|Vitest caught \d+ unhandled errors?|^\s*Errors\s+\d+ errors?\b"
)
KILLED = re.compile(r"^\s*(Killed|Terminated|Segmentation fault)\b")


def streams(raw: list[str]) -> dict[str, tuple[list[str], list[int]]]:
    """The log's lines by their `[name] ` prefix, the prefix taken off, each with its line number in the log.
    Untagged lines are the stream `""`."""
    out: dict[str, tuple[list[str], list[int]]] = {}
    for n, line in enumerate(raw):
        line = ANSI.sub("", line.rstrip("\r\n"))
        m = PREFIX.match(line)
        lines, nums = out.setdefault(m.group(1)[1:-1] if m else "", ([], []))
        lines.append(line[m.end() :] if m else line)
        nums.append(n)
    return out


def parse(
    name: str,
    lines: list[str],
    nums: list[int],
    fails: dict[tuple[str, str], tuple[str, str]],
    recap: list[tuple[str, str, str]],
) -> tuple[int, list[str], bool, int]:
    """One stream. Adds its failed tests ((full path, name) -> (path as printed, text)) to `fails`, and the FAIL
    lines and counts outside every run to `recap`. Returns the failures its runs' summaries count, the reasons
    the red cannot be read as known test failures only, whether it holds a test run, and the log line number of
    its last line inside a run (-1: none)."""
    count, bad = 0, []
    where = f"part [{name}]" if name else "the untagged output"
    root, open_run, run_fails, block = "", "", 0, ""
    has_run, last_in_run, cur = False, -1, -1

    def close(n: int) -> None:
        nonlocal count, open_run, run_fails, block, last_in_run
        last_in_run = cur
        if n != run_fails:
            bad.append(
                f"{where}: a summary counts {n} failed test(s), and {run_fails} were read in its run"
            )
        count += n
        open_run, run_fails, block = "", 0, ""

    def full(path: str) -> str:
        return (
            f"{root.rstrip('/')}/{path}" if root and not path.startswith("/") else path
        )

    group_end = -1
    for i, line in enumerate(lines):
        cur = nums[i]
        if open_run:
            last_in_run = cur
        if KILLED.match(line):
            bad.append(f"{where}: a process was killed")
            continue
        if VITEST_UNHANDLED.search(line):
            bad.append(f"{where}: vitest reports an unhandled error")
            continue
        start = VITEST_START.match(line)
        if start or PYTEST_START.match(line):
            if open_run:
                bad.append(f"{where}: a test run ended with no summary")
            open_run, run_fails, block = ("vitest" if start else "pytest"), 0, ""
            root = start.group(1) if start else root
            has_run, last_in_run = True, cur
            continue
        if (m := VITEST_NONE.search(line)) and open_run == "vitest":
            if m.group(1) != "0":
                bad.append(
                    f"{where}: a vitest run found no test files and exited {m.group(1)}"
                )
            close(0)
            continue
        if PYTEST_PROGRESS.match(line):
            if not open_run:
                open_run, run_fails, block = "pytest", 0, ""
                has_run, last_in_run = True, cur
            continue
        if m := PYTEST_ROOT.match(line):
            root = m.group(1)
            continue
        if m := VITEST_BLOCK.search(line):
            block = m.group(1)
            if block == "Suites":
                bad.append(
                    f"{where}: a vitest suite failed to load (a Failed Suites block)"
                )
            continue
        if VITEST_FILES.match(line):
            continue
        # A vitest summary or FAIL line counts only inside a run. Outside one it is a recap: it may only repeat
        # what the runs read.
        if m := VITEST_TESTS.match(line):
            if open_run == "vitest" and (" passed" in line or m.group(1)):
                close(int(m.group(1) or 0))
            elif (
                open_run != "vitest"
                and (k := re.search(r"(\d+) failed\b", line))
                and int(k.group(1))
            ):
                recap.append(("count", k.group(1), where))
            continue
        if open_run != "vitest" and (m := VITEST_FAIL.match(line)):
            recap.append(("fail", m.group(1), m.group(2)))
            continue
        if open_run == "vitest" and block == "Tests" and (m := VITEST_FAIL.match(line)):
            # Grouped: tests that fail with the same error share the one error line after their FAIL lines.
            if i >= group_end:
                group_end = i + 1
                while group_end < len(lines) and (
                    not lines[group_end].strip() or VITEST_FAIL.match(lines[group_end])
                ):
                    group_end += 1
            text = lines[group_end].strip() if group_end < len(lines) else ""
            fails.setdefault((full(m.group(1)), m.group(2)), (m.group(1), text))
            run_fails += 1
            continue
        if m := PYTEST_FAIL.match(line):
            if not open_run:
                open_run, has_run, last_in_run = "pytest", True, cur
            fails.setdefault(
                (full(m.group(1)), m.group(2)), (m.group(1), m.group(3) or "")
            )
            run_fails += 1
            continue
        if PYTEST_ERROR.match(line):
            bad.append(f"{where}: a pytest error outside a test")
            continue
        if open_run != "vitest" and PYTEST_FINAL.match(line):
            n = 0
            for k, word in re.findall(r"(\d+) (failed|errors?)\b", line):
                n += int(k)
                if word.startswith("error"):
                    bad.append(f"{where}: pytest counted {k} error(s)")
            close(n)
    if open_run:
        bad.append(f"{where}: a test run ended with no summary")
    return count, bad, has_run, last_in_run


def parts_check(
    plans: list[str],
    parts: list[tuple[str, str]],
    early: int,
    counts: dict[str, int],
    runs: set[str],
) -> list[str]:
    """The runner's GATE-PARTS plan and GATE-PART lines against the streams (#68). Each planned part needs one
    result line, and no other part may have one. A stream with a test run must be a planned part, so a bridge
    that drops a dead part's line is caught. A part that did not run, or a failed part with no failed test read
    in its stream, is a red this check cannot read as a known red."""
    if early and not parts:
        return [
            f"{early} GATE-PART line(s) came before the end of the parts' output: print them after every part"
        ]
    if len(plans) != 1:
        return [
            f"the gate runner printed {len(plans)} GATE-PARTS line(s) after the parts' output: a known red needs one"
        ]
    if not parts:
        return [
            "the gate runner printed no GATE-PART line: a known red needs one per part"
        ]
    plan = plans[0].split(",")
    bad = []
    if len(plan) != len(set(plan)) or "" in plan:
        return ["duplicate or empty part in the gate plan"]
    named = Counter(n for n, _ in parts)
    for n in sorted(set(plan)):
        if named[n] != 1:
            bad.append(
                f"part {n} is planned, and the gate printed {named[n]} GATE-PART line(s) for it"
            )
    for n in sorted(set(named) - set(plan)):
        bad.append(f"part {n} has a GATE-PART line, and GATE-PARTS does not plan it")
    planned = set(plan)
    for key in sorted(runs):
        if (key or "-") not in planned:
            bad.append(
                f"the output of part {key or '-'} holds a test run, and GATE-PARTS does not plan it"
            )
    for name, state in parts:
        key = "" if name == "-" else name
        if state == "pass" and counts.get(key):
            bad.append(f"part {name} passed despite a failing test")
        if state == "not-run":
            bad.append(f"part {name} did not run")
        elif state == "fail" and key not in counts:
            bad.append(f"part {name} failed, and the log has no lines of it")
        elif state == "fail" and counts[key] == 0:
            bad.append(f"part {name} failed, and no failed test was read in it")
    return bad


def same_file(entry: str, rel: str, full: str) -> bool:
    """The entry names the failed test's file: the path the log prints, or that path with folders in front (a
    repo-relative path for a package-relative one) that also end the full path (root + path). A bare file name,
    or the path of another package, is another file."""
    return entry == rel or (
        entry.endswith("/" + rel) and (entry == full or full.endswith("/" + entry))
    )


def inspect(log: bytes, specifications: tuple[str, ...]) -> dict:
    """Return entry positions, never raw failure messages or the full log."""
    if len(log) > LIMIT or log.count(b"\n") + int(not log.endswith(b"\n")) > 100_000:
        raise ValueError("Expected one log of at most 8 MiB and 100,000 lines.")
    if not 1 <= len(specifications) <= 256:
        raise ValueError("Supply between one and 256 known-red entries.")
    entries = []
    for index, e in enumerate(specifications, 1):
        parts = e.split("::")
        file, name, text = (
            parts[0].strip(),
            "::".join(parts[1:-1]).strip(),
            parts[-1].strip(),
        )
        if not file or not name or len(text) < MIN_TEXT or len(e) > 4096:
            raise ValueError(
                f"Entry {index} needs FILE::TEST::TEXT with at least ten characters of failure text."
            )
        entries.append((index, file, name, text))
    raw = log.decode("utf-8").split("\n")
    found: dict[tuple[str, str], tuple[str, str]] = {}
    count, bad, counts = 0, [], {}
    recap: list[tuple[str, str, str]] = []
    by_name = streams(raw)
    runs: set[str] = set()
    end = -1  # the log line number of the last line of any part's output
    for name, (stream, nums) in by_name.items():
        c, b, has_run, last_in_run = parse(name, stream, nums, found, recap)
        counts[name] = c
        count, bad = count + c, bad + b
        if has_run:
            runs.add(name)
        end = max(end, nums[-1] if name else last_in_run)
    # The plan and result lines are the runner's own (#68, F2). Only untagged ones after the end of every part's
    # output count: a test's output, tagged or inside a run, cannot speak for a part.
    lines, nums = by_name.get("", ([], []))
    late = [x for x, n in zip(lines, nums) if n > end]
    plans = [m.group(1) for x in late if (m := PLAN.match(x))]
    parts = [(m.group(1), m.group(2)) for x in late if (m := PART.match(x))]
    early = sum(1 for x, n in zip(lines, nums) if n <= end and PART.match(x))
    bad = bad + parts_check(plans, parts, early, counts, runs)
    fails = [(rel, full, n, t) for (full, n), (rel, t) in found.items()]
    if len(fails) > 4096 or len(recap) > 4096:
        raise ValueError("Too many failures or summary lines.")
    for kind, a, b in recap:
        if kind == "fail" and not any(
            n == b and (r == a or f.endswith("/" + a)) for r, f, n, _ in fails
        ):
            bad.append(f"a failure outside every run was never read in one: {a} > {b}")
        if kind == "count" and int(a) > len(fails):
            bad.append(
                f"{b}: a summary outside every run counts {a} failed test(s), and {len(fails)} were read"
            )
    matched: dict[int, bool] = {e[0]: False for e in entries}
    unmatched = []
    for rel, f, n, t in fails:
        hit = next(
            (e for e in entries if same_file(e[1], rel, f) and e[2] == n and e[3] in t),
            None,
        )
        if hit:
            matched[hit[0]] = True
        else:
            unmatched.append((f, n, t))
    why = ""
    if bad:
        why = bad[0]
    elif count == 0:
        why = "the log has no test summary with a failure: the red is not a test failure this check can read"
    elif unmatched:
        why = f"{len(unmatched)} failed test(s) match no known-red entry"
    elif count != len(fails):
        why = f"the summaries count {count} failed test(s), and {len(fails)} different ones were read"

    return {
        "ok": not why,
        "reason": why or None,
        "failures": len(fails),
        "matched": [i for i, seen in matched.items() if seen],
        "not_seen": [i for i, seen in matched.items() if not seen],
        "unmatched": [{"file": file, "test": test} for file, test, _ in unmatched],
    }
