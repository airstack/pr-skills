"""aos-skills-migrate.py and migration 0001-config-dir (#86), driven on fixture repos with the old root layout."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
TOOL = SCRIPTS / "aos-skills-migrate.py"
sys.path.insert(0, str(SCRIPTS))
import aos_env  # noqa: E402
import aos_migrate  # noqa: E402

ID = "0001-config-dir"
ENV = ".aos-pr-skills/config/pr-skills.env"
LOCK = ".aos-pr-skills/config/pr-skills.lock"
GITIGNORE = ".aos-pr-skills/.gitignore"
OLD_ENV = ".aos-pr-skills.env"
OLD_LOCK = ".aos-pr-skills.lock"
LOCK_TEXT = "# Written by aos-skills-update.py.\nupstream x\ntag v0.1.0\ncommit 0\n"


def git(cwd: Path, *args: str) -> str:
    out = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                         cwd=cwd, check=True, capture_output=True, text=True)  # fmt: skip
    return out.stdout.strip()


def put(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def migrate(cwd: Path, *args: str, migrations: Path | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ, **({"AOS_MIGRATIONS_DIR": str(migrations)} if migrations else {})}
    return subprocess.run([sys.executable, str(TOOL), *args], cwd=cwd, env=env, capture_output=True, text=True,
                          timeout=60)  # fmt: skip


def lines(p: subprocess.CompletedProcess) -> list[str]:
    # One fact per line: a reason with a newline in it would split a MIGRATE| line (#87).
    stray = [ln for ln in p.stdout.splitlines() if not ln.startswith("MIGRATE|")]
    assert not stray, f"stdout lines that are not MIGRATE| lines: {stray}"
    return p.stdout.splitlines()


def ignored(root: Path) -> set[str]:
    """Every gitignored file in `root`, relative."""
    out = git(root, "ls-files", "--others", "--ignored", "--exclude-standard")
    return set(out.splitlines())


@pytest.fixture(autouse=True)
def _no_settings(monkeypatch):
    for k in ("AOS_PR_SKILLS_ENV", "AOS_DIR", "AOS_SKILLS_LOCK", "AOS_MIGRATIONS_DIR"):
        monkeypatch.delenv(k, raising=False)


@pytest.fixture
def origin(tmp_path):
    bare = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", "-b", "main", str(bare))
    return bare


def clone(origin: Path, path: Path) -> Path:
    git(path.parent, "clone", "-q", str(origin), str(path))
    return path


def old_layout(origin: Path, tmp_path: Path, *, env_committed: bool) -> Path:
    """Machine A's primary checkout of a v0.1.x repo: root lock, root env (committed or ignored), state in `.aos/`."""
    a = clone(origin, tmp_path / "a")
    ignore = ".aos/\nCLAUDE.local.md\n" + ("" if env_committed else f"{OLD_ENV}\n")
    put(a / ".gitignore", ignore)
    put(a / OLD_LOCK, LOCK_TEXT)
    put(a / OLD_ENV, 'AOS_BASE_BRANCH="main"\n')
    put(a / "README.md", "repo\n")
    git(a, "add", "-A")
    git(a, "commit", "-q", "-m", "v0.1.x layout")
    git(a, "push", "-q", "origin", "main")
    put(a / ".aos" / "pr-1" / "handoff.md", "a running seat's state\n")
    put(a / "CLAUDE.local.md", "machine notes\n")
    git(a, "worktree", "add", "-q", "-b", "update", str(tmp_path / "a-update"))
    return a


