"""aos-skills-update.py and doc tokens (#87): render, then merge; --check on tokens and refs; --render; --unrender."""

from __future__ import annotations

import pytest
from test_aos_skills_update import ENV, LOCK, SK, git, lines, run, write

A = f"{SK}/pr-a/SKILL.md"
B = f"{SK}/pr-b/SKILL.md"
SCRIPT = f"{SK}/pr-a/run.sh"
A1 = """# A

1. Run {{AOS_DOC_TESTING}}, "Which command".
2. Cut a tree ({{AOS_DOC_WORKTREES}}).
3. three
4. Merge per {{AOS_DOC_PR_MERGE}}, "Merge economy".
5. Review per {{AOS_DOC_PR_REVIEW}}, "Review depth".
6. six
7. seven
"""
V1 = {A: A1, B: "b, per {{AOS_DOC_TESTING}}\n", SCRIPT: "echo '{{AOS_DOC_TESTING}}'\n"}
V2 = {A: A1.replace("7. seven", "7. SEVEN"), B: "b, per {{AOS_DOC_TESTING}}\nb2\n", SCRIPT: V1[SCRIPT]}
VALUES = (
    'AOS_DOC_TESTING="docs/testing.md"\n'
    'AOS_DOC_WORKTREES="docs/dev.md#Worktrees"\n'
    'AOS_DOC_PR_MERGE="docs/policy.md"\n'
    'AOS_DOC_PR_REVIEW="docs/policy.md"\n'
)
A1_RENDERED = """# A

1. Run `docs/testing.md`, "Which command".
2. Cut a tree (`docs/dev.md`, "Worktrees").
3. three
4. Merge per `docs/policy.md`, "Merge economy".
5. Review per `docs/policy.md`, "Review depth".
6. six
7. seven
"""


@pytest.fixture
def env(tmp_path, monkeypatch):
    for k in ("AOS_PR_SKILLS_ENV", "AOS_DIR", "AOS_SKILLS_LOCK", "AOS_SKILLS_UPSTREAM", "AOS_SKILLS_LOCAL_EDITS"):
        monkeypatch.delenv(k, raising=False)
    up = tmp_path / "upstream"
    up.mkdir()
    git(up, "init", "-q", "-b", "main")
    for tag, files in (("v0.1.0", V1), ("v0.2.0", V2)):
        for rel, text in files.items():
            write(up, rel, text)
        git(up, "add", "-A")
        git(up, "commit", "-q", "-m", tag)
        git(up, "tag", tag)
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    write(repo, ENV, f'AOS_SKILLS_UPSTREAM="{up}"\n' + VALUES)
    write(repo, ".aos-pr-skills/.gitignore", "state/\nconfig/*.local.*\n")
    write(repo, "docs/testing.md", "# Testing\n\n## Which command\n")
    write(repo, "docs/dev.md", "# Dev\n\n## Worktrees\n")
    write(repo, "docs/policy.md", "# Policy\n\n## Merge economy\n\n## Review depth\n")
    return up, repo


def set_env(repo, text: str) -> None:
    (repo / ENV).write_text((repo / ENV).read_text().split("AOS_DOC_", 1)[0] + text)


def test_an_install_renders_markdown_only_and_locks_the_values_and_blobs(env):
    up, repo = env
    p = run(repo, "--tag", "v0.1.0")
    assert p.returncode == 0, p.stdout + p.stderr
    assert (repo / A).read_text() == A1_RENDERED
    assert (repo / B).read_text() == "b, per `docs/testing.md`\n"
    assert (repo / SCRIPT).read_text() == V1[SCRIPT]  # a script is never rendered
    lock = (repo / LOCK).read_text()
    assert "token AOS_DOC_TESTING docs/testing.md\n" in lock
    assert "token AOS_DOC_WORKTREES docs/dev.md#Worktrees\n" in lock
    rendered = [ln.split()[2] for ln in lock.splitlines() if ln.startswith("rendered ")]
    assert rendered == [A, B]
    assert f" {A}\n" in lock.split("token ", 1)[0]  # the file line keeps the upstream blob
    c = run(repo, "--check")
    assert c.returncode == 0, c.stdout
    assert lines(c, "LOCAL|") == [] and lines(c, "REF|") == [] and lines(c, "TOKEN|") == []


