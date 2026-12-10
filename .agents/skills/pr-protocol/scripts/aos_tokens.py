"""aos_tokens.py — doc tokens `{{AOS_DOC_<NAME>}}` in the skills' Markdown, and their rendering (#87).

The skills cite a repo doc with a token that is its env key: `{{AOS_DOC_<NAME>}}, "Which command"`. The repo sets
the key in the fleet env file (aos_env.py says which one); this module reads no file of its own.
aos-skills-update.py renders each token when it installs or updates the skills, so an agent reads a real path and
does no lookup.

  value      the key's value in the env file; unset: `.aos-pr-skills/policy/<x>.md`, where `<x>` is the key's
             suffix in lower case with dashes. `AOS_DOC_AGENTS` defaults to `AGENTS.md`.
  rendered   `` `path` `` for a file, `` `path`, "Section" `` for a `path#Section` value. The token never sits in
             backticks: the renderer writes them.
  file key   the skills follow it with a literal section name, so its value must be a file (no `#Section`).
  section key  the skills never follow it with a section, so its value may name one.

Only Markdown files are rendered (`*.md`). Scripts read the env file at run time.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path

PREFIX = "AOS_DOC_"
TOKEN = re.compile(r"\{\{(AOS_DOC_[A-Z_]+)\}\}")
OPEN = "{{AOS_DOC_"
POLICY = ".aos-pr-skills/policy"

# The token list (spec part 2). `file`: the skills name a section after it. `section`: the value may name one.
# The literal each key replaced is what migration 0002-doc-tokens pins when it exists.
KEYS: dict[str, tuple[str, str]] = {
    "AOS_DOC_TESTING": ("file", "docs/agents/testing.md"),
    "AOS_DOC_ISSUE_TRACKER": ("file", "docs/agents/issue-tracker.md"),
    "AOS_DOC_PR_IMPROVE": ("file", "docs/agents/pr-improve.md"),
    "AOS_DOC_PR_ISSUES": ("file", "docs/agents/pr-issues.md"),
    "AOS_DOC_PR_MERGE": ("file", "docs/agents/pr-merge.md"),
    "AOS_DOC_PR_REVIEW": ("file", "docs/agents/pr-review.md"),
    "AOS_DOC_PR_SEATS": ("file", "docs/agents/pr-seats.md"),
    "AOS_DOC_PR_SECURITY": ("file", "docs/agents/pr-security.md"),
    "AOS_DOC_DOMAIN": ("file", "docs/agents/domain.md"),
    "AOS_DOC_AGENTS": ("file", "AGENTS.md"),
    "AOS_DOC_DEVELOPMENT": ("file", "docs/DEVELOPMENT.md"),
    "AOS_DOC_WORKTREES": ("section", "docs/DEVELOPMENT.md#Worktrees"),
    "AOS_DOC_TREES": ("section", "docs/DEVELOPMENT.md#Trees"),
    "AOS_DOC_REVIEW_FOCUS": ("section", "docs/DEVELOPMENT.md#Review focus"),
    "AOS_DOC_VERSIONS": ("section", "docs/DEVELOPMENT.md#Versions"),
    "AOS_DOC_DOCS_ONLY_PRS": ("section", "docs/DEVELOPMENT.md#Docs-only PRs"),
}


def default(key: str) -> str:
    """The value of a key that the env file does not set."""
    if key == "AOS_DOC_AGENTS":
        return "AGENTS.md"
    return f"{POLICY}/{key[len(PREFIX) :].lower().replace('_', '-')}.md"


def value(key: str, cfg: dict[str, str]) -> str:
    return cfg.get(key) or default(key)


def keys_in(text: str) -> set[str]:
    return set(TOKEN.findall(text))


def values(keys: set[str] | list[str], cfg: dict[str, str]) -> dict[str, str]:
    """{key: value} for each key, from the env file or the default rule. A key added upstream never stops a render."""
    return {k: value(k, cfg) for k in sorted(keys)}


def lookup(key: str, vals: dict[str, str], cfg: dict[str, str] | None = None) -> str:
    """The value a render uses: `vals`, else the env file `cfg`, else the default rule."""
    return vals.get(key) or value(key, cfg or {})


def split(val: str) -> tuple[str, str | None]:
    """`path#Section` -> (path, Section); `path` -> (path, None)."""
    path, sep, section = val.partition("#")
    return path, (section if sep else None)


def shown(val: str) -> str:
    """What a token renders to."""
    path, section = split(val)
    return f'`{path}`, "{section}"' if section is not None else f"`{path}`"


def is_rendered(path: str) -> bool:
    """Only Markdown is rendered."""
    return path.endswith(".md")


def render(text: str, vals: dict[str, str], cfg: dict[str, str] | None = None) -> str:
    """Every token in `text`, rendered with `vals`; a key not in `vals` from `cfg` or by the default rule."""
    return TOKEN.sub(lambda m: shown(lookup(m.group(1), vals, cfg)), text)


def render_bytes(path: str, data: bytes, vals: dict[str, str], cfg: dict[str, str] | None = None) -> bytes:
    """`data` rendered when `path` is Markdown and holds a token; else `data` as it is."""
    if not is_rendered(path) or OPEN.encode() not in data:
        return data
    return render(data.decode("utf-8"), vals, cfg).encode("utf-8")


def keys_in_bytes(path: str, data: bytes) -> set[str]:
    if not is_rendered(path) or OPEN.encode() not in data:
        return set()
    return keys_in(data.decode("utf-8", errors="replace"))


MARKER = re.compile(r"^(<{7}|>{7})(?: |$)")


def markers(text: str) -> list[int]:
    """The 1-based numbers of the lines that open or close a merge conflict (`<<<<<<< `, `>>>>>>> `)."""
    return [n for n, ln in enumerate(text.splitlines(), 1) if MARKER.match(ln)]


def unrendered(text: str) -> list[int]:
    """The 1-based numbers of the lines that still hold a token."""
    return [n for n, ln in enumerate(text.splitlines(), 1) if TOKEN.search(ln)]


def refusals(vals: dict[str, str]) -> list[str]:
    """`TOKEN|refused|` lines: a section value on a file key, or a value a render would break."""
    bad = []
    for key, val in sorted(vals.items()):
        kind = KEYS.get(key, ("section", ""))[0]
        if kind == "file" and "#" in val:
            bad.append(f"TOKEN|refused|{key}|{val}|a file key: the skills name the section; set a file, no #Section")
        elif not split(val)[0] or "`" in val or "\n" in val:
            bad.append(f"TOKEN|refused|{key}|{val}|not a path")
    return bad


def heading(text: str, section: str) -> bool:
    return re.search(rf"^#+[ \t]+{re.escape(section)}[ \t]*#*[ \t]*$", text, re.M) is not None


def missing(root: Path, vals: dict[str, str]) -> list[str]:
    """`REF|missing|` lines: a mapped file that does not exist, or a mapped section with no such heading."""
    bad = []
    for key, val in sorted(vals.items()):
        path, section = split(val)
        f = root / path
        if not f.is_file():
            bad.append(f"REF|missing|{key}|{path}")
        elif section is not None and not heading(f.read_text(encoding="utf-8", errors="replace"), section):
            bad.append(f"REF|missing|{key}|{path}#{section}")
    return bad


@dataclass
class Refusal:
    line: int  # 1-based, in the working file
    reason: str = "upstream line changed"


def _restore(upstream: str, vals: dict[str, str], edited: str) -> str | None:
    """`edited` (a local edit of the rendered `upstream` line) with each token put back, in order; None when a token's
    rendered text is not there."""
    out, at = [], 0
    pieces = TOKEN.split(upstream)  # text, key, text, key, ..., text
    for i in range(1, len(pieces), 2):
        r = shown(lookup(pieces[i], vals))
        j = edited.find(r, at)
        if j < 0:
            return None
        out += [edited[at:j], "{{" + pieces[i] + "}}"]
        at = j + len(r)
    return "".join(out) + edited[at:]


PAIR_AT = 0.6  # how alike an edited line and its upstream line must be to pair them


def _pair(olds: list[str], news: list[str], cites: list[bool]) -> dict[int, int]:
    """{old index: new index} for each upstream line with tokens whose edited line is clear: its best match, alike
    enough, and the best match of no other such line. Two cite lines folded into one pair with neither."""
    best = {}
    for i, old in enumerate(olds):
        if cites[i] and news:
            ratio, j = max(
                (difflib.SequenceMatcher(None, old, new, autojunk=False).ratio(), j) for j, new in enumerate(news)
            )
            if ratio >= PAIR_AT:
                best[i] = j
    taken = [j for j in best.values()]
    return {i: j for i, j in best.items() if taken.count(j) == 1}


def unrender(upstream: str, vals: dict[str, str], working: str) -> tuple[str, list[Refusal]]:
    """Put a rendered working file back in token form, from the token text of the locked `upstream` file, line by line.

        A working line equal to its rendered upstream line becomes the upstream line. A local edit of a line with tokens
        keeps the edit and gets each token back where its rendered text still stands; two keys with one value stay apart.
        When the edited lines do not map one to one onto upstream lines with tokens, or a token's rendered text is gone,
        the line is refused and left as it is: the person edits it by hand. A line that maps to no upstream cite line
    stays as written, unless it holds the rendered text of a token: no line says which key that was, so it is refused.
    """
    up = upstream.splitlines(keepends=True)
    rendered = [render(ln, vals) for ln in up]
    work = working.splitlines(keepends=True)
    out: list[str] = []
    refused: list[Refusal] = []
    # A line that maps to no upstream cite line but holds a rendered value: no line says which key it was (#87).
    shows = {shown(lookup(k, vals)) for k in keys_in(upstream)}

    def unmapped(j: int, line: str) -> str:
        if any(s in line for s in shows):
            refused.append(Refusal(j + 1))
        return line

    sm = difflib.SequenceMatcher(None, rendered, work, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            out += up[i1:i2]
        elif op == "insert":
            out += [unmapped(j1 + k, ln) for k, ln in enumerate(work[j1:j2])]
        elif op == "replace":
            olds = up[i1:i2]
            if not any(TOKEN.search(ln) for ln in olds):
                out += [unmapped(j1 + k, ln) for k, ln in enumerate(work[j1:j2])]
                continue
            news = work[j1:j2]
            if len(olds) == len(news):
                pairs = {k: k for k, old in enumerate(olds) if TOKEN.search(old)}
            else:
                pairs = _pair([render(ln, vals) for ln in olds], news, [bool(TOKEN.search(ln)) for ln in olds])
            by_new = {j: i for i, j in pairs.items()}
            for k, new in enumerate(news):
                back = _restore(olds[by_new[k]], vals, new) if k in by_new else new
                if k not in by_new:
                    back = unmapped(j1 + k, new)
                elif back is None:
                    refused.append(Refusal(j1 + k + 1))
                    back = new
                out.append(back)
        # "delete": the local copy dropped those lines; nothing to restore.
    return "".join(out), refused
