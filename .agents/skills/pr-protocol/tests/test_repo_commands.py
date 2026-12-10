"""The repo-command guard (#93): the skills never tell a seat to run, and the scripts never call, a command that only
one consumer repo has.

Spec: docs/specs/2026-12-09-repo-config-and-runtime-layers.md, "Tests and release gates", item 3. A repo's own
commands go in the `AOS_*_CMD` keys of `.aos-pr-skills/config/pr-skills.env` (install.md); the skills read them from there.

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
import shlex
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[2]

# Each entry: (path relative to .agents/skills, the command it may name, why). Keep a reason on every entry.
ALLOW: list[tuple[str, str, str]] = [
    ("pr-protocol/scripts/aos-read-protocol.py", r"^aos-setup\.py\b",
     "a skills script, not a repo's: part 5 (#90) adds aos-setup.py, and the loader names its check already"),
    ("pr-protocol/references/install.md", r"^\./scripts/(?:update|check)-skills\.sh\b",
     "example values of AOS_SKILLS_*_CMD: the AOS_*_CMD keys carry a repo's own commands"),
    ("pr-protocol/references/install.md", r"^aos-(?:models|setup)\.py\b",
     "skills scripts, not a repo's: part 5 (#90) adds them, and install.md names the keys they will read"),
    # Example values of AOS_HEAVY_RECIPES (#93): they show the key's format; nothing runs them.
    ("pr-protocol/references/install.md", r"^make test,(?: npm run test:all)?$", "example values of AOS_HEAVY_RECIPES"),
    ("pr-session-analyze/scripts/_lib.py", r"^make test, npm run test:all$", "an example value of AOS_HEAVY_RECIPES"),
    ("pr-session-analyze/scripts/analyze_fleet.py", r"^make test$", "an example value of AOS_HEAVY_RECIPES"),
    # Output parsers read a test runner's OUTPUT; they never run it. None of them names a command to run today, so
    # they need no entry: known-red.py (vitest and pytest output), the test-run patterns in pr-session-analyze
    # (they come from AOS_HEAVY_RECIPES), and the vitest output format in pr-merger/SKILL.md. Add an entry here if
    # one of them must quote a runner's command line.
    # The `AOS_*_CMD` defaults: no key has a repo command as its default today (install.md). A default that names
    # one goes here, with the key.
]

TOOL_CMD = re.compile(r"(?:just|pnpm|vitest|yarn|npx|make|npm\s+run)\s+([^\s)]+)")
# `just because`, `make sure`: an English word after `just` or `make` is prose, not a recipe or a target.
PROSE_AFTER = {
    "a", "an", "the", "as", "at", "in", "on", "to", "for", "so", "then", "now", "once", "one", "that", "this", "it",
    "its", "like", "after", "before", "because", "enough", "fine", "ok", "sure", "sense", "use", "room", "do", "be",
}
# An interpreter word: the script or command it runs comes after it (and after its options).
INTERP = re.compile(r"^(?:bash|sh|zsh|python3?(?:\.\d+)?|node|uv\s+run)(?=\s|$)\s*(.*)$", re.S)
DASH_C = re.compile(r"(?:^|[\s(;&|])(?:bash|sh|zsh)\s+(?:-\w+\s+)*-c\s+(?:'([^']*)'|\"([^\"]*)\"|(\S+))")
SCRIPT_EXT = re.compile(r"\.(?:sh|py|mjs|cjs|js|ts|rb|pl)$")
# What may come before the command word on a command line.
LEAD = re.compile(
    r"^(?:\$\s+|[A-Za-z_][A-Za-z0-9_]*=(?:\"[^\"]*\"|'[^']*'|\S*)\s+|env\s+|exec\s+|command\s+|time\s+|sudo\s+|!\s*"
    r"|timeout(?:\s+-\S+)*\s+\d+[smhd]?\s+|(?:if|then|do|else|elif|while|until)\s+|\{\s+"
    r"|xargs(?:\s+-\S+(?:\s+\d+)?)*\s+|[^\s()=;|&]+\)\s*)+"  # `xargs just x`; a `case` arm `pat) just x`
)
SPLIT = re.compile(r"&&|\|\||;|\||\$\(|\(|`|\n")
SPAN = re.compile(r"`([^`\n]+)`")
FENCE = re.compile(r"^[ \t]*(```|~~~)[^\n]*\n(.*?)^[ \t]*\1", re.M | re.S)
SUBPROCESS = {"run", "call", "check_call", "check_output", "Popen", "system"}


def skill_files() -> set[str]:
    """The name of every file the skills ship: their scripts, and their tests a doc may tell a reader to run."""
    return {p.name for p in SKILLS.glob("pr-*/**/*") if p.is_file()}


OWN = skill_files()


def repo_script(word: str) -> bool:
    """A path to a script the skills do not ship (`./scripts/x.sh`, `tools/y.py`)."""
    word = word.strip("\"'")
    name = word.rsplit("/", 1)[-1]
    if re.search(r"[<>${}*]", word) or word in (".", "./") or re.fullmatch(r"\.\w+", word):
        return False  # a bare extension (`.py`) is no script
    return bool(SCRIPT_EXT.search(name) or word.startswith("./")) and name not in OWN


def repo_command(line: str) -> str | None:
    """The repo command a command line runs, in any of its `&&`/`;`/`|` parts, or None.

    A `-c '<string>'` is a command line of its own. A single-quoted string is an argument, never a command. A
    double-quoted one is read through: a `$(…)` inside it runs."""
    for m in DASH_C.finditer(line):
        if cmd := repo_command(next(g for g in m.groups() if g is not None)):
            return cmd
    line = re.sub(r"'[^']*'", "''", line).replace('"', " ")
    for part in SPLIT.split(line):
        part = LEAD.sub("", part.strip())
        if not part:
            continue
        if (m := TOOL_CMD.match(part)) and not (part.split()[0] in ("just", "make") and m.group(1) in PROSE_AFTER):
            return part
        if m := INTERP.match(part):
            # `bash x.sh`, `uv run --script tools/y.py`, `uv run just test`: the first word that is not an option.
            rest = [w for w in m.group(1).split()]
            while rest and rest[0].startswith("-"):
                rest.pop(0)
            if rest and (repo_script(rest[0]) or repo_command(" ".join(rest))):
                return part
            if any(repo_script(w) for w in rest):
                return part
            continue
        if repo_script(part.split()[0]):
            return part
    return None


def markdown_commands(text: str) -> list[tuple[int, str]]:
    """(line, command) for each code span and code-block line that runs a repo's command."""
    hits = []
    blocks = [(text[: m.start(2)].count("\n") + 1, m.group(2)) for m in FENCE.finditer(text)]
    in_block = set()
    for start, body in blocks:
        for i, line in enumerate(body.splitlines()):
            in_block.add(start + i)
            if not line.lstrip().startswith("#") and (cmd := repo_command(line)):
                hits.append((start + i, cmd))
    lines = text.splitlines()
    indented = False  # an indented code block: 4 spaces or a tab, after a blank line, outside a fence
    for n, line in enumerate(lines, 1):
        if n in in_block:
            continue
        prev = lines[n - 2] if n > 1 else ""
        indented = bool(re.match(r"( {4}|\t)\S", line)) and (not prev.strip() or indented)
        if indented and (cmd := repo_command(line.strip())):
            hits.append((n, cmd))
            continue
        hits += [(n, cmd) for span in SPAN.findall(line.replace("``", "`")) if (cmd := repo_command(span))]
    return hits


