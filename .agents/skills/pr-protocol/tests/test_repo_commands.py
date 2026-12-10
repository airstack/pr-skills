"""The repo-command guard (#93): the skills never tell a seat to run, and the scripts never call, a command that only
one consumer repo has.

Spec: docs/specs/2026-12-09-repo-config-and-runtime-layers.md, "Tests and release gates", item 3. A repo's own
commands go in the `AOS_*_CMD` keys of `.aos-pr-skills.env` (install.md); the skills read them from there.

What counts as a command to run:
- in skill text (every Markdown file under pr-*/, less tests): a code span, or a line of a code block, that starts a
  command line;
- in a script (pr-*/scripts/): a code span in a comment, docstring or string (a hint to the user), a `subprocess` or
  `os.system` call in Python, and a command position in a shell script.

What counts as a repo's command: `just <recipe>`, `pnpm …`, `vitest …` (also `npx vitest …`), or a script that is
not one of the skills' own scripts (`./scripts/x.sh`, `tools/y.py`). A tool name alone (`just`, a bare `pnpm` in a
span) is prose, not a command.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[2]

# Each entry: (path relative to .agents/skills, the command it may name, why). Keep a reason on every entry.
ALLOW: list[tuple[str, str, str]] = [
    ("pr-protocol/scripts/aos-read-protocol.py", r"^aos-setup\.py\b",
     "a skills script, not a repo's: part 5 (#90) adds aos-setup.py, and the loader names its check already"),
    # Output parsers read a test runner's OUTPUT; they never run it. None of them names a command to run today, so
    # they need no entry: known-red.py (vitest and pytest output), the test-run patterns in pr-session-analyze
    # (they come from AOS_HEAVY_RECIPES), and the vitest output format in pr-merger/SKILL.md. Add an entry here if
    # one of them must quote a runner's command line.
    # The `AOS_*_CMD` defaults: no key has a repo command as its default today (install.md). A default that names
    # one goes here, with the key.
]

TOOL_CMD = re.compile(r"(?:just|pnpm|vitest|npx\s+vitest)\s+\S")
SCRIPT_EXT = re.compile(r"\.(?:sh|py|mjs|cjs|js|ts|rb|pl)$")
# What may come before the command word on a command line.
LEAD = re.compile(
    r"^(?:\$\s+|[A-Za-z_][A-Za-z0-9_]*=(?:\"[^\"]*\"|'[^']*'|\S*)\s+|env\s+|exec\s+|command\s+|time\s+|sudo\s+|!\s*"
    r"|timeout(?:\s+-\S+)*\s+\d+[smhd]?\s+|(?:if|then|do|else|elif|while|until)\s+|\{\s+)+"
)
SPLIT = re.compile(r"&&|\|\||;|\||\$\(|\(|\n")
SPAN = re.compile(r"`([^`\n]+)`")
FENCE = re.compile(r"^```[^\n]*\n(.*?)^```", re.M | re.S)
SUBPROCESS = {"run", "call", "check_call", "check_output", "Popen", "system"}


def skill_files() -> set[str]:
    """The name of every file the skills ship: their scripts, and their tests a doc may tell a reader to run."""
    return {p.name for p in SKILLS.glob("pr-*/**/*") if p.is_file()}


OWN = skill_files()


def repo_command(line: str) -> str | None:
    """The repo command a command line runs, in any of its `&&`/`;`/`|` parts, or None."""
    for part in SPLIT.split(line):
        part = LEAD.sub("", part.strip())
        if not part:
            continue
        if TOOL_CMD.match(part):
            return part
        word = part.split()[0].strip("\"'")
        name = word.rsplit("/", 1)[-1]
        if (SCRIPT_EXT.search(name) or word.startswith("./")) and not re.search(r"[<>${}*]", word):
            if name not in OWN and word not in (".", "./"):
                return part
    return None


def markdown_commands(text: str) -> list[tuple[int, str]]:
    """(line, command) for each code span and code-block line that runs a repo's command."""
    hits = []
    blocks = [(text[: m.start(1)].count("\n") + 1, m.group(1)) for m in FENCE.finditer(text)]
    in_block = set()
    for start, body in blocks:
        for i, line in enumerate(body.splitlines()):
            in_block.add(start + i)
            if not line.lstrip().startswith("#") and (cmd := repo_command(line)):
                hits.append((start + i, cmd))
    for n, line in enumerate(text.splitlines(), 1):
        if n in in_block:
            continue
        hits += [(n, cmd) for span in SPAN.findall(line.replace("``", "`")) if (cmd := repo_command(span))]
    return hits


