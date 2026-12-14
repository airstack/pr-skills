"""No skill Markdown names a repo path literally that this repo does not have (#87).

A repo doc is cited as a token, `{{AOS_DOC_<NAME>}}`, and the update tool renders it to the target repo's path. A
literal path such as `docs/agents/testing.md` holds in one repo layout only. This test scans every `.md` file under
`.agents/skills/` and fails on a path that does not exist here. It skips:
  - a path that resolves from the skill's own directory, its file's directory, or `.agents/skills/`
    (`tests/test_skill_paths.py` checks those);
  - a path with a placeholder (`<n>`, `*`, `$S`, `{…}`) or under `~`;
  - the allow-list below, each entry with its reason.
The old literal paths of the token list fail even where they exist: they are what the tokens replaced.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import pytest

SKILL = Path(__file__).resolve().parents[1]
SKILLS = SKILL.parent
sys.path.insert(0, str(SKILL / "scripts"))
import aos_env  # noqa: E402
import aos_tokens  # noqa: E402

REPO = Path(subprocess.run(["git", "-C", str(SKILL), "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True, check=True).stdout.strip()).resolve()  # fmt: skip
# A path: one or more `dir/` then a file with a known extension, or two or more `dir/` (a directory).
PATH = re.compile(
    r"(?<![\w./~:<>{}$*-])"
    r"((?:\.?[\w-]+/)+[\w.-]*\.(?:md|py|sh|json|env|lock|toml|ya?ml)|(?:\.?[\w-]+/){2,})"
    r"(?![\w/<>*{}-])"
)
SKILL_RELATIVE = ("../", "scripts/", "references/", "tests/", "migrations/")
# (file under .agents/skills/ or "*", section heading or "*", path prefix): reason.
ALLOW: dict[tuple[str, str, str], str] = {
    ("*", "*", ".aos-pr-skills/"): "the pr-skills layout itself: install.md and the skills describe it",
    ("pr-protocol/references/install.md", "The .aos-pr-skills directory", "config/"): (
        "the layout block names the files inside .aos-pr-skills/ by their relative paths"
    ),
    ("pr-protocol/references/install.md", "Install the skills", "config/pr-skills."): (
        "a step names the files inside .aos-pr-skills/ it commits by their relative paths"
    ),
    ("pr-protocol/references/install.md", "Map the doc tokens", "AGENTS.md"): (
        "the token table names AGENTS.md as the default and the old path of AOS_DOC_AGENTS"
    ),
    ("pr-protocol/SKILL.md", "Repo docs", "AGENTS.md"): "the token rule names the default of AOS_DOC_AGENTS",
    ("pr-protocol/references/install.md", "*", ".claude/settings.json"): (
        "a harness file: Claude Code reads it, and install.md says what to add"
    ),
    ("pr-protocol/references/install.md", "Map the doc tokens", "docs/"): (
        "the token table and its example name the old paths that migration 0002-doc-tokens pins"
    ),
    ("pr-review-owner/SKILL.md", "*", "refs/pull/"): "a git ref on the forge, not a path in the repo",
}
OLD = {aos_tokens.split(old)[0] for _, old in aos_tokens.KEYS.values()} | {"docs/agents/"}


def _installed() -> bool:
    return any((REPO / p).is_file() for p in (aos_env.LOCK_REL, ".aos-pr-skills.lock"))


def _allowed(rel: str, section: str, path: str) -> bool:
    return any(
        f in ("*", rel) and s in ("*", section) and path.startswith(prefix) for (f, s, prefix) in ALLOW
    )


def _literal_refs(skills: Path, repo: Path) -> list[str]:
    bad = []
    for md in sorted(skills.glob("pr-*/**/*.md")):
        rel = md.relative_to(skills).as_posix()
        skill = skills / rel.split("/", 1)[0]
        section = ""
        for n, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
            if m := re.match(r"#+ (.+)", line):
                section = m.group(1).strip()
            for m in PATH.finditer(line):
                path = m.group(1)
                if path.startswith(SKILL_RELATIVE) or _allowed(rel, section, path):
                    continue
                old = path in OLD or any(path.startswith(o) for o in OLD if o.endswith("/"))
                if path.startswith(".agents/skills/"):
                    if not (skills / path.removeprefix(".agents/skills/")).exists():
                        bad.append(f"{rel}:{n}: {path}")
                    continue
                if not old and any((base / path).exists() for base in (repo, skill, md.parent, skills)):
                    continue
                bad.append(f"{rel}:{n}: {path}")
            # A backticked AGENTS.md (or another old path with no slash) is a cite the token replaced.
            for span in re.findall(r"`([^`\s]+)`", line):
                if span in OLD and "/" not in span and not _allowed(rel, section, span):
                    bad.append(f"{rel}:{n}: {span}")
    return bad


@pytest.mark.skipif(_installed(), reason="the installed skills are rendered to this repo's paths")
def test_no_skill_names_a_repo_path_literally():
    bad = _literal_refs(SKILLS, REPO)
    assert not bad, "cite a repo doc as {{AOS_DOC_<NAME>}} (install.md, 'Map the doc tokens'):\n" + "\n".join(bad)


def test_the_scan_catches_a_literal_cite_and_skips_the_allowed_forms(tmp_path):
    skills, repo = tmp_path / "skills", tmp_path / "repo"
    (repo / "docs").mkdir(parents=True)
    (repo / "docs" / "here.md").write_text("x\n")
    (skills / "pr-a" / "references").mkdir(parents=True)
    (skills / "pr-a" / "references" / "x.md").write_text("x\n")
    (skills / "pr-a" / "SKILL.md").write_text(
        "Run `docs/agents/testing.md`, \"Which command\".\n"  # an old path: fails
        "Read docs/gone/missing.md first.\n"  # not in this repo: fails
        "Read `AGENTS.md`.\n"  # the old literal of AOS_DOC_AGENTS: fails
        "Read {{AOS_DOC_TESTING}}, `docs/here.md`, `references/x.md`, `../pr-a/SKILL.md`.\n"
        "Cut `issue/<n>-<slug>`, set `.aos-pr-skills/config/pr-skills.env`, run `$S/board.py`, `~/.t3/x.json`.\n"
        "Fetch `origin/main` and `owner/repo`.\n"
        "Use `.agents/skills/pr-a/references/x.md` and `.agents/skills/pr-dev/missing.md`.\n"
    )
    assert _literal_refs(skills, repo) == [
        "pr-a/SKILL.md:1: docs/agents/testing.md",
        "pr-a/SKILL.md:2: docs/gone/missing.md",
        "pr-a/SKILL.md:3: AGENTS.md",
        "pr-a/SKILL.md:7: .agents/skills/pr-dev/missing.md",
    ]
