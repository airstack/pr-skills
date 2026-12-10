"""aos-skills-update.py plan, run and bootstrap (#88), against a fixture upstream with two tags (a file:// remote).

The fixture's new tag ships copies of the real update and migrate scripts, so `run` and `bootstrap` drive the real
new tree: its aos-skills-migrate.py after the merge, and its `check` as the verify step.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from test_aos_skills_update import ENV, LOCK, SK, TOOL, git, write

PROTOCOL = Path(__file__).resolve().parents[1]
SCRIPTS_REL = f"{SK}/pr-protocol/scripts"
SHIPPED = ("aos-skills-update.py", "aos-skills-migrate.py", "aos_env.py", "aos_migrate.py", "aos_tokens.py")
A = f"{SK}/pr-a/SKILL.md"
A1 = "# A\n\n1. Run the suite per `docs/agents/testing.md`.\n2. two\n3. three\n4. four\n5. five\n"
A2 = "# A\n\n1. Run the suite per {{AOS_DOC_TESTING}}.\n2. two\n3. three\n4. four\n5. FIVE\n"
CHANGELOG = """# Changelog

## v0.2.0 — 2026-12-09
### Breaking
- Config moved.
### Fixed
- A fix (#1)

## v0.1.0 — 2026-01-01
- First tag.
"""
MIGRATION = """# Migration

## v0.2.0
- auto: 0001-config-dir
- manual: change a wrapper.

## v0.1.0
- none
"""
OLD_ENV = ".aos-pr-skills.env"
OLD_LOCK = ".aos-pr-skills.lock"
NEW_MIGRATE = f"{SCRIPTS_REL}/aos-skills-migrate.py"
NEW_CHECK = f"{SCRIPTS_REL}/aos-skills-update.py check"


def tag(up: Path, name: str, files: dict[str, str], ship: bool = False) -> None:
    for rel in git(up, "ls-files").splitlines():
        (up / rel).unlink()
    for rel, text in files.items():
        write(up, rel, text)
    if ship:
        (up / SCRIPTS_REL).mkdir(parents=True, exist_ok=True)
        for name_ in SHIPPED:
            shutil.copy2(PROTOCOL / "scripts" / name_, up / SCRIPTS_REL / name_)
        shutil.copytree(PROTOCOL / "migrations", up / f"{SK}/pr-protocol/migrations",
                        ignore=shutil.ignore_patterns("__pycache__"))  # fmt: skip
    git(up, "add", "-A")
    git(up, "commit", "-q", "-m", name)
    git(up, "tag", "-a", name, "-m", name)


@pytest.fixture
def up(tmp_path, monkeypatch):
    for k in ("AOS_PR_SKILLS_ENV", "AOS_DIR", "AOS_SKILLS_LOCK", "AOS_SKILLS_UPSTREAM", "AOS_SKILLS_LOCAL_EDITS",
              "AOS_MIGRATIONS_DIR", "AOS_SKILLS_PREVIEW_CMD", "AOS_SKILLS_UPDATE_CMD", "AOS_SKILLS_VERIFY_CMD"):  # fmt: skip
        monkeypatch.delenv(k, raising=False)
    up = tmp_path / "upstream"
    up.mkdir()
    git(up, "init", "-q", "-b", "main")
    # v0.1.x: no CHANGELOG.md, no doc tokens, no migrate script. The new tag ships all three.
    tag(up, "v0.1.0", {A: A1})
    tag(up, "v0.2.0", {A: A2, "CHANGELOG.md": CHANGELOG, "MIGRATION.md": MIGRATION}, ship=True)
    return up


def url(up: Path) -> str:
    return f"file://{up}"


def tool(cwd: Path, *args: str, script: Path = TOOL, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(script), *args], cwd=cwd, capture_output=True, text=True, timeout=120,
                          env={**os.environ, **(env or {})})  # fmt: skip


def lines(p: subprocess.CompletedProcess, *prefixes: str) -> list[str]:
    return [ln for ln in p.stdout.splitlines() if ln.startswith(prefixes)]


@pytest.fixture
def repo(up, tmp_path):
    """A repo in the new layout at v0.1.0, committed. AOS_DOC_TESTING is pinned, so no migration is needed."""
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    write(repo, ENV, f'AOS_SKILLS_UPSTREAM="{url(up)}"\nAOS_DOC_TESTING="docs/agents/testing.md"\n')
    write(repo, ".aos-pr-skills/.gitignore", "state/\nconfig/*.local.*\n")
    write(repo, "docs/agents/testing.md", "# Testing\n")
    p = tool(repo, "merge", "v0.1.0")
    assert p.returncode == 0, p.stdout + p.stderr
    commit(repo)
    return repo


def commit(repo: Path) -> None:
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "x")


def steps(p: subprocess.CompletedProcess) -> list[str]:
    return lines(p, "STEP|", "RESULT|")


# plan


def test_plan_writes_nothing_and_prints_from_to_notes_and_steps(repo):
    before = git(repo, "status", "--porcelain", "--ignored")
    p = tool(repo, "plan")
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.splitlines() == [
        "FROM|v0.1.0",
        "TO|v0.2.0",  # the newest tag
        "CHANGELOG|v0.2.0|### Breaking",
        "CHANGELOG|v0.2.0|- Config moved.",
        "CHANGELOG|v0.2.0|### Fixed",
        "CHANGELOG|v0.2.0|- A fix (#1)",
        "MIGRATION|v0.2.0|- auto: 0001-config-dir",
        "MIGRATION|v0.2.0|- manual: change a wrapper.",
        f"RUN|preview|{TOOL} preview v0.2.0",
        f"RUN|update|{TOOL} merge v0.2.0",
        f"RUN|migrate|{NEW_MIGRATE}",
        f"RUN|verify|{NEW_CHECK}",
    ]
    # Only the upstream cache, in the ignored state dir, is new.
    after = set(git(repo, "status", "--porcelain", "--ignored").splitlines()) - set(before.splitlines())
    assert after <= {"!! .aos-pr-skills/state/"}, after
    assert "tag v0.1.0\n" in (repo / LOCK).read_text()


def test_plan_slices_the_notes_after_from_up_to_to(up, repo):
    tag(up, "v0.3.0", {A: A2, "CHANGELOG.md": CHANGELOG.replace("# Changelog\n", "# Changelog\n\n## v0.3.0\n- three\n"),
                       "MIGRATION.md": "# Migration\n\n## v0.3.0\n- auto: none\n\n" + MIGRATION.split("\n", 2)[2]})  # fmt: skip
    p = tool(repo, "plan", "v0.3.0")
    assert lines(p, "CHANGELOG|") == [
        "CHANGELOG|v0.3.0|- three",
        "CHANGELOG|v0.2.0|### Breaking",
        "CHANGELOG|v0.2.0|- Config moved.",
        "CHANGELOG|v0.2.0|### Fixed",
        "CHANGELOG|v0.2.0|- A fix (#1)",
    ]
    assert lines(p, "MIGRATION|") == [
        "MIGRATION|v0.3.0|- auto: none",
        "MIGRATION|v0.2.0|- auto: 0001-config-dir",
        "MIGRATION|v0.2.0|- manual: change a wrapper.",
    ]
    # Up to TO only: the v0.3.0 section is not in an update to v0.2.0, though v0.3.0 exists.
    p = tool(repo, "plan", "v0.2.0")
    assert "CHANGELOG|v0.3.0|- three" not in p.stdout and "CHANGELOG|v0.2.0|- Config moved." in p.stdout


def test_plan_to_a_tag_with_no_changelog_says_none(repo):
    p = tool(repo, "plan", "v0.1.0")
    assert p.returncode == 0, p.stdout
    assert lines(p, "CHANGELOG|", "MIGRATION|") == [
        "CHANGELOG|none|no CHANGELOG.md at v0.1.0",
        "MIGRATION|none|no MIGRATION.md at v0.1.0",
    ]


def test_plan_with_no_lock_is_from_none(up, tmp_path):
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    git(fresh, "init", "-q", "-b", "main")
    write(fresh, ENV, f'AOS_SKILLS_UPSTREAM="{url(up)}"\n')
    p = tool(fresh, "plan", "v0.2.0")
    assert p.returncode == 0, p.stdout
    assert p.stdout.splitlines()[:2] == ["FROM|none", "TO|v0.2.0"]
    assert "CHANGELOG|v0.1.0|- First tag." in p.stdout  # from none: every section up to TO


def test_an_unknown_tag_is_a_broken_read(repo):
    p = tool(repo, "plan", "v9.9.9")
    assert p.returncode == 2 and "ERROR|no-tag|tag=v9.9.9" in p.stdout


# run


def test_run_runs_each_step_in_order_and_ends_ok(repo):
    write(repo, A, A1.replace("2. two", "2. TWO, ours"))
    p = tool(repo, "run")
    assert p.returncode == 0, p.stdout + p.stderr
    assert steps(p) == [
        f"STEP|preview|ok|{TOOL} preview v0.2.0",
        f"STEP|update|ok|{TOOL} merge v0.2.0",
        f"STEP|migrate|ok|{NEW_MIGRATE}",
        f"STEP|verify|ok|{NEW_CHECK}",
        "RESULT|ok",
    ]
    out = p.stdout
    assert out.index("RUN|verify|") < out.index("PREVIEW|") < out.index("STEP|preview|") < out.index("STEP|update|")
    assert "MIGRATE|none" in out and "DONE|check tag=v0.2.0" in out
    assert (repo / A).read_text() == "# A\n\n1. Run the suite per `docs/agents/testing.md`.\n2. TWO, ours\n3. three\n" \
                                     "4. four\n5. FIVE\n"  # fmt: skip
    assert (repo / NEW_MIGRATE).is_file()  # the migrate step ran the new tree's script, which v0.1.0 did not have
    assert "tag v0.2.0\n" in (repo / LOCK).read_text()


def test_a_fresh_install_runs(up, tmp_path):
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    git(fresh, "init", "-q", "-b", "main")
    write(fresh, ENV, f'AOS_SKILLS_UPSTREAM="{url(up)}"\nAOS_DOC_TESTING="docs/testing.md"\n')
    write(fresh, "docs/testing.md", "# Testing\n")
    p = tool(fresh, "run", "v0.2.0")
    assert p.returncode == 0, p.stdout + p.stderr
    assert "MIGRATE|applied|0001-config-dir|repo|" in p.stdout  # it writes .aos-pr-skills/.gitignore
    assert (fresh / ".aos-pr-skills/.gitignore").is_file() and steps(p)[-1] == "RESULT|ok"


def test_run_stops_at_preview_and_writes_nothing(repo):
    # A refused token value stops the built-in preview (exit 1) before the merge writes anything.
    (repo / ENV).write_text((repo / ENV).read_text().replace("testing.md", "testing.md#Which"))
    lock = (repo / LOCK).read_text()
    p = tool(repo, "run", "v0.2.0")
    assert p.returncode == 1, p.stdout + p.stderr
    assert "TOKEN|refused|AOS_DOC_TESTING|" in p.stdout
    assert steps(p) == [
        "STEP|preview|failed|rc=1",
        "RESULT|stopped|preview|fix what the preview printed, then run aos-skills-update.py run v0.2.0",
    ]
    assert (repo / LOCK).read_text() == lock and (repo / A).read_text() == A1


def test_run_stops_at_update_on_a_conflict_and_a_second_run_finishes(repo):
    write(repo, A, A1.replace("5. five", "5. five, ours"))
    p = tool(repo, "run")
    assert p.returncode == 1, p.stdout + p.stderr
    assert f"CONFLICT|path={A}" in p.stdout
    assert steps(p)[-2:] == [
        "STEP|update|failed|rc=1",
        "RESULT|stopped|update|resolve each CONFLICT file and fix what the update printed, then run "
        "aos-skills-update.py run v0.2.0",
    ]
    assert "STEP|migrate" not in p.stdout
    write(repo, A, A1.replace("5. five", "5. FIVE, ours"))  # resolved by hand
    again = tool(repo, "run", "v0.2.0")
    assert again.returncode == 0, again.stdout + again.stderr
    # FROM comes from the lock at HEAD, so the resumed run's plan lines are still the update's (#100 review).
    assert lines(again, "FROM|") == ["FROM|v0.1.0"] and "CHANGELOG|v0.2.0|- Config moved." in again.stdout
    assert steps(again)[-1] == "RESULT|ok"


def test_a_second_run_with_the_markers_left_in_stops_at_verify(repo):
    # The merge writes the lock at the new tag even on a conflict: a second merge against the old base would merge the
    # marker file again. So the resumed run finds nothing to merge, and verify (check) stops on the markers.
    write(repo, A, A1.replace("5. five", "5. five, ours"))
    assert tool(repo, "run").returncode == 1
    again = tool(repo, "run")
    assert again.returncode == 1, again.stdout + again.stderr
    assert f"CONFLICT|path={A} state=markers line=" in again.stdout
    assert steps(again)[-2:] == [
        "STEP|verify|failed|rc=1",
        "RESULT|stopped|verify|fix each line the verify step printed, then run aos-skills-update.py run v0.2.0",
    ]


def test_plan_takes_from_the_committed_lock(repo):
    assert tool(repo, "merge", "v0.2.0").returncode == 0  # the working lock names v0.2.0; HEAD's names v0.1.0
    p = tool(repo, "plan")
    assert lines(p, "FROM|", "TO|") == ["FROM|v0.1.0", "TO|v0.2.0"]
    commit(repo)
    assert lines(tool(repo, "plan"), "FROM|") == ["FROM|v0.2.0"]


def migrations(tmp_path: Path, body: str) -> Path:
    d = tmp_path / "migrations"
    write(d, "0001-test.py", body)
    return d


def test_run_stops_at_migrate_on_a_refusal(repo, tmp_path):
    d = migrations(tmp_path, "import aos_migrate\ndef repo_needed(root): return True\n"
                             "def repo_apply(root): raise aos_migrate.Refused('fix it by hand')\n")  # fmt: skip
    p = tool(repo, "run", env={"AOS_MIGRATIONS_DIR": str(d)})
    assert p.returncode == 1, p.stdout + p.stderr
    assert "MIGRATE|refused|0001-test|repo|fix it by hand" in p.stdout
    assert steps(p)[-2:] == [
        "STEP|migrate|failed|rc=1",
        "RESULT|stopped|migrate|do what the MIGRATE line says, then run aos-skills-update.py run v0.2.0",
    ]


def test_a_broken_migration_stops_run_with_exit_2(repo, tmp_path):
    d = migrations(tmp_path, "def repo_needed(root): raise ValueError('oops')\ndef repo_apply(root): return ''\n")
    p = tool(repo, "run", env={"AOS_MIGRATIONS_DIR": str(d)})
    assert p.returncode == 2, p.stdout + p.stderr
    assert steps(p)[-2:] == [
        "STEP|migrate|failed|rc=2",
        "RESULT|stopped|migrate|fix the error the migrate step printed, then run aos-skills-update.py run v0.2.0",
    ]


def test_run_stops_at_verify_on_a_missing_ref(repo):
    (repo / "docs/agents/testing.md").unlink()
    p = tool(repo, "run")
    assert p.returncode == 1, p.stdout + p.stderr
    assert "REF|missing|AOS_DOC_TESTING|docs/agents/testing.md" in p.stdout
    assert steps(p)[-2:] == [
        "STEP|verify|failed|rc=1",
        "RESULT|stopped|verify|fix each line the verify step printed, then run aos-skills-update.py run v0.2.0",
    ]


def test_run_on_the_old_layout_says_bootstrap(repo):
    (repo / LOCK).rename(repo / OLD_LOCK)
    p = tool(repo, "run")
    assert p.returncode == 2, p.stdout
    assert lines(p, "FROM|") == ["FROM|v0.1.0"]
    assert "ERROR|old-layout|path=.aos-pr-skills.lock fix=run aos-skills-update.py bootstrap" in p.stdout
    assert lines(p, "RESULT|")[0].startswith("RESULT|stopped|preview|")  # the built-in preview is a dry merge


# repo overrides


def overrides(repo: Path, **cmds: str) -> None:
    env = repo / ENV
    env.write_text(env.read_text() + "".join(f'AOS_SKILLS_{k}_CMD="{v}"\n' for k, v in cmds.items()))
    commit(repo)


def test_overrides_replace_their_steps_and_get_the_tag(repo):
    overrides(repo, PREVIEW="echo preview {tag} >> steps.log", UPDATE="echo update {tag} >> steps.log",
              VERIFY="echo verify >> steps.log")  # fmt: skip
    p = tool(repo, "plan")
    assert lines(p, "RUN|") == [
        "RUN|preview|echo preview v0.2.0 >> steps.log",
        "RUN|update|echo update v0.2.0 >> steps.log",
        f"RUN|migrate|{NEW_MIGRATE}",  # migrate has no override
        "RUN|verify|echo verify >> steps.log",
    ]
    p = tool(repo, "run")
    # The wrapper did not install the new tree, so the migrate step has no script: a broken read.
    assert p.returncode == 2, p.stdout + p.stderr
    assert (repo / "steps.log").read_text() == "preview v0.2.0\nupdate v0.2.0\n"
    assert f"ERROR|no-script|path={repo.resolve() / NEW_MIGRATE}" in p.stdout
    assert steps(p)[-1].startswith("RESULT|stopped|migrate|fix the error the migrate step printed")
    assert "tag v0.1.0\n" in (repo / LOCK).read_text()  # the built-in merge never ran


def test_an_update_wrapper_can_call_the_built_in_merge(repo):
    overrides(repo, UPDATE=f"{sys.executable} {TOOL} merge {{tag}} && echo wrapped >> steps.log",
              VERIFY="exit 1")  # fmt: skip
    p = tool(repo, "run")
    assert p.returncode == 1, p.stdout + p.stderr
    assert (repo / "steps.log").read_text() == "wrapped\n" and "tag v0.2.0\n" in (repo / LOCK).read_text()
    assert steps(p)[-2:] == [
        "STEP|verify|failed|rc=1",
        "RESULT|stopped|verify|fix each line the verify step printed, then run aos-skills-update.py run v0.2.0",
    ]


def test_an_override_exit_other_than_1_is_a_broken_read(repo):
    overrides(repo, PREVIEW="exit 3")
    p = tool(repo, "run")
    assert p.returncode == 2, p.stdout
    assert steps(p) == [
        "STEP|preview|failed|rc=3",
        "RESULT|stopped|preview|fix the error the preview step printed, then run aos-skills-update.py run v0.2.0",
    ]


# bootstrap


@pytest.fixture
def old(up, tmp_path):
    return make_old(up, tmp_path)


def make_old(up: Path, tmp_path: Path, env_committed: bool = True) -> tuple[Path, Path]:
    """A v0.1.x repo: root env (committed or ignored) and lock committed, state in .aos/, a local edit near a cite.
    Returns the update worktree and a clone of the new tag, as install.md has it."""
    a = tmp_path / "a"
    a.mkdir()
    git(a, "init", "-q", "-b", "main")
    write(a, ENV, f'AOS_SKILLS_UPSTREAM="{url(up)}"\n')
    assert tool(a, "merge", "v0.1.0").returncode == 0
    (a / ENV).rename(a / OLD_ENV)
    (a / LOCK).rename(a / OLD_LOCK)
    shutil.rmtree(a / ".aos-pr-skills")
    assert "token " not in (a / OLD_LOCK).read_text()  # a v0.1.x lock
    write(a, ".gitignore", ".aos/\n" + ("" if env_committed else f"{OLD_ENV}\n"))
    write(a, "docs/agents/testing.md", "# Testing\n")
    write(a, A, A1.replace("1. Run the suite per", "1. First, run the suite per"))
    commit(a)
    write(a, ".aos/pr-1/handoff.md", "a running seat's state\n")
    wt = tmp_path / "a-update"
    git(a, "worktree", "add", "-q", "-b", "update", str(wt))
    clone = tmp_path / "clone"
    git(tmp_path, "clone", "-q", "--depth", "1", "--branch", "v0.2.0", url(up), str(clone))
    return wt, clone / SCRIPTS_REL / "aos-skills-update.py"


def test_bootstrap_migrates_renders_merges_and_checks(old):
    wt, script = old
    p = tool(wt, "bootstrap", script=script)
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stdout.splitlines()[:2] == ["FROM|v0.1.0", "TO|v0.2.0"]  # TO: the clone's own tag
    assert lines(p, "RUN|") == [
        f"RUN|migrate-clone|{script.parent / 'aos-skills-migrate.py'}",
        f"RUN|update|{script} merge v0.2.0",
        f"RUN|migrate|{NEW_MIGRATE}",
        f"RUN|verify|{NEW_CHECK}",
    ]
    assert [s.split("|")[1] for s in lines(p, "STEP|")] == ["migrate-clone", "update", "migrate", "verify"]
    assert steps(p)[-1] == "RESULT|ok"
    assert "MIGRATE|applied|0001-config-dir|repo|" in p.stdout and "MIGRATE|applied|0002-doc-tokens|repo|" in p.stdout
    # 0001 moved the config; 0002 pinned the doc path; the merge rendered it, and kept the local edit next to the cite.
    assert not (wt / OLD_LOCK).exists() and not (wt / OLD_ENV).exists()
    env = (wt / ENV).read_text()
    assert 'AOS_DIR=".aos"' in env and 'AOS_DOC_TESTING="docs/agents/testing.md"' in env
    assert (wt / A).read_text() == A1.replace("1. Run the suite per", "1. First, run the suite per").replace(
        "5. five", "5. FIVE"
    )
    lock = (wt / LOCK).read_text()
    assert "tag v0.2.0\n" in lock and "token AOS_DOC_TESTING docs/agents/testing.md\n" in lock
    assert f" {A}\n" in "".join(ln + "\n" for ln in lock.splitlines() if ln.startswith("rendered "))
    check = tool(wt, "check", script=wt / SCRIPTS_REL / "aos-skills-update.py")
    assert check.returncode == 0, check.stdout


def test_bootstrap_runs_again_after_it_finished(old):
    wt, script = old
    assert tool(wt, "bootstrap", script=script).returncode == 0
    p = tool(wt, "bootstrap", script=script)
    assert p.returncode == 0, p.stdout + p.stderr
    assert lines(p, "FROM|") == ["FROM|v0.1.0"] and "MIGRATE|none" in p.stdout  # HEAD still has the v0.1.x lock


def test_bootstrap_stops_at_migrate_clone(old, tmp_path):
    wt, script = old
    d = migrations(tmp_path, "import aos_migrate\ndef repo_needed(root): return True\n"
                             "def repo_apply(root): raise aos_migrate.Refused('no')\n")  # fmt: skip
    p = tool(wt, "bootstrap", script=script, env={"AOS_MIGRATIONS_DIR": str(d)})
    assert p.returncode == 1, p.stdout + p.stderr
    assert steps(p) == [
        "STEP|migrate-clone|failed|rc=1",
        "RESULT|stopped|migrate-clone|do what the MIGRATE line says, then run aos-skills-update.py bootstrap v0.2.0",
    ]
    assert (wt / OLD_LOCK).is_file()


def test_bootstrap_stops_at_update_on_a_conflict(old):
    wt, script = old
    write(wt, A, A1.replace("5. five", "5. five, ours"))
    p = tool(wt, "bootstrap", script=script)
    assert p.returncode == 1, p.stdout + p.stderr
    assert f"CONFLICT|path={A}" in p.stdout
    assert steps(p)[-2:] == ["STEP|update|failed|rc=1", "RESULT|stopped|update|resolve each CONFLICT file and fix "
                             "what the update printed, then run aos-skills-update.py bootstrap v0.2.0"]  # fmt: skip


def test_bootstrap_stops_at_the_new_trees_migrate(old, tmp_path):
    # The real migrations, plus one the new tree refuses only after the merge: so migrate-clone passes.
    wt, script = old
    d = tmp_path / "migrations"
    shutil.copytree(PROTOCOL / "migrations", d, ignore=shutil.ignore_patterns("__pycache__"))
    write(d, "0003-after.py", "import aos_migrate\nfrom pathlib import Path\n"
                              f"def repo_needed(root): return 'tag v0.2.0' in (Path(root) / '{LOCK}').read_text()\n"
                              "def repo_apply(root): raise aos_migrate.Refused('no')\n")  # fmt: skip
    p = tool(wt, "bootstrap", script=script, env={"AOS_MIGRATIONS_DIR": str(d)})
    assert p.returncode == 1, p.stdout + p.stderr
    assert [s.split("|")[1:3] for s in lines(p, "STEP|")] == [
        ["migrate-clone", "ok"],
        ["update", "ok"],
        ["migrate", "failed"],
    ]
    assert lines(p, "RESULT|")[0].startswith("RESULT|stopped|migrate|")


def test_bootstrap_stops_at_verify(old):
    # No old doc path to pin: the skills cite the policy/ default, which the repo has not written yet.
    wt, script = old
    (wt / "docs/agents/testing.md").unlink()
    write(wt, A, A1)  # no local edit on the cite line: the new default path would conflict with it
    commit(wt)
    p = tool(wt, "bootstrap", script=script)
    assert p.returncode == 1, p.stdout + p.stderr
    assert "REF|missing|AOS_DOC_TESTING|.aos-pr-skills/policy/testing.md" in p.stdout
    assert steps(p)[-2:] == ["STEP|verify|failed|rc=1", "RESULT|stopped|verify|fix each line the verify step "
                             "printed, then run aos-skills-update.py bootstrap v0.2.0"]  # fmt: skip


def test_bootstrap_reads_a_gitignored_old_env_from_the_primary_checkout(up, tmp_path):
    # The worktree has no root env: the upstream comes from the primary's. The machine part copies it, so the merge
    # reads it too. 0002 refuses to pin into a gitignored env file, so the repo here has no old doc path.
    wt, script = make_old(up, tmp_path, env_committed=False)
    assert not (wt / OLD_ENV).exists()
    git(wt, "rm", "-q", "docs/agents/testing.md")
    git(wt, "commit", "-q", "-m", "no old doc path")
    write(wt, A, A1)
    p = tool(wt, "bootstrap", script=script)
    assert lines(p, "FROM|", "TO|") == ["FROM|v0.1.0", "TO|v0.2.0"]
    assert "MIGRATE|applied|0001-config-dir|machine|" in p.stdout
    assert [s.split("|")[1:3] for s in lines(p, "STEP|")][:2] == [["migrate-clone", "ok"], ["update", "ok"]]
    assert "tag v0.2.0\n" in (wt / LOCK).read_text()


def test_bootstrap_with_an_ignored_env_stops_for_the_doc_pins_and_goes_on_after(up, tmp_path):
    # 0002 cannot pin into a gitignored env file: it refuses and names the lines. Each machine adds them; a rerun goes on.
    wt, script = make_old(up, tmp_path, env_committed=False)
    p = tool(wt, "bootstrap", script=script)
    assert p.returncode == 1, p.stdout + p.stderr
    assert 'MIGRATE|refused|0002-doc-tokens|repo|' in p.stdout and 'AOS_DOC_TESTING="docs/agents/testing.md"' in p.stdout
    assert steps(p)[-2] == "STEP|migrate-clone|failed|rc=1"
    env = tmp_path / "a" / ENV  # the machine part copied the ignored env into the primary checkout
    env.write_text(env.read_text() + 'AOS_DOC_TESTING="docs/agents/testing.md"\n')
    again = tool(wt, "bootstrap", script=script)
    assert again.returncode == 0, again.stdout + again.stderr
    assert steps(again)[-1] == "RESULT|ok"
    assert "token AOS_DOC_TESTING docs/agents/testing.md\n" in (wt / LOCK).read_text()


def test_bootstrap_refuses_a_tag_that_is_not_the_clones(old):
    wt, script = old
    p = tool(wt, "bootstrap", "v0.1.0", script=script)
    assert p.returncode == 2 and "ERROR|tag-mismatch|clone=v0.2.0 tag=v0.1.0" in p.stdout
    assert "STEP|" not in p.stdout and (wt / OLD_LOCK).is_file()


def test_bootstrap_from_a_clone_with_no_tag_needs_a_tag(old):
    wt, script = old
    git(script.parents[4], "tag", "-d", "v0.2.0")
    p = tool(wt, "bootstrap", script=script)
    assert p.returncode == 2 and "ERROR|no-clone-tag|" in p.stdout and "STEP|" not in p.stdout
    p = tool(wt, "bootstrap", "v0.2.0", script=script)
    assert p.returncode == 0, p.stdout + p.stderr


def test_a_section_heading_is_its_whole_version():
    import importlib.util

    spec = importlib.util.spec_from_file_location("aos_skills_update_flow_mod", TOOL)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod  # dataclasses look the module up
    spec.loader.exec_module(mod)
    text = "## v0.2.10 — d\n- ten\n## v0.2.0-rc1\n- rc\n## v0.2.1\n- one\n"
    assert mod.sections(text) == [("v0.2.10", ["- ten"]), ("v0.2.1", ["- one"])]
    assert mod.version("v0.2.10") > mod.version("v0.2.1")


def test_bootstrap_with_no_lock_says_use_run(up, tmp_path):
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    git(fresh, "init", "-q", "-b", "main")
    p = tool(fresh, "bootstrap", "v0.2.0")
    assert p.returncode == 2 and "ERROR|no-lock|" in p.stdout and "fix=a fresh install uses run" in p.stdout