def _call_name(node: ast.Call) -> str:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def python_commands(text: str) -> list[tuple[int, str]]:
    """Code spans anywhere in the file, and the command of each subprocess call whose argv starts with a literal."""
    hits = [(n, cmd) for n, line in enumerate(text.splitlines(), 1) for span in SPAN.findall(line)
            if (cmd := repo_command(span))]  # fmt: skip
    for node in ast.walk(ast.parse(text)):
        if not (isinstance(node, ast.Call) and _call_name(node) in SUBPROCESS and node.args):
            continue
        arg = node.args[0]
        if isinstance(arg, (ast.List, ast.Tuple)):
            words = [e.value for e in arg.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
            line = " ".join(words) if len(words) == len(arg.elts) else (words[:1] and words[0]) or ""
        elif isinstance(arg, ast.Constant) and isinstance(arg.value, str):
            line = arg.value
        else:
            continue
        if line and (cmd := repo_command(line)):
            hits.append((node.lineno, cmd))
    return hits


def shell_commands(text: str) -> list[tuple[int, str]]:
    """Code spans anywhere (comments, echo text), and each command position in the code."""
    hits = []
    for n, line in enumerate(text.splitlines(), 1):
        hits += [(n, cmd) for span in SPAN.findall(line.replace("\\`", "`")) if (cmd := repo_command(span))]
        code = line.lstrip()
        if code.startswith("#"):
            continue
        code = re.sub(r"\s#.*$", "", code)
        code = re.sub(r"\"[^\"]*\"|'[^']*'", "''", code)  # a quoted string is an argument, not a command
        if cmd := repo_command(code):
            hits.append((n, cmd))
    return hits


def commands_in(path: Path, text: str | None = None) -> list[tuple[int, str]]:
    text = path.read_text(encoding="utf-8") if text is None else text
    if path.suffix == ".md":
        return markdown_commands(text)
    if path.suffix == ".py":
        return python_commands(text)
    if path.suffix == ".sh" or text.startswith(("#!/usr/bin/env bash", "#!/bin/sh", "#!/bin/bash")):
        return shell_commands(text)
    return []


def checked_files() -> list[Path]:
    md = [p for p in SKILLS.glob("pr-*/**/*.md") if "tests" not in p.relative_to(SKILLS).parts]
    scripts = [p for p in SKILLS.glob("pr-*/**/scripts/**/*") if p.is_file() and "__pycache__" not in p.parts]
    return sorted(set(md + scripts))


def allowed(rel: str, cmd: str) -> bool:
    return any(rel == path and re.search(pattern, cmd) for path, pattern, _ in ALLOW)


def test_no_skill_text_or_script_runs_a_repos_command():
    hits = []
    for path in checked_files():
        rel = str(path.relative_to(SKILLS))
        hits += [f"{rel}:{n}: {cmd}" for n, cmd in commands_in(path) if not allowed(rel, cmd)]
    assert not hits, (
        "a repo's own command goes in an AOS_*_CMD key (install.md), never in the skills; or allow-list it in "
        "ALLOW with a reason:\n" + "\n".join(hits)
    )


def test_every_allow_entry_has_a_reason_and_a_real_file():
    for path, pattern, why in ALLOW:
        assert (SKILLS / path).is_file(), path
        assert why.strip() and re.compile(pattern), path


# The guard is not blind: each planted line is a violation, each control line is not.
PLANTED = [
    ("pr-x/SKILL.md", "Then run `just prune-worktrees --dry-run`.\n"),
    ("pr-x/SKILL.md", "Run `cd $W && pnpm test` first.\n"),
    ("pr-x/SKILL.md", "Check with `TEST_WORKERS=4 npx vitest run a.test.ts`.\n"),
    ("pr-x/SKILL.md", "```sh\ngit fetch -q\n./scripts/sweep-test-homes.sh --all\n```\n"),
    ("pr-x/SKILL.md", "Run `tools/mutate.py --pr 7` on it.\n"),
    ("pr-x/scripts/a.sh", "#!/usr/bin/env bash\n# usage: a.sh   (`just status` runs it)\n"),
    ("pr-x/scripts/a.sh", '#!/usr/bin/env bash\necho "run \\`just prune-worktrees --root $d\\`" >&2\n'),
    ("pr-x/scripts/a.sh", "#!/usr/bin/env bash\nset -e\nif just verify-pr 7; then echo ok; fi\n"),
    ("pr-x/scripts/a.py", 'import subprocess\nsubprocess.run(["just", "prune-worktrees"], check=False)\n'),
    ("pr-x/scripts/a.py", 'import os\nos.system("pnpm test --run")\n'),
]
CONTROL = [
    ("pr-x/SKILL.md", "A `just` recipe, a `pnpm` workspace and `vitest` output are names, not commands.\n"),
    ("pr-x/SKILL.md", "Run `../pr-protocol/scripts/pr-merge-land.sh <pr>`, then `$AOS_VERIFY_CMD <pr> <head>`.\n"),
    ("pr-x/SKILL.md", "We just ran it: run pnpm and vitest from the repo's own scripts.\n"),
    ("pr-x/SKILL.md", "The whole vitest `a > b > c` chain names one test.\n"),
    ("pr-x/scripts/a.sh", '#!/usr/bin/env bash\n# a `just` recipe as the reap command\n$REAP "$PR"\n'),
    ("pr-x/scripts/a.py", 'import subprocess\nsubprocess.run([cmd, "--dry-run"])\nx = "just test"\n'),
]


@pytest.mark.parametrize(("name", "text"), PLANTED)
def test_the_guard_catches_a_planted_repo_command(name, text):
    assert commands_in(Path(name), text), text


@pytest.mark.parametrize(("name", "text"), CONTROL)
def test_the_guard_leaves_tool_names_in_prose_alone(name, text):
    assert commands_in(Path(name), text) == [], text