def test_the_repo_part_moves_committed_files_from_a_worktree_once(origin, tmp_path):
    a = old_layout(origin, tmp_path, env_committed=True)
    wt = tmp_path / "a-update"
    before = ignored(a)

    p = migrate(wt)
    assert p.returncode == 0, p.stdout + p.stderr
    assert lines(p) == [
        f"MIGRATE|applied|{ID}|repo|moved {OLD_ENV} to {ENV}; moved {OLD_LOCK} to {LOCK}; wrote {GITIGNORE}; "
        'pinned AOS_DIR=".aos"'
    ]
    assert not (wt / OLD_ENV).exists() and not (wt / OLD_LOCK).exists()
    assert (wt / LOCK).read_text() == LOCK_TEXT
    assert (wt / ENV).read_text().splitlines()[0] == 'AOS_BASE_BRANCH="main"'
    assert 'AOS_DIR=".aos"' in (wt / ENV).read_text().splitlines()
    assert (wt / GITIGNORE).read_text().splitlines()[1:] == ["state/", "config/*.local.*"]
    status = git(wt, "status", "--porcelain")
    assert f"R  {OLD_LOCK} -> {LOCK}" in status.splitlines() and "?? .aos-pr-skills/.gitignore" in status.splitlines()
    assert (wt / ".gitignore").read_text() == ".aos/\nCLAUDE.local.md\n"  # root .gitignore left as it is

    # The pin keeps the state where running seats wrote it.
    assert aos_env.aos_dir(wt) == a.resolve() / ".aos"
    assert aos_env.config(wt)["AOS_BASE_BRANCH"] == "main"

    again = migrate(wt)
    assert again.returncode == 0 and lines(again) == ["MIGRATE|none"], again.stdout
    assert ignored(a) == before  # no gitignored file deleted (or added) in the primary checkout
    assert (a / OLD_ENV).is_file() and (a / ".aos" / "pr-1" / "handoff.md").is_file()


def test_a_repo_with_its_own_aos_dir_line_is_not_pinned(origin, tmp_path):
    a = old_layout(origin, tmp_path, env_committed=True)
    wt = tmp_path / "a-update"
    put(wt / OLD_ENV, 'AOS_DIR="var/fleet"\n')
    git(wt, "commit", "-q", "-am", "own state dir")
    p = migrate(wt, "--repo")
    assert p.returncode == 0, p.stdout
    assert "pinned" not in p.stdout
    assert (wt / ENV).read_text() == 'AOS_DIR="var/fleet"\n'
    assert aos_env.aos_dir(wt) == a.resolve() / "var" / "fleet"


def self_ignoring_state(a: Path) -> None:
    """A normal v0.1.x install: no `.aos/` line in the root `.gitignore`. The scripts wrote `*` to `.aos/.gitignore`."""
    put(a / ".aos" / ".gitignore", "*\n")
    put(a / ".aos" / "fleet" / "seats" / "s1.json", "{}\n")


def test_an_old_layout_with_a_self_ignoring_aos_is_pinned(origin, tmp_path):
    # Review of #94 (blocker): the pin follows the old layout, not a root .gitignore line.
    a = clone(origin, tmp_path / "a")
    put(a / ".gitignore", "__pycache__/\n")
    put(a / OLD_ENV, 'AOS_BASE_BRANCH="main"\n')
    put(a / OLD_LOCK, LOCK_TEXT)
    git(a, "add", "-A")
    git(a, "commit", "-q", "-m", "v0.1.x layout, no .aos line")
    self_ignoring_state(a)
    git(a, "worktree", "add", "-q", "-b", "update", str(tmp_path / "a-update"))
    wt = tmp_path / "a-update"
    before = ignored(a)
    p = migrate(wt)
    assert p.returncode == 0, p.stdout + p.stderr
    assert lines(p) == [f"MIGRATE|applied|{ID}|repo|moved {OLD_ENV} to {ENV}; moved {OLD_LOCK} to {LOCK}; "
                        f'wrote {GITIGNORE}; pinned AOS_DIR=".aos"']  # fmt: skip
    assert aos_env.aos_dir(wt) == a.resolve() / ".aos"
    assert ignored(a) == before and git(a, "status", "--porcelain") == ""
    assert migrate(wt).stdout.strip() == "MIGRATE|none"