def test_render_then_merge_keeps_a_local_edit_and_never_flags_a_token_line(env):
    up, repo = env
    run(repo, "--tag", "v0.1.0")
    write(repo, A, A1_RENDERED.replace("3. three", "3. three, ours"))
    p = run(repo)
    assert p.returncode == 0, p.stdout + p.stderr
    assert (repo / A).read_text() == A1_RENDERED.replace("3. three", "3. three, ours").replace("7. seven", "7. SEVEN")
    assert lines(p, "LOCAL|") == [f"LOCAL|path={A} state=merged"]
    assert lines(p, "UPDATED|") == [f"UPDATED|path={B}"]  # rendered and unedited: a clean update, not an edit
    assert lines(p, "CONFLICT|") == []
    c = run(repo, "--check")
    assert c.returncode == 0 and lines(c, "LOCAL|") == [f"LOCAL|path={A}"], c.stdout


def test_an_edit_next_to_a_cite_merges_instead_of_conflicting(env):
    up, repo = env
    run(repo, "--tag", "v0.1.0")
    write(repo, A, A1_RENDERED.replace('"Worktrees").', '"Worktrees"), then build.'))
    p = run(repo)
    assert p.returncode == 0, p.stdout
    assert (repo / A).read_text() == A1_RENDERED.replace('"Worktrees").', '"Worktrees"), then build.').replace(
        "7. seven", "7. SEVEN"
    )


def test_an_unset_key_renders_by_the_default_rule(env):
    up, repo = env
    set_env(repo, "")
    p = run(repo, "--tag", "v0.1.0")
    assert p.returncode == 0, p.stdout
    assert (repo / B).read_text() == "b, per `.aos-pr-skills/policy/testing.md`\n"
    assert "token AOS_DOC_AGENTS" not in (repo / LOCK).read_text()  # only the keys the tree uses
    c = run(repo, "--check")
    assert c.returncode == 1
    assert "REF|missing|AOS_DOC_TESTING|.aos-pr-skills/policy/testing.md" in lines(c, "REF|")


def test_check_names_a_missing_file_and_a_missing_section(env):
    up, repo = env
    run(repo, "--tag", "v0.1.0")
    (repo / "docs/testing.md").unlink()
    write(repo, "docs/dev.md", "# Dev\n\n## Trees\n")
    c = run(repo, "--check")
    assert c.returncode == 1, c.stdout
    assert lines(c, "REF|") == [
        "REF|missing|AOS_DOC_TESTING|docs/testing.md",
        "REF|missing|AOS_DOC_WORKTREES|docs/dev.md#Worktrees",
    ]


def test_check_fails_on_a_token_left_in_an_installed_file(env):
    up, repo = env
    run(repo, "--tag", "v0.1.0")
    write(repo, B, "b, per {{AOS_DOC_TESTING}}\n")
    c = run(repo, "--check")
    assert c.returncode == 1, c.stdout
    assert lines(c, "TOKEN|") == [f"TOKEN|unrendered|{B}:1"]


def test_a_section_value_on_a_file_key_is_refused(env):
    up, repo = env
    set_env(repo, VALUES.replace('"docs/testing.md"', '"docs/testing.md#Which command"'))
    p = run(repo, "--tag", "v0.1.0")
    assert p.returncode == 1, p.stdout
    assert lines(p, "TOKEN|refused|AOS_DOC_TESTING|") != []
    assert not (repo / A).exists() and not (repo / LOCK).exists()  # refused before it wrote anything
    set_env(repo, VALUES)
    run(repo, "--tag", "v0.1.0")
    set_env(repo, VALUES.replace('"docs/testing.md"', '"docs/testing.md#Which command"'))
    c = run(repo, "--check")
    assert c.returncode == 1 and lines(c, "TOKEN|refused|AOS_DOC_TESTING|") != [], c.stdout


