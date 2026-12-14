#!/usr/bin/env python3
# read-files: read several files, line ranges or regex matches in ONE call (#117), so a seat spends one turn, not
# five. Standard library only. Output: per SPEC a header `==> <spec> (of <n> lines)`, then numbered lines in the
# harness Read tool's form (`<number, width 6><tab><line>`); `--` between regex groups. Output stays under a total
# cap (--max-chars, default 25000: under Claude Code's ~30k Bash output limit, so it never spills to a file); when
# it cuts, the last line is `TRUNCATED|<path>|next=<spec>` and names the next range to ask for. `--help` has more.
"""read-files — read several files, line ranges or regex matches in one call, with line numbers.

usage: read-files [-C N] [--max-chars N] [--] SPEC...

SPEC, parsed in this order:
  1. path:/regex/   each match, with -C N lines of context around it (default 3).
                    The SPEC ends with `/` and contains `:/`. The path is the text before the FIRST `:/`; the regex
                    runs from there to the final `/`. A `:` or `/` inside the regex needs no escape:
                      a.md:/foo:bar/   path a.md, regex foo:bar
                      a.md:/x:/y/      path a.md, regex x:/y
                    A path that itself contains `:/` cannot use this form.
  2. path:N-M       lines N to M.        path:N-   line N to the end.
  3. path           the whole file. Anything else is a path, so a path that contains `:` works.

Output:
  ==> a.md (of 120 lines)                    a whole file
  ==> b.md:200-240 (of 612 lines)            a range
  ==> c.py:/def main/ (2 matches, of 80 lines)
       1<TAB>first line                      numbered as the harness Read tool numbers them
  --                                         between regex groups that do not touch
  ==> d.md:700- (of 612 lines): past the end, nothing to print      not an error
  ERROR|e.md|no such file                    the other specs still print
  ERROR|f.png|binary file, refused
  TRUNCATED|b.md|next=b.md:241-              the cap was reached; ask for `next` in the next call
  TRUNCATED|b.md|next=b.md:241-|then=c.md d.md   specs not started yet, in order
A cut inside a regex SPEC: `next` is the rest of its current match group; ask for the later matches with a narrower
regex.
A line over 2000 characters is cut, as the Read tool cuts it.

Options:
  -C N            context lines around each regex match (default 3)
  --max-chars N   total output cap in characters (default 25000). A repo may set another in its `tools` entry.
  --              every argument after it is a SPEC

Examples:
  read-files src/a.ts:1-60 docs/b.md:/F-12/ src/c.ts
  read-files -C 1 scripts/x.py:/def (load|save)/
  read-files --max-chars 8000 CHANGELOG.md

Exit: 0 every spec printed (a cut at the cap counts as printed: follow `next`); 1 a spec failed (missing, binary,
bad regex); 2 usage.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

DEFAULT_CONTEXT = 3
DEFAULT_MAX = 25_000
LINE_MAX = 2000
RANGE = re.compile(r"^(?P<path>.+):(?P<a>\d+)-(?P<b>\d*)$")


class Usage(Exception):
    pass


class Cut(Exception):
    """The cap was reached: `next` is the spec to ask for next."""

    def __init__(self, next_spec: str):
        self.next_spec = next_spec


def parse_spec(spec: str) -> tuple[str, str, object]:
    """(path, kind, arg): kind "regex" (arg: the pattern text), "range" (arg: (first, last or None)) or "file"."""
    if spec.endswith("/") and ":/" in spec:
        path, _, rest = spec.partition(":/")
        if path and len(rest) >= 1:
            return path, "regex", rest[:-1]
    m = RANGE.match(spec)
    if m:
        a, b = int(m.group("a")), int(m.group("b")) if m.group("b") else None
        return m.group("path"), "range", (a, b)
    return spec, "file", None


def read_lines(path: str) -> list[str]:
    p = Path(path)
    if not p.is_file():
        raise FileNotFoundError("no such file" if not p.exists() else "not a file")
    data = p.read_bytes()
    if b"\0" in data[:8192]:
        raise ValueError("binary file, refused")
    return data.decode("utf-8", errors="replace").splitlines()


class Out:
    def __init__(self, cap: int):
        self.cap, self.used, self.parts = cap, 0, []

    def room(self, text: str) -> bool:
        return self.used + len(text) + 1 <= self.cap

    def put(self, text: str) -> None:
        self.parts.append(text)
        self.used += len(text) + 1


def numbered(n: int, line: str) -> str:
    if len(line) > LINE_MAX:
        line = line[:LINE_MAX] + " … [line cut]"
    return f"{n:>6}\t{line}"


def emit_lines(out: Out, path: str, lines: list[str], first: int, last: int) -> None:
    """Lines first..last (1-based). Raises Cut with the next range when the cap is reached."""
    for n in range(first, last + 1):
        text = numbered(n, lines[n - 1])
        if not out.room(text):
            raise Cut(f"{path}:{n}-" if last == len(lines) else f"{path}:{n}-{last}")
        out.put(text)


def groups(lines: list[str], rx: re.Pattern, context: int) -> list[tuple[int, int]]:
    """Match windows (1-based, inclusive), merged when they touch."""
    out: list[list[int]] = []
    for i, line in enumerate(lines, 1):
        if rx.search(line):
            a, b = max(1, i - context), min(len(lines), i + context)
            if out and a <= out[-1][1] + 1:
                out[-1][1] = max(out[-1][1], b)
            else:
                out.append([a, b])
    return [(a, b) for a, b in out]


def run_spec(out: Out, spec: str, context: int) -> bool:
    """Print one spec. False when it failed (an ERROR line)."""
    path, kind, arg = parse_spec(spec)
    try:
        lines = read_lines(path)
        rx = re.compile(arg) if kind == "regex" else None
    except FileNotFoundError as e:
        out.put(f"ERROR|{path}|{e}")
        return False
    except ValueError as e:
        out.put(f"ERROR|{path}|{e}")
        return False
    except re.error as e:
        out.put(f"ERROR|{path}|bad regex: {e}")
        return False
    total = len(lines)
    of = f"of {total} line{'' if total == 1 else 's'}"
    if kind == "file":
        head = f"==> {path} ({of})"
        spans = [(1, total)] if total else []
    elif kind == "range":
        a, last = arg
        spans = []
        if a < 1:
            out.put(f"ERROR|{path}|lines start at 1: {spec}")
            return False
        if last is not None and last < a:
            head = f"==> {spec} ({of}): empty range, nothing to print"
        elif a > total:
            head = f"==> {spec} ({of}): past the end, nothing to print"
        else:
            head = f"==> {spec} ({of})"
            spans = [(a, total if last is None else min(last, total))]
    else:
        spans = groups(lines, rx, context)
        hits = sum(1 for line in lines if rx.search(line))
        head = f"==> {spec} ({hits} match{'' if hits == 1 else 'es'}, {of})"
    if not out.room(head):
        raise Cut(spec)
    out.put(head)
    for i, (a, b) in enumerate(spans):
        if i:
            if not out.room("--"):
                raise Cut(f"{path}:{a}-{b}")
            out.put("--")
        emit_lines(out, path, lines, a, b)  # a cut in a regex SPEC names the rest of its current group
    return True


def parse_args(argv: list[str]) -> tuple[int, int, list[str]]:
    context, cap, specs = DEFAULT_CONTEXT, DEFAULT_MAX, []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            specs += argv[i + 1 :]
            break
        if a in ("-h", "--help"):
            raise Usage("help")
        if a in ("-C", "--max-chars") or a.startswith("--max-chars="):
            if "=" in a:
                name, val = a.split("=", 1)
            else:
                if i + 1 >= len(argv):
                    raise Usage(f"{a} needs a number")
                name, val = a, argv[i + 1]
                i += 1
            if not val.isdigit():
                raise Usage(f"{name} needs a number, got {val!r}")
            if name == "-C":
                context = int(val)
            else:
                cap = int(val)
                if cap < 200:
                    raise Usage("--max-chars must be at least 200")
        elif a.startswith("-") and len(a) > 1 and not specs:
            raise Usage(f"unknown option {a}")
        else:
            specs.append(a)
        i += 1
    if not specs:
        raise Usage("no SPEC")
    return context, cap, specs


def main(argv: list[str]) -> int:
    try:
        context, cap, specs = parse_args(argv)
    except Usage as e:
        if str(e) == "help":
            print(__doc__.strip())
            return 0
        print(f"read-files: {e}\nusage: read-files [-C N] [--max-chars N] [--] SPEC...  (--help for more)",
              file=sys.stderr)  # fmt: skip
        return 2
    out = Out(cap - 200)  # room for the TRUNCATED line
    ok = True
    for k, spec in enumerate(specs):
        try:
            ok = run_spec(out, spec, context) and ok
        except Cut as c:
            path = parse_spec(spec)[0]
            line = f"TRUNCATED|{path}|next={c.next_spec}"
            if specs[k + 1 :]:
                line += "|then=" + " ".join(specs[k + 1 :])
            out.parts.append(line)
            break
    sys.stdout.write("\n".join(out.parts) + ("\n" if out.parts else ""))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