def test_a_gitignored_env_with_a_self_ignoring_aos_is_pinned_in_the_copy(origin, tmp_path):
    a = clone(origin, tmp_path / "a")
    put(a / ".gitignore", f"{OLD_ENV}\n")
    put(a / OLD_LOCK, LOCK_TEXT)
    git(a, "add", "-A")
    git(a, "commit", "-q", "-m", "v0.1.x layout, env ignored, no .aos line")
    put(a / OLD_ENV, 'AOS_BASE_BRANCH="main"\n')
    self_ignoring_state(a)
    p = migrate(a, "--machine")
    assert lines(p) == [f'MIGRATE|applied|{ID}|machine|copied {OLD_ENV} to {ENV}; pinned AOS_DIR=".aos"'], p.stdout
    assert aos_env.aos_dir(a) == a.resolve() / ".aos"


def test_a_fresh_install_only_gets_the_gitignore(origin, tmp_path):
    fresh = clone(origin, tmp_path / "fresh")
    p = migrate(fresh)
    assert lines(p) == [f"MIGRATE|applied|{ID}|repo|wrote {GITIGNORE}"], p.stdout
    assert migrate(fresh).stdout.strip() == "MIGRATE|none"


def test_a_lock_a_setting_names_stays_where_it_is(origin, tmp_path):
    old_layout(origin, tmp_path, env_committed=True)
    wt = tmp_path / "a-update"
    put(wt / OLD_ENV, 'AOS_SKILLS_LOCK="var/skills.lock"\n')
    put(wt / "var" / "skills.lock", LOCK_TEXT)
    git(wt, "rm", "-q", OLD_LOCK)
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "own lock path")
    p = migrate(wt, "--repo")
    assert p.returncode == 0, p.stdout
    assert (wt / "var" / "skills.lock").is_file() and not (wt / LOCK).exists()
    assert aos_env.lock_file(wt) == wt.resolve() / "var" / "skills.lock"


def test_both_old_and_new_files_is_a_refusal(origin, tmp_path):
    old_layout(origin, tmp_path, env_committed=True)
    wt = tmp_path / "a-update"
    put(wt / ENV, 'AOS_BASE_BRANCH="main"\n')
    p = migrate(wt, "--repo")
    assert p.returncode == 1, p.stdout
    assert lines(p) == [f"MIGRATE|refused|{ID}|repo|both {OLD_ENV} and {ENV} exist: keep one, git rm the other, "
                        "then run it again"]  # fmt: skip
    assert (wt / OLD_ENV).is_file()


def test_outside_a_checkout_is_a_broken_read(tmp_path):
    p = migrate(tmp_path)
    assert p.returncode == 2 and lines(p)[0].startswith("MIGRATE|error|-|-|"), p.stdout


def test_a_teammate_who_pulls_the_update_gets_the_machine_part(origin, tmp_path):
    # Machine A makes the update PR in a worktree. Teammate B pulls it. Each has its own gitignored root env.
    a = old_layout(origin, tmp_path, env_committed=False)
    b = clone(origin, tmp_path / "b")
    put(b / OLD_ENV, 'AOS_BASE_BRANCH="main"\nAOS_PROJECT="b/1"\n')
    put(b / ".aos" / "pr-2" / "handoff.md", "b's state\n")
    a_before, b_before = ignored(a), ignored(b)
    wt = tmp_path / "a-update"

    p = migrate(wt)
    assert p.returncode == 0, p.stdout + p.stderr
    assert lines(p) == [
        f"MIGRATE|applied|{ID}|repo|moved {OLD_LOCK} to {LOCK}; wrote {GITIGNORE}",
        f"MIGRATE|applied|{ID}|machine|copied {OLD_ENV} to {ENV}; pinned AOS_DIR=\".aos\"",
    ]
    assert not (wt / ENV).exists()  # the env is machine-local: the update PR does not carry it
    assert (wt / GITIGNORE).read_text().splitlines()[-1] == "config/pr-skills.env"
    assert (a / ENV).read_text() == 'AOS_BASE_BRANCH="main"\n' + (
        "# Pinned by migration 0001-config-dir: the state dir stays where it was.\n" + 'AOS_DIR=".aos"\n'
    )
    assert (a / OLD_ENV).read_text() == 'AOS_BASE_BRANCH="main"\n'  # copied, not moved
    assert migrate(wt).stdout.strip() == "MIGRATE|none"

    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "update pr-skills")
    git(wt, "push", "-q", "origin", "update:main")
    git(a, "merge", "-q", "--ff-only", "update")
    assert ignored(a) == a_before | {ENV}  # nothing deleted; the copy is ignored, so the primary stays clean
    assert git(a, "status", "--porcelain") == ""

    git(b, "pull", "-q", "--ff-only")
    assert not (b / ENV).exists()
    mb = migrate(b, "--machine")
    assert mb.returncode == 0, mb.stdout + mb.stderr
    assert lines(mb) == [f"MIGRATE|applied|{ID}|machine|copied {OLD_ENV} to {ENV}; pinned AOS_DIR=\".aos\""]
    assert aos_env.config(b) == {"AOS_BASE_BRANCH": "main", "AOS_PROJECT": "b/1", "AOS_DIR": ".aos"}
    assert aos_env.aos_dir(b) == b.resolve() / ".aos"
    assert git(b, "check-ignore", ".aos/pr-2/handoff.md") == ".aos/pr-2/handoff.md"  # .aos/ stays ignored
    assert ignored(b) == b_before | {ENV}
    assert git(b, "status", "--porcelain") == ""
    assert migrate(b, "--machine").stdout.strip() == "MIGRATE|none"