def _call_name(node: ast.Call) -> str:
    f = node.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _word(node: ast.AST) -> str:
    """One argv word: a literal, an f-string with each computed part as `x`, else `x`."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "x" for v in node.values)
    return "x"


def _argv(node: ast.AST) -> list[str] | None:
    """The argv words a list holds (`["just"] + args` reads the computed part as `x`), else None."""
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_word(e) for e in node.elts]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _argv(node.left), _argv(node.right)
        if left is not None or right is not None:
            return (left if left is not None else ["x"]) + (right if right is not None else ["x"])
    if isinstance(node, ast.Call) and _call_name(node) == "split" and node.args:  # shlex.split("just …")
        return shlex.split(_word(node.args[0]), comments=False) if _word(node.args[0]) != "x" else None
    return None


def _command_line(node: ast.AST) -> str:
    """The command line an argv node or a shell string holds."""
    words = _argv(node)
    return shlex.join(words) if words is not None else _word(node)


def python_commands(text: str) -> list[tuple[int, str]]:
    """Code spans anywhere in the file, and the command of each subprocess or `os.exec*` call."""
    hits = [(n, cmd) for n, line in enumerate(text.splitlines(), 1) for span in SPAN.findall(line)
            if (cmd := repo_command(span))]  # fmt: skip
    for node in ast.walk(ast.parse(text)):
        if not (isinstance(node, ast.Call) and node.args):
            continue
        name = _call_name(node)
        if name in SUBPROCESS:
            line = _command_line(node.args[0])
        elif name.startswith("exec") and isinstance(node.func, ast.Attribute):
            # os.execv(path, argv), os.execvp(file, argv); os.execl(path, arg0, arg1, …)
            if name.startswith("execl"):
                line = shlex.join([_word(a) for a in node.args[1:]])
            else:
                line = _command_line(node.args[1] if len(node.args) > 1 else node.args[0])
        else:
            continue
        if line and line != "x" and (cmd := repo_command(line)):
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


def test_every_allow_entry_has_a_reason_and_still_matches_a_command():
    for path, pattern, why in ALLOW:
        assert (SKILLS / path).is_file(), path
        assert why.strip(), path
        hits = [cmd for _, cmd in commands_in(SKILLS / path) if re.search(pattern, cmd)]
        assert hits, f"stale ALLOW entry: {path} names no command that matches {pattern}; remove it"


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
    ("pr-x/SKILL.md", "1. Check it:\n\n   ```sh\n   git status\n   just verify-pr 7\n   ```\n"),
    ("pr-x/SKILL.md", "- Then:\n  ~~~\n  ./scripts/sweep-test-homes.sh\n  ~~~\n"),
    ("pr-x/SKILL.md", "Run `bash scripts/x.sh` once.\n"),
    ("pr-x/SKILL.md", "Run `uv run tools/mutate.py --pr 7`.\n"),
    ("pr-x/SKILL.md", "Run `uv run --script tools/mutate.py`.\n"),
    ("pr-x/SKILL.md", "Run `python3 scripts/x.sh`.\n"),
    ("pr-x/SKILL.md", "Run `npm run test:all`, then `yarn test`.\n"),
    ("pr-x/SKILL.md", "Run `make prune-trees` here.\n"),
    ("pr-x/SKILL.md", "Run `npx playwright test` here.\n"),
    ("pr-x/scripts/a.py", 'import subprocess\nsubprocess.run(["uv", "run", "tools/mutate.py"])\n'),
    ("pr-x/scripts/a.py", 'import subprocess\nsubprocess.run(["bash", "-c", "just test"])\n'),
    ("pr-x/scripts/a.sh", '#!/usr/bin/env bash\nout="$(just prune-worktrees --idle 1h)"\n'),
    ("pr-x/scripts/a.sh", "#!/usr/bin/env bash\nbash -c 'cd x && pnpm test'\n"),
    ("pr-x/scripts/a.py", 'import subprocess\nsubprocess.run(["just"] + args)\n'),
    ("pr-x/scripts/a.py", 'import subprocess\nsubprocess.run(["just", f"{r}-all"])\n'),
    ("pr-x/scripts/a.py", 'import subprocess\nsubprocess.check_output(f"just {r} --fast", shell=True)\n'),
    ("pr-x/scripts/a.py", 'import shlex, subprocess\nsubprocess.run(shlex.split("just prune-worktrees --pr 7"))\n'),
    ("pr-x/scripts/a.py", 'import os\nos.execvp("just", ["just", "verify-pr", pr])\n'),
    ("pr-x/scripts/a.py", 'import os\nos.execlp("pnpm", "pnpm", "test")\n'),
    ("pr-x/SKILL.md", "Run this:\n\n    git fetch -q\n    just verify-pr 7\n\nThen stop.\n"),
    ("pr-x/scripts/a.sh", "#!/usr/bin/env bash\nprintf '%s\\n' a b | xargs -n 1 just test-one\n"),
    ("pr-x/scripts/a.sh", '#!/usr/bin/env bash\ncase "$1" in\n  full) just test-all ;;\nesac\n'),
]
CONTROL = [
    ("pr-x/SKILL.md", "A `just` recipe, a `pnpm` workspace and `vitest` output are names, not commands.\n"),
    ("pr-x/SKILL.md", "Run `../pr-protocol/scripts/pr-merge-land.sh <pr>`, then `$AOS_VERIFY_CMD <pr> <head>`.\n"),
    ("pr-x/SKILL.md", "We just ran it: run pnpm and vitest from the repo's own scripts.\n"),
    ("pr-x/SKILL.md", "The whole vitest `a > b > c` chain names one test.\n"),
    ("pr-x/scripts/a.sh", '#!/usr/bin/env bash\n# a `just` recipe as the reap command\n$REAP "$PR"\n'),
    ("pr-x/scripts/a.py", 'import subprocess\nsubprocess.run([cmd, "--dry-run"])\nx = "just test"\n'),
    ("pr-x/scripts/a.sh", "#!/usr/bin/env bash\necho 'a; just test' | grep -c 'make x'\n"),
    ("pr-x/SKILL.md", "Run `uv run --script ../pr-protocol/scripts/aos-skills-update.py plan`.\n"),
    ("pr-x/SKILL.md", "1. Run:\n\n   ```sh\n   python3 -m pytest -q\n   ```\n"),
    ("pr-x/scripts/a.py", '"""A migration id is the file name without `.py`."""\n'),
    ("pr-x/SKILL.md", "We stopped `just because` it was late, to `make sure` it held.\n"),
    ("pr-x/SKILL.md", "1. Step one:\n\n    just because the base moved, read it again.\n"),
    ("pr-x/scripts/a.py", 'import subprocess\nsubprocess.run(["git", "-C", root, "status"])\nsubprocess.run(argv)\n'),
    ("pr-x/scripts/a.sh", '#!/usr/bin/env bash\ncase "$1" in\n  full) git status ;;\nesac\n'),
]


@pytest.mark.parametrize(("name", "text"), PLANTED)
def test_the_guard_catches_a_planted_repo_command(name, text):
    assert commands_in(Path(name), text), text


@pytest.mark.parametrize(("name", "text"), CONTROL)
def test_the_guard_leaves_tool_names_in_prose_alone(name, text):
    assert commands_in(Path(name), text) == [], text
