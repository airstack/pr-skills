"""Doc tokens `{{AOS_DOC_<NAME>}}` (#87): the token list, the writing rules, and the renderer in aos_tokens.py."""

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
import aos_tokens as tk  # noqa: E402

REPO = Path(subprocess.run(["git", "-C", str(SKILL), "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True, check=True).stdout.strip()).resolve()  # fmt: skip
INSTALL = SKILL / "references" / "install.md"
TEMPLATES = SKILL / "references" / "templates"
FENCE = re.compile(r"^\s*```(\S*)")
SPAN = re.compile(r"`[^`\n]*`")


def _installed() -> bool:
    """A target repo renders the tokens at install, so its skills hold none: the checks on the skills are upstream's."""
    return any((REPO / p).is_file() for p in (aos_env.LOCK_REL, ".aos-pr-skills.lock"))


upstream_only = pytest.mark.skipif(_installed(), reason="the installed skills are rendered: upstream runs this")


def _md() -> list[Path]:
    return sorted(p for p in SKILLS.glob("pr-*/**/*.md") if "__pycache__" not in p.parts)


def _uses() -> dict[str, list[str]]:
    """{key: ['file:line', ...]} for every token in the skills' Markdown."""
    uses: dict[str, list[str]] = {}
    for f in _md():
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            for key in tk.TOKEN.findall(line):
                uses.setdefault(key, []).append(f"{f.relative_to(SKILLS)}:{n}")
    return uses


@upstream_only
def test_every_token_in_the_skills_is_in_the_token_list_and_every_key_is_used():
    uses = _uses()
    assert len(uses) >= 10, "the skills hold almost no token; this test has gone blind"
    unknown = {k: v for k, v in uses.items() if k not in tk.KEYS}
    assert not unknown, f"add the key to aos_tokens.KEYS and install.md, 'Map the doc tokens': {unknown}"
    assert set(tk.KEYS) == set(uses), f"keys no skill uses: {sorted(set(tk.KEYS) - set(uses))}"


@upstream_only
def test_a_file_key_is_followed_by_a_section_and_a_section_key_never_is():
    # Writing rule 4: the token list's kind is what the skills do with the key.
    followed: dict[str, set[bool]] = {}
    for f in _md():
        text = re.sub(r"\s+", " ", f.read_text(encoding="utf-8"))
        for m in re.finditer(r'\{\{(AOS_DOC_[A-Z_]+)\}\}(, ")?', text):
            followed.setdefault(m.group(1), set()).add(bool(m.group(2)))
    wrong = sorted(k for k, seen in followed.items() if tk.KEYS[k][0] == "section" and True in seen)
    assert not wrong, f"a section key holds its section: do not name one after it: {wrong}"
    blind = sorted(k for k, seen in followed.items() if tk.KEYS[k][0] == "file" and seen == {False})
    # A file key the skills never follow with a section could be a section key; keep the list honest.
    assert set(blind) <= {"AOS_DOC_AGENTS", "AOS_DOC_DEVELOPMENT", "AOS_DOC_ISSUE_TRACKER"}, blind


@upstream_only
def test_a_token_never_sits_in_backticks_or_in_a_code_block():
    # Writing rules 1 and 2. A fence with no language holds prose (a prompt template, a diagram): a token renders
    # there as it does in a paragraph. A fence with a language holds code, which is never rendered for it.
    bad = []
    for f in _md():
        lang = None
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if m := FENCE.match(line):
                lang = None if lang is not None else m.group(1)
                continue
            where = f"{f.relative_to(SKILLS)}:{n}"
            if lang and tk.TOKEN.search(line):
                bad.append(f"{where}: in a ```{lang} block")
            if any(tk.TOKEN.search(s) for s in SPAN.findall(line)):
                bad.append(f"{where}: in backticks")
    assert not bad, "\n".join(bad)


@upstream_only
def test_no_script_holds_a_token():
    # Writing rule 2: scripts read the env file at run time.
    bad = [
        p.relative_to(SKILLS).as_posix()
        for d in ("scripts", "migrations")
        for p in sorted(SKILLS.glob(f"pr-*/{d}/**/*"))
        if p.is_file() and "__pycache__" not in p.parts and tk.TOKEN.search(p.read_text(encoding="utf-8"))
    ]
    assert not bad, bad


@upstream_only
def test_a_render_with_fixture_values_leaves_no_token():
    cfg = aos_env.read_env(Path(__file__).with_name("fixture.pr-skills.env"))
    cfg |= {"AOS_DOC_TESTING": "docs/testing.md", "AOS_DOC_WORKTREES": "docs/dev.md#Worktrees"}
    rendered = 0
    for f in _md():
        text = f.read_text(encoding="utf-8")
        out = tk.render(text, tk.values(tk.keys_in(text), cfg))
        assert not tk.TOKEN.search(out), f
        # The token rule names the form `{{AOS_DOC_<X>}}`; nothing else is left of a token.
        assert re.sub(r"\{\{AOS_DOC_<", "", out).count("{{AOS_DOC_") == 0, f
        rendered += out != text
    assert rendered >= 20


def test_install_md_lists_each_key_with_its_kind_default_and_old_path():
    table = INSTALL.read_text(encoding="utf-8").split("## Map the doc tokens", 1)[1].split("\n## ", 1)[0]
    rows = re.findall(r"^\| `(AOS_DOC_[A-Z_]+)` \| (\w+) \| `([^`]+)` \| `([^`]+)`[^|]* \|$", table, re.M)
    assert {k: (kind, d, old) for k, kind, d, old in rows} == {
        k: (kind, tk.default(k), old) for k, (kind, old) in tk.KEYS.items()
    }


def test_each_default_policy_file_has_a_template():
    want = {Path(tk.default(k)).name for k in tk.KEYS if tk.default(k).startswith(tk.POLICY + "/")}
    have = {p.name for p in TEMPLATES.glob("*.md")}
    assert want <= have, sorted(want - have)
    for k, (kind, _) in tk.KEYS.items():
        if kind == "section":
            assert "None: skip this step." in (TEMPLATES / Path(tk.default(k)).name).read_text(encoding="utf-8")


def test_the_rule_is_in_the_core_and_this_repos_front_docs():
    core = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert "`{{AOS_DOC_<X>}}` means the path set for `AOS_DOC_<X>`" in core
    if _installed():
        return
    rule = re.compile(r"`\{\{AOS_DOC_X\}\}` means the path set for `AOS_DOC_X` in\s+`\.aos-pr-skills/config/pr-skills\.env`")
    for name in ("README.md", "CONTRIBUTING.md", "AGENTS.md"):
        assert rule.search((REPO / name).read_text(encoding="utf-8")), name


# Writing rule 2 as test_a_token_never_sits_in_backticks_or_in_a_code_block checks it: one text everywhere.
FENCE_RULE = re.compile(
    r"never\s+in\s+a\s+code\s+block\s+with\s+a\s+language\s+\(shell,\s+Python,\s+JSON…\);\s+a\s+plain\s+fence"
    r"\s+that\s+holds\s+a\s+prose\s+template\s+may\s+hold\s+tokens",
    re.I,
)


def test_the_code_block_rule_reads_the_same_in_every_text():
    assert FENCE_RULE.search((SKILL / "SKILL.md").read_text(encoding="utf-8")), "pr-protocol SKILL.md"
    if _installed():
        return
    spec = "docs/specs/2026-12-09-repo-config-and-runtime-layers.md"
    for name in ("CONTRIBUTING.md", "AGENTS.md", spec):
        text = (REPO / name).read_text(encoding="utf-8")
        assert FENCE_RULE.search(re.sub(r"\n\s*(?:> )?", " ", text)), name


# --- the renderer -------------------------------------------------------------------------------------------------


def test_the_default_rule():
    assert tk.default("AOS_DOC_ISSUE_TRACKER") == ".aos-pr-skills/policy/issue-tracker.md"
    assert tk.default("AOS_DOC_DOCS_ONLY_PRS") == ".aos-pr-skills/policy/docs-only-prs.md"
    assert tk.default("AOS_DOC_AGENTS") == "AGENTS.md"
    assert tk.default("AOS_DOC_NEW_ONE") == ".aos-pr-skills/policy/new-one.md"  # a key added upstream


def test_render_writes_the_backticks_and_the_section():
    text = 'Run {{AOS_DOC_TESTING}}, "Which command". Cut a tree ({{AOS_DOC_WORKTREES}}). See {{AOS_DOC_NEW}}.\n'
    cfg = {"AOS_DOC_TESTING": "docs/agents/testing.md", "AOS_DOC_WORKTREES": "docs/DEVELOPMENT.md#Worktrees"}
    assert tk.render(text, {}, cfg) == (
        'Run `docs/agents/testing.md`, "Which command". Cut a tree (`docs/DEVELOPMENT.md`, "Worktrees"). '
        "See `.aos-pr-skills/policy/new.md`.\n"
    )


def test_render_matches_only_the_token_form():
    text = "${AOS_DOC_TESTING} {{ AOS_DOC_TESTING }} {{AOS_DOC_<X>}} {{aos_doc_testing}} {{AOS_DOC_T2}} {{.Title}}\n"
    assert tk.render(text, {}) == text


def test_only_markdown_is_rendered():
    data = b"x = '{{AOS_DOC_TESTING}}'\n"
    assert tk.render_bytes("pr-a/scripts/x.py", data, {}) == data
    assert tk.render_bytes("pr-a/SKILL.md", data, {}) == b"x = '`.aos-pr-skills/policy/testing.md`'\n"


def test_a_section_value_on_a_file_key_is_refused():
    assert tk.refusals({"AOS_DOC_TESTING": "docs/dev.md#Testing", "AOS_DOC_TREES": "docs/dev.md#Trees"}) == [
        "TOKEN|refused|AOS_DOC_TESTING|docs/dev.md#Testing|a file key: the skills name the section; set a file, "
        "no #Section"
    ]


def test_missing_names_a_file_and_a_heading(tmp_path):
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "dev.md").write_text("# Dev\n\n## Worktrees\n\ntext\n")
    vals = {
        "AOS_DOC_WORKTREES": "docs/dev.md#Worktrees",
        "AOS_DOC_TREES": "docs/dev.md#Trees",
        "AOS_DOC_TESTING": "docs/testing.md",
    }
    assert tk.missing(tmp_path, vals) == [
        "REF|missing|AOS_DOC_TESTING|docs/testing.md",
        "REF|missing|AOS_DOC_TREES|docs/dev.md#Trees",
    ]


UPSTREAM = """# Skill

1. Merge per {{AOS_DOC_PR_MERGE}}, "Merge economy".
2. Review per {{AOS_DOC_PR_REVIEW}}, "Review depth".
3. Both: {{AOS_DOC_PR_MERGE}} and {{AOS_DOC_PR_REVIEW}}.
4. Plain line.
"""
SHARED = {"AOS_DOC_PR_MERGE": "docs/policy.md", "AOS_DOC_PR_REVIEW": "docs/policy.md"}


def test_unrender_restores_two_keys_that_share_one_file():
    working = tk.render(UPSTREAM, SHARED)
    working = working.replace("3. Both:", "3. Both, read first:").replace("4. Plain line.", "4. Plain line, ours.")
    working += "5. A line we added.\n"
    text, refused = tk.unrender(UPSTREAM, SHARED, working)
    assert refused == []
    assert text == UPSTREAM.replace("3. Both:", "3. Both, read first:").replace(
        "4. Plain line.", "4. Plain line, ours."
    ) + "5. A line we added.\n"


def test_unrender_of_an_unedited_file_is_the_upstream_file():
    assert tk.unrender(UPSTREAM, SHARED, tk.render(UPSTREAM, SHARED)) == (UPSTREAM, [])


def test_unrender_refuses_a_line_whose_upstream_text_changed():
    working = tk.render(UPSTREAM, SHARED).replace(
        '1. Merge per `docs/policy.md`, "Merge economy".', '1. Merge per `docs/other.md`, "Merge economy".'
    )
    text, refused = tk.unrender(UPSTREAM, SHARED, working)
    assert [r.line for r in refused] == [3]
    assert '1. Merge per `docs/other.md`, "Merge economy".' in text  # left for the person to edit
    assert '2. Review per {{AOS_DOC_PR_REVIEW}}, "Review depth".' in text


def test_unrender_refuses_a_cite_line_that_no_longer_maps_one_to_one():
    working = tk.render(UPSTREAM, SHARED).replace(
        '1. Merge per `docs/policy.md`, "Merge economy".\n2. Review per `docs/policy.md`, "Review depth".\n',
        '1. Merge and review per `docs/policy.md`, "Merge economy" and "Review depth".\n',
    )
    text, refused = tk.unrender(UPSTREAM, SHARED, working)
    assert [(r.line, r.reason) for r in refused] == [(3, "upstream line changed")]


def test_unrender_refuses_swapped_cite_lines_that_share_one_value():
    # Review of #96: swapped lines diff as equal + insert. The inserted line holds `docs/policy.md`, and no line
    # says whether it was PR_MERGE or PR_REVIEW. It must be refused, not kept as a literal path with exit 0.
    up = UPSTREAM.splitlines(keepends=True)
    up[2], up[3] = up[3], up[2]
    working = tk.render("".join(up), SHARED)
    text, refused = tk.unrender(UPSTREAM, SHARED, working)
    assert refused, text
    assert all("docs/policy.md" in working.splitlines()[r.line - 1] for r in refused)


def test_unrender_refuses_an_added_line_that_holds_a_rendered_value():
    working = tk.render(UPSTREAM, SHARED) + "6. Also see `docs/policy.md`.\n"
    _, refused = tk.unrender(UPSTREAM, SHARED, working)
    assert [r.line for r in refused] == [7]