def test_the_machine_part_never_overwrites(origin, tmp_path):
    a = old_layout(origin, tmp_path, env_committed=False)
    put(a / ENV, 'AOS_BASE_BRANCH="mine"\n')
    p = migrate(a, "--machine")
    assert lines(p) == ["MIGRATE|none"], p.stdout
    assert (a / ENV).read_text() == 'AOS_BASE_BRANCH="mine"\n'


def test_the_framework_runs_parts_in_id_order_and_stops_at_a_refusal(tmp_path):
    put(tmp_path / "0002-b.py", "def repo_needed(root): return True\n"
        "def repo_apply(root):\n    import aos_migrate\n    raise aos_migrate.Refused('no')\n")  # fmt: skip
    put(tmp_path / "0001-a.py", "def machine_needed(p): return True\ndef machine_apply(p): return 'x'\n")
    put(tmp_path / "helper.py", "raise SystemExit('not a migration')\n")
    found = aos_migrate.load(tmp_path)
    assert [m.id for m in found] == ["0001-a", "0002-b"]
    assert [m.has("repo") for m in found] == [False, True]
    assert aos_migrate.pending(tmp_path, "machine", found) == ["0001-a"]
    assert aos_migrate.pending(tmp_path, "repo", found) == ["0002-b"]


def test_a_lock_setting_that_names_the_old_default_path_moves_in_one_run(origin, tmp_path):
    # Review of #94: the env wrote out the old default. Both files move in one run, and the stale line goes.
    old_layout(origin, tmp_path, env_committed=True)
    wt = tmp_path / "a-update"
    put(wt / OLD_ENV, f'AOS_BASE_BRANCH="main"\nAOS_SKILLS_LOCK="{OLD_LOCK}"\n')
    git(wt, "commit", "-q", "-am", "lock path written out")
    p = migrate(wt, "--repo")
    assert p.returncode == 0, p.stdout + p.stderr
    assert f"moved {OLD_LOCK} to {LOCK}" in p.stdout and "dropped AOS_SKILLS_LOCK" in p.stdout
    assert not (wt / OLD_LOCK).exists() and (wt / LOCK).read_text() == LOCK_TEXT
    assert "AOS_SKILLS_LOCK" not in (wt / ENV).read_text()
    assert aos_env.lock_file(wt) == wt.resolve() / LOCK
    assert migrate(wt, "--repo").stdout.strip() == "MIGRATE|none"