def test_render_moves_the_cites_after_a_mapping_change_and_keeps_local_edits(env):
    up, repo = env
    run(repo, "--tag", "v0.1.0")
    write(repo, A, A1_RENDERED.replace("3. three", "3. three, ours"))
    write(repo, "docs/tests.md", "# Tests\n\n## Which command\n")
    set_env(repo, VALUES.replace('"docs/testing.md"', '"docs/tests.md"'))
    c = run(repo, "--check")
    assert c.returncode == 1 and lines(c, "TOKEN|") == ["TOKEN|stale|AOS_DOC_TESTING|run aos-skills-update.py --render"]

    p = run(repo, "--render")
    assert p.returncode == 0, p.stdout + p.stderr
    assert lines(p, "RENDERED|") == [f"RENDERED|path={A} state=merged", f"RENDERED|path={B}"]
    assert (repo / A).read_text() == A1_RENDERED.replace("3. three", "3. three, ours").replace(
        "docs/testing.md", "docs/tests.md"
    )
    assert "token AOS_DOC_TESTING docs/tests.md\n" in (repo / LOCK).read_text()
    c = run(repo, "--check")
    assert c.returncode == 0 and lines(c, "LOCAL|") == [f"LOCAL|path={A}"], c.stdout
    again = run(repo, "--render")
    assert again.returncode == 0 and "DONE|render changed=0" in again.stdout


def test_render_file_prints_one_upstream_file_and_writes_nothing(env):
    up, repo = env
    run(repo, "--tag", "v0.1.0")
    git(repo, "add", "-A")
    before = git(repo, "status", "--porcelain")
    p = run(repo, "--render", "--file", str(up / A))
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout == A1_RENDERED.replace("7. seven", "7. SEVEN")  # the upstream checkout is at v0.2.0
    assert git(repo, "status", "--porcelain") == before


def test_unrender_puts_the_tokens_back_and_keeps_two_keys_on_one_file_apart(env):
    up, repo = env
    run(repo, "--tag", "v0.1.0")
    edited = A1_RENDERED.replace("4. Merge per", "4. First, merge per").replace("5. Review per", "5. Then review per")
    write(repo, A, edited)
    p = run(repo, "--unrender", A)
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout == A1.replace("4. Merge per", "4. First, merge per").replace("5. Review per", "5. Then review per")
    assert (repo / A).read_text() == edited  # it writes nothing


def test_unrender_refuses_a_line_whose_upstream_text_changed(env):
    up, repo = env
    run(repo, "--tag", "v0.1.0")
    write(repo, A, A1_RENDERED.replace('per `docs/policy.md`, "Merge economy"', 'per `docs/merge.md`'))
    p = run(repo, "--unrender", A)
    assert p.returncode == 1, p.stdout + p.stderr
    assert p.stderr.splitlines() == [f"UNRENDER|refused|{A}:6|upstream line changed"]
    assert "4. Merge per `docs/merge.md`.\n" in p.stdout
    assert '5. Review per {{AOS_DOC_PR_REVIEW}}, "Review depth".\n' in p.stdout


def test_bad_mode_arguments_are_refused(env):
    up, repo = env
    for args in (("--file", "x"), ("--render", "--tag", "v0.1.0"), ("--check", "--render")):
        p = run(repo, *args)
        assert p.returncode == 2, (args, p.stdout, p.stderr)


def test_check_and_unrender_refuse_a_file_left_with_conflict_markers(env):
    # Review of #96: a --render conflict left markers in a skill, and --check still exited 0.
    up, repo = env
    run(repo, "--tag", "v0.1.0")
    write(repo, A, A1_RENDERED.replace('"Which command".', '"Which command", then the rest.'))
    write(repo, "docs/tests.md", "# Tests\n\n## Which command\n")
    set_env(repo, VALUES.replace('"docs/testing.md"', '"docs/tests.md"'))
    p = run(repo, "--render")
    assert p.returncode == 1 and lines(p, "CONFLICT|") == [f"CONFLICT|path={A}"], p.stdout
    marker = next(n for n, ln in enumerate((repo / A).read_text().splitlines(), 1) if ln.startswith("<<<<<<<"))

    c = run(repo, "--check")
    assert c.returncode == 1, c.stdout
    assert lines(c, "CONFLICT|") == [f"CONFLICT|path={A} state=markers line={marker}"]

    u = run(repo, "--unrender", A)
    assert u.returncode == 1, u.stdout + u.stderr
    assert u.stdout == ""
    assert u.stderr.splitlines()[0] == f"UNRENDER|refused|{A}:{marker}|conflict markers: resolve them first"