def test_the_machine_part_copies_a_gitignored_root_lock(origin, tmp_path):
    # Review of #94: a gitignored root lock must reach its new path, or lock_file() names a missing file.
    a = clone(origin, tmp_path / "a")
    put(a / ".gitignore", f".aos/\n{OLD_ENV}\n{OLD_LOCK}\n")
    put(a / "README.md", "repo\n")
    git(a, "add", "-A")
    git(a, "commit", "-q", "-m", "v0.1.x layout, all ignored")
    put(a / OLD_ENV, 'AOS_BASE_BRANCH="main"\n')
    put(a / OLD_LOCK, LOCK_TEXT)
    git(a, "worktree", "add", "-q", "-b", "update", str(tmp_path / "a-update"))
    wt = tmp_path / "a-update"
    p = migrate(wt)
    assert p.returncode == 0, p.stdout + p.stderr
    assert lines(p) == [
        f"MIGRATE|applied|{ID}|repo|wrote {GITIGNORE}",
        f"MIGRATE|applied|{ID}|machine|copied {OLD_ENV} to {ENV}; pinned AOS_DIR=\".aos\"; "
        f"copied {OLD_LOCK} to {LOCK}",
    ]
    assert (a / LOCK).read_text() == LOCK_TEXT and (a / OLD_LOCK).read_text() == LOCK_TEXT
    assert aos_env.lock_file(wt) == a.resolve() / LOCK
    assert (wt / GITIGNORE).read_text().splitlines()[-2:] == ["config/pr-skills.env", "config/pr-skills.lock"]
    assert migrate(wt).stdout.strip() == "MIGRATE|none"


def test_a_non_utf8_root_gitignore_is_a_broken_read_not_a_traceback(origin, tmp_path):
    old_layout(origin, tmp_path, env_committed=True)
    wt = tmp_path / "a-update"
    (wt / ".gitignore").write_bytes(b".aos/\n\xff\n")
    p = migrate(wt, "--repo")
    assert p.returncode == 2, p.stdout + p.stderr
    assert lines(p)[-1].startswith(f"MIGRATE|error|{ID}|repo|UnicodeDecodeError: "), p.stdout
    assert "Traceback" not in p.stderr


def fake_migrations(tmp_path: Path, files: dict[str, str]) -> Path:
    d = tmp_path / "migrations"
    for name, text in files.items():
        put(d / name, text)
    return d


def test_the_script_stops_at_a_refusal(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    d = fake_migrations(tmp_path, {
        "0001-a.py": "import aos_migrate\ndef repo_needed(root): return True\n"
                     "def repo_apply(root): raise aos_migrate.Refused('fix it by hand')\n",
        "0002-b.py": "from pathlib import Path\ndef repo_needed(root): return not (root / 'b').exists()\n"
                     "def repo_apply(root):\n    (root / 'b').write_text('x')\n    return 'wrote b'\n",
    })  # fmt: skip
    p = migrate(repo, migrations=d)
    assert p.returncode == 1, p.stdout + p.stderr
    assert lines(p) == ["MIGRATE|refused|0001-a|repo|fix it by hand"]
    assert not (repo / "b").exists()


def test_a_part_still_needed_after_it_ran_is_a_refusal(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    d = fake_migrations(tmp_path, {"0001-a.py": "def machine_needed(p): return True\ndef machine_apply(p): return 'x'\n"})
    p = migrate(repo, "--machine", migrations=d)
    assert p.returncode == 1, p.stdout
    assert lines(p) == ["MIGRATE|refused|0001-a|machine|still needed after it ran: fix the state by hand, then run "
                        "it again"]  # fmt: skip


def test_a_bug_in_a_migration_is_a_broken_read(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    d = fake_migrations(tmp_path, {"0001-a.py": "def repo_needed(root): return True\n"
                                                "def repo_apply(root): raise ValueError('oops')\n"})  # fmt: skip
    p = migrate(repo, migrations=d)
    assert p.returncode == 2, p.stdout + p.stderr
    assert lines(p) == ["MIGRATE|error|0001-a|repo|ValueError: oops"]
    bad = fake_migrations(tmp_path / "x", {"0001-a.py": "import no_such_module\n"})
    p = migrate(repo, migrations=bad)
    assert p.returncode == 2 and lines(p)[0].startswith("MIGRATE|error|-|-|ModuleNotFoundError"), p.stdout
# --- 0002-doc-tokens (#87) ------------------------------------------------------------------------------------------

DOCS = "0002-doc-tokens"
OLD_DOCS = {
    "docs/agents/testing.md": "# Testing\n",
    "docs/agents/pr-merge.md": "# Merge\n",
    "docs/DEVELOPMENT.md": "# Development\n\n## Worktrees\n",
    "AGENTS.md": "# Agents\n",
}
PINS = [
    'AOS_DOC_TESTING="docs/agents/testing.md"',
    'AOS_DOC_PR_MERGE="docs/agents/pr-merge.md"',
    'AOS_DOC_DEVELOPMENT="docs/DEVELOPMENT.md"',
    'AOS_DOC_WORKTREES="docs/DEVELOPMENT.md#Worktrees"',
    'AOS_DOC_TREES="docs/DEVELOPMENT.md#Trees"',
    'AOS_DOC_REVIEW_FOCUS="docs/DEVELOPMENT.md#Review focus"',
    'AOS_DOC_VERSIONS="docs/DEVELOPMENT.md#Versions"',
    'AOS_DOC_DOCS_ONLY_PRS="docs/DEVELOPMENT.md#Docs-only PRs"',
]


def with_docs(origin: Path, tmp_path: Path, *, env_committed: bool = True) -> Path:
    """An old-layout repo that keeps its docs where v0.1.x cited them. Returns the update worktree."""
    old_layout(origin, tmp_path, env_committed=env_committed)
    wt = tmp_path / "a-update"
    for rel, text in OLD_DOCS.items():
        put(wt / rel, text)
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "docs where v0.1.x cites them")
    return wt


def test_0002_pins_the_old_doc_paths_once_after_0001(origin, tmp_path):
    wt = with_docs(origin, tmp_path)
    before = ignored(tmp_path / "a")
    p = migrate(wt, "--repo")
    assert p.returncode == 0, p.stdout + p.stderr
    assert [ln.split("|")[2] for ln in lines(p)] == [ID, DOCS]
    assert lines(p)[1].startswith(f"MIGRATE|applied|{DOCS}|repo|pinned AOS_DOC_TESTING=docs/agents/testing.md ")
    env = (wt / ENV).read_text().splitlines()
    assert env[0] == 'AOS_BASE_BRANCH="main"'  # the file 0001 moved, with the pins after it
    assert [ln for ln in env if ln.startswith("AOS_DOC_")] == PINS
    assert aos_env.config(wt)["AOS_DOC_REVIEW_FOCUS"] == "docs/DEVELOPMENT.md#Review focus"
    assert "AOS_DOC_PR_REVIEW" not in aos_env.config(wt)  # no old file: the policy/ default
    assert migrate(wt).stdout.strip() == "MIGRATE|none"
    assert ignored(tmp_path / "a") == before


def test_0002_is_not_needed_without_old_doc_paths(origin, tmp_path):
    fresh = clone(origin, tmp_path / "fresh")
    p = migrate(fresh)
    assert DOCS not in p.stdout, p.stdout


def test_0002_is_not_needed_for_agents_md_alone(origin, tmp_path):
    # AGENTS.md is the old path and the default of AOS_DOC_AGENTS: almost every repo has it, and it needs no pin.
    fresh = clone(origin, tmp_path / "fresh")
    put(fresh / "AGENTS.md", "# Agents\n")
    p = migrate(fresh)
    assert DOCS not in p.stdout, p.stdout
    assert "AOS_DOC_" not in (fresh / ENV).read_text() if (fresh / ENV).exists() else True


def test_0002_does_not_run_again_after_a_pin_is_deleted(origin, tmp_path):
    wt = with_docs(origin, tmp_path)
    migrate(wt, "--repo")
    env = wt / ENV
    env.write_text("".join(ln + "\n" for ln in env.read_text().splitlines() if not ln.startswith("AOS_DOC_TESTING")))
    assert migrate(wt, "--repo").stdout.strip() == "MIGRATE|none"


def test_0002_refuses_a_gitignored_env_file_and_names_the_lines(origin, tmp_path):
    wt = with_docs(origin, tmp_path, env_committed=False)
    p = migrate(wt, "--repo")
    assert p.returncode == 1, p.stdout
    refused = lines(p)[-1]
    assert refused.startswith(f"MIGRATE|refused|{DOCS}|repo|"), p.stdout
    assert 'AOS_DOC_TESTING="docs/agents/testing.md"' in refused
    assert not (wt / ENV).exists()  # the update PR cannot carry it, so nothing is written there


# --- 0003-compaction-config (#115) ------------------------------------------------------------------------------------

COMPACT = "0003-compaction-config"
CONFIG = ".aos-pr-skills/config/config.json"


def skill_md(name: str, front: str = "") -> str:
    return f"---\nname: {name}\ndescription: x\n{front}---\n\n# {name}\n"


def compaction_repo(tmp_path: Path, fronts: dict[str, str], config: dict | None) -> Path:
    """A repo whose HEAD has the old skills; the work tree has the new ones (no frontmatter), as after the merge."""
    root = tmp_path / "r"
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    for name, front in fronts.items():
        put(root / ".agents" / "skills" / name / "SKILL.md", skill_md(name, front))
    if config is not None:
        put(root / CONFIG, json.dumps(config, indent=2) + "\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "v0.2.0 skills")
    for name in fronts:
        put(root / ".agents" / "skills" / name / "SKILL.md", skill_md(name))  # the update merged the new skill
    return root


def compaction_part():
    return next(m for m in aos_migrate.load() if m.id == COMPACT)


def test_0003_keeps_a_changed_compact_point_once(tmp_path):
    root = compaction_repo(tmp_path, {
        "pr-coordinator": 'metadata:\n  aos-compact-at: "120k"\n',  # changed
        "pr-implementer": 'metadata:\n  aos-compact-at: "200k"\n  aos-compact-max: 260k # own\n',  # a max
        "pr-review-owner": 'metadata:\n  aos-compact-at: "250k"\n',  # the shipped value
        "pr-merger": 'metadata:\n  aos-compact-at: "200k"\n',  # the shipped value
    }, {"schema": 1, "roles": {}, "compaction": {"implementer": {"compactMax": "280k"}}})  # fmt: skip
    m = compaction_part()
    assert m.needed("repo", root)
    detail = m.apply("repo", root)
    assert detail == "kept coordinator.compactAt=120k implementer.compactAt=200k"
    data = json.loads((root / CONFIG).read_text())
    # The repo's own config.json value wins over the old frontmatter one; the roles stay.
    assert data["compaction"] == {"implementer": {"compactMax": "280k", "compactAt": "200k"},
                                  "coordinator": {"compactAt": "120k"}}  # fmt: skip
    assert data["roles"] == {} and not m.needed("repo", root)


def test_0003_is_not_needed_for_shipped_values_or_new_skills(tmp_path):
    root = compaction_repo(tmp_path, {"pr-coordinator": 'metadata:\n  aos-compact-at: "200k"\n',
                                      "pr-review-owner": 'metadata:\n  aos-compact-at: 250k\n'},
                           {"schema": 1, "roles": {}})  # fmt: skip
    assert not compaction_part().needed("repo", root)
    fresh = compaction_repo(tmp_path / "f", {"pr-coordinator": ""}, None)  # no frontmatter at HEAD: a new install
    assert not compaction_part().needed("repo", fresh)


def test_0003_refuses_without_a_config_json_and_names_the_entries(tmp_path):
    root = compaction_repo(tmp_path, {"pr-director": 'metadata:\n  aos-compact-at: "300k"\n'}, None)
    with pytest.raises(aos_migrate.Refused, match=r'run /pr-setup, then add .*"director": \{"compactAt": "300k"\}'):
        compaction_part().apply("repo", root)
