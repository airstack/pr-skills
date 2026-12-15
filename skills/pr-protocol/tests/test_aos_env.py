from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import aos_env  # noqa: E402

ENV = ".aos-pr-skills/config/pr-skills.env"
LOCK = ".aos-pr-skills/config/pr-skills.lock"


def git(*args: str, cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


def put(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.delenv("AOS_PR_SKILLS_ENV", raising=False)
    monkeypatch.delenv("AOS_DIR", raising=False)
    monkeypatch.delenv("AOS_SKILLS_LOCK", raising=False)
    main = tmp_path / "main"
    main.mkdir()
    git("init", "-q", "-b", "main", cwd=main)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "c", cwd=main)
    git("worktree", "add", "-q", str(tmp_path / "wt"), cwd=main)
    (main / "sub").mkdir()
    return main, tmp_path / "wt"


def sh_env_file(here: Path) -> str:
    lib = SCRIPTS / "lib" / "aos-env.sh"
    out = subprocess.run(["bash", "-c", f'. "{lib}"; aos_env_file "$1"', "_", str(here)],
                         capture_output=True, text=True, check=True)  # fmt: skip
    return out.stdout.strip()


def sh_aos_dir(here: Path, aos: str) -> str:
    lib = SCRIPTS / "lib" / "aos-env.sh"
    out = subprocess.run(["bash", "-c", f'. "{lib}"; AOS_DIR="$2"; aos_dir "$1"', "_", str(here), aos],
                         capture_output=True, text=True, check=True)  # fmt: skip
    return out.stdout.strip()


def test_a_worktree_reads_the_primary_checkouts_env_when_it_has_none(repo):
    main, wt = repo
    put(main / ENV, 'AOS_X="primary"\n')
    assert aos_env.env_file(wt) == (main / ENV).resolve()
    assert aos_env.config(wt) == {"AOS_X": "primary"}
    assert Path(sh_env_file(wt)).resolve() == (main / ENV).resolve()


def test_a_worktrees_own_env_wins_over_the_primary(repo):
    main, wt = repo
    put(main / ENV, 'AOS_X="primary"\n')
    put(wt / ENV, 'AOS_X="own"\n')
    assert aos_env.config(wt) == {"AOS_X": "own"}
    assert Path(sh_env_file(wt)).resolve() == (wt / ENV).resolve()


def test_the_named_file_wins_over_both(repo, monkeypatch, tmp_path):
    main, wt = repo
    put(wt / ENV, 'AOS_X="own"\n')
    named = tmp_path / "named.env"
    named.write_text('AOS_X="named"\n')
    monkeypatch.setenv("AOS_PR_SKILLS_ENV", str(named))
    assert aos_env.config(wt) == {"AOS_X": "named"}
    assert sh_env_file(wt) == str(named)


def test_with_no_env_anywhere_the_path_is_the_checkouts_own_and_reads_empty(repo):
    main, wt = repo
    assert aos_env.env_file(wt / ".") == (wt / ENV).resolve()
    assert aos_env.config(wt) == {}
    assert Path(sh_env_file(main / "sub")).resolve() == (main / ENV).resolve()


def test_the_fleet_dir_sits_under_the_primary_checkout_from_a_worktree(repo, tmp_path):
    main, wt = repo
    assert aos_env.aos_dir(wt, {}) == main.resolve() / ".aos-pr-skills" / "state"
    assert aos_env.aos_dir(wt, {"AOS_DIR": "var/fleet"}) == main.resolve() / "var" / "fleet"
    assert aos_env.aos_dir(wt, {"AOS_DIR": str(tmp_path / "abs")}) == tmp_path / "abs"
    assert Path(sh_aos_dir(wt, ".aos")).resolve() == main.resolve() / ".aos"
    assert sh_aos_dir(wt, str(tmp_path / "abs")) == str(tmp_path / "abs")


def test_the_bash_fleet_dir_reads_aos_dir_from_the_config_file(repo):
    main, wt = repo
    put(main / ENV, 'AOS_DIR="var/fleet"\n')
    lib = SCRIPTS / "lib" / "aos-env.sh"
    out = subprocess.run(["bash", "-c", f'unset AOS_DIR; . "{lib}"; aos_dir "$1"', "_", str(wt)],
                         capture_output=True, text=True, check=True)  # fmt: skip
    assert Path(out.stdout.strip()).resolve() == main.resolve() / "var" / "fleet"


def test_the_default_state_dir_is_inside_the_config_dir_in_both_twins(repo):
    # #86: AOS_DIR defaults to .aos-pr-skills/state, under the primary checkout.
    main, wt = repo
    lib = SCRIPTS / "lib" / "aos-env.sh"
    out = subprocess.run(["bash", "-c", f'unset AOS_DIR; . "{lib}"; aos_dir "$1"', "_", str(wt)],
                         capture_output=True, text=True, check=True)  # fmt: skip
    assert Path(out.stdout.strip()).resolve() == main.resolve() / ".aos-pr-skills" / "state"
    assert aos_env.aos_dir(wt) == main.resolve() / ".aos-pr-skills" / "state"


def test_no_twin_reads_the_old_root_files(repo):
    # #86: no legacy reads. Only migration 0001-config-dir knows the old paths.
    main, wt = repo
    (main / ".aos-pr-skills.env").write_text('AOS_X="old"\nAOS_DIR="old"\n')
    (main / ".aos-pr-skills.lock").write_text("old\n")
    assert aos_env.config(wt) == {}
    assert aos_env.lock_file(wt) == (wt / LOCK).resolve()
    assert Path(sh_env_file(main)).resolve() == (main / ENV).resolve()
    assert aos_env.aos_dir(main) == main.resolve() / ".aos-pr-skills" / "state"


def test_the_lock_is_the_callers_then_the_primarys_and_the_setting_overrides(repo, monkeypatch, tmp_path):
    main, wt = repo
    assert aos_env.lock_file(wt) == (wt / LOCK).resolve()
    put(main / LOCK, "primary\n")
    assert aos_env.lock_file(wt) == (main / LOCK).resolve()
    put(wt / LOCK, "own\n")
    assert aos_env.lock_file(wt) == (wt / LOCK).resolve()
    assert aos_env.lock_file(wt, {"AOS_SKILLS_LOCK": "var/skills.lock"}) == wt.resolve() / "var" / "skills.lock"
    monkeypatch.setenv("AOS_SKILLS_LOCK", str(tmp_path / "named.lock"))
    assert aos_env.lock_file(wt, {"AOS_SKILLS_LOCK": "var/skills.lock"}) == tmp_path / "named.lock"


def test_a_gitignored_file_is_read_from_the_primary_checkout_only(repo):
    main, wt = repo
    rel = ".aos-pr-skills/config/config.local.json"
    put(wt / rel, "{}\n")
    assert aos_env.primary_file(wt, rel) == main.resolve() / rel
    assert aos_env.primary_file(main / "sub", rel) == main.resolve() / rel
    outside = main.parent / "outside"
    outside.mkdir()
    assert aos_env.primary_file(outside, rel) is None


def test_env_keys_match_aos_capitals_and_underscores_only():
    # #86: env keys match AOS_[A-Z_]+ everywhere. No digits.
    text = 'AOS_A_B="1"\nAOS_A2="2"\nAOS_a="3"\nOTHER="4"\n'
    assert dict(aos_env.LINE.findall(text)) == {"AOS_A_B": "1"}


def sh_doc(here: Path, key: str) -> str:
    lib = SCRIPTS / "lib" / "aos-env.sh"
    out = subprocess.run(["bash", "-c", f'. "{lib}"; aos_doc "$1" "$2"', "_", str(here), key],
                         capture_output=True, text=True, check=True)  # fmt: skip
    return out.stdout.strip()


def test_both_twins_name_a_doc_key_as_the_skills_render_it(repo):
    # #87: a script names a repo doc through its key: the config value, else the renderer's default rule.
    import aos_tokens

    main, wt = repo
    put(main / ENV, 'AOS_DOC_TESTING="docs/t.md"\nAOS_DOC_WORKTREES="docs/dev.md#Worktrees"\n')
    want = {
        "AOS_DOC_TESTING": "docs/t.md",
        "AOS_DOC_WORKTREES": "docs/dev.md#Worktrees",
        "AOS_DOC_ISSUE_TRACKER": ".aos-pr-skills/policy/issue-tracker.md",
        "AOS_DOC_DOCS_ONLY_PRS": ".aos-pr-skills/policy/docs-only-prs.md",
        "AOS_DOC_AGENTS": "AGENTS.md",
    }
    for key, value in want.items():
        assert aos_env.doc(wt, key) == value, key
        assert sh_doc(wt, key) == value, key
    for key in aos_tokens.KEYS:
        assert sh_doc(wt, key) == aos_env.doc(wt, key) == (want.get(key) or aos_tokens.default(key)), key


@pytest.fixture
def separate(tmp_path, monkeypatch):
    for key in ("AOS_PR_SKILLS_ENV", "AOS_DIR", "AOS_TELEMETRY"):
        monkeypatch.delenv(key, raising=False)
    main, wt, common = tmp_path / "main clone", tmp_path / "linked", tmp_path / "elsewhere" / "data"
    common.parent.mkdir()
    git("init", "-q", "--separate-git-dir", str(common), str(main), cwd=tmp_path)
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "c", cwd=main)
    git("worktree", "add", "-q", "--detach", str(wt), cwd=main)
    put(common.parent / ENV, 'AOS_DIR="decoy"\n')
    put(main / ENV, 'AOS_TELEMETRY="off"\n')
    put(main / ENV.replace(".env", ".local.env"), 'AOS_TELEMETRY="shadow"\nAOS_DIR="shared"\n')
    (wt / "sub").mkdir()
    return main.resolve(), wt.resolve(), common.resolve() / "pr-skills-primary"


def run_env(here, cmd):
    return subprocess.run(
        ["bash", "-c", '. "$1"; ' + cmd, "_", str(SCRIPTS / "lib/aos-env.sh")],
        cwd=here, capture_output=True, text=True,
    )


def test_separate_git_dir_resolves_verified_primary(separate):
    import aos_telemetry

    main, wt, marker = separate
    assert sh_aos_dir(main, "") == str(main / "shared")  # primary works before registration
    marker.write_text(f"{main}\n")
    here = wt / "sub"
    assert aos_env.primary_root(here) == main
    assert aos_env.env_file(here) == main / ENV
    assert sh_env_file(here) == str(main / ENV)
    assert aos_env.aos_dir(here) == main / "shared"
    assert sh_aos_dir(here, "") == str(main / "shared")
    assert aos_telemetry.config_path(here) == main / ".aos-pr-skills/config/pr-telemetry.json"
    put(wt / ENV, 'AOS_TELEMETRY="off"\n')
    assert aos_env.env_file(here) == wt / ENV
    assert sh_env_file(here) == str(wt / ENV)
    assert aos_env.telemetry_mode(here) == "shadow"
    assert run_env(here, "aos_telemetry_mode").stdout == "shadow\n"


@pytest.mark.parametrize("bad", ["missing", "stale", "relative", "other", "linked", "multiline", "blank", "nul", "link"])
def test_separate_git_dir_does_not_guess(separate, bad):
    main, wt, marker = separate
    if bad == "other":
        git("init", "-q", "--separate-git-dir", "extra", "other", cwd=main.parent)
        marker.write_text(f"{main.parent / 'other'}\n")
    elif bad == "link":
        put(main / "target", f"{main}\n")
        marker.symlink_to(main / "target")
    elif bad != "missing":
        marker.write_text({"stale": str(main / "gone"), "relative": main.name, "linked": str(wt),
                           "multiline": f"{main}\n{wt}", "blank": f"{main}\n", "nul": f"{main}\0"}[bad] + "\n")
    with pytest.raises(ValueError, match="pr-skills-primary"):
        aos_env.aos_dir(wt)
    for command in ("aos_primary_root .", "aos_dir .", "aos_env_file .", "aos_telemetry_mode"):
        p = run_env(wt, command)
        assert p.returncode == 2 and not p.stdout and "pr-skills-primary" in p.stderr, (command, p)


def test_telemetry_register_uses_recorded_primary(separate, monkeypatch):
    main, wt, marker = separate
    cli = main / "fake-telemetry"
    cli.write_text("""#!/bin/sh
printf '%s\\n' "$@" > args
echo '{"api_version":1,"status":"registered","state":"active"}'
""")
    cli.chmod(0o755)
    monkeypatch.setenv("AOS_TELEMETRY_BIN", str(cli))
    conf = main / ".aos-pr-skills/config/pr-telemetry.json"
    put(conf, "{}\n")
    cmd = [sys.executable, str(SCRIPTS / "aos_telemetry.py"), "register"]
    p = subprocess.run(cmd, cwd=wt, text=True, capture_output=True)
    assert p.returncode == 1 and "pr-skills-primary" in p.stderr and "Traceback" not in p.stderr
    assert not (wt / "args").exists()
    marker.write_text(f"{main}\n")
    p = subprocess.run(cmd, cwd=wt, text=True, capture_output=True)
    assert p.returncode == 0, p.stderr
    assert (wt / "args").read_text().splitlines() == ["register", "--config", str(conf)]


@pytest.mark.parametrize("name", ["project.git", ".bare"])
def test_linked_bare_worktree_keeps_shared_parent(repo, tmp_path, name):
    main, _ = repo
    base = tmp_path / "workspace"
    base.mkdir()
    common = base / name
    git("clone", "-q", "--bare", str(main), str(common), cwd=tmp_path)
    if name == ".bare":
        put(base / ".git", "gitdir: .bare\n")
    wt = base / "linked"
    git("worktree", "add", "-q", "--detach", str(wt), cwd=common)
    put(base / ENV, 'AOS_DIR="state"\n')
    assert aos_env.primary_root(wt) == base.resolve()
    assert aos_env.aos_dir(wt) == base.resolve() / "state"
    assert sh_aos_dir(wt, "") == str(base.resolve() / "state")
    assert run_env(wt, "aos_telemetry_mode").stdout == "off\n"


def test_symlink_to_shared_git_dir_uses_physical_name(separate):
    main, wt, marker = separate
    alias = main.parent / ".git"
    alias.symlink_to(marker.parent, target_is_directory=True)
    gitdir = Path((wt / ".git").read_text().strip().removeprefix("gitdir: "))
    (gitdir / "commondir").write_text(f"{alias}\n")
    with pytest.raises(ValueError, match="pr-skills-primary"):
        aos_env.primary_root(wt)
    assert run_env(wt, "aos_primary_root .").returncode == 2
    marker.write_text(f"{main}\n")
    assert aos_env.primary_root(wt) == main
    assert run_env(wt, "aos_primary_root .").stdout == f"{main}\n"


@pytest.mark.parametrize("script,command,prefix", [
    ("aos_seatrec.py", "stale-trees", "SKILLS|error|"),
    ("aos_seats.py", "inventory", "INSTRUMENT|"),
])
def test_bad_primary_record_reports_a_cli_error(separate, script, command, prefix):
    _, wt, _ = separate
    p = subprocess.run([sys.executable, str(SCRIPTS / script), command], cwd=wt, capture_output=True, text=True)
    assert p.returncode == 2 and p.stdout.startswith(prefix) and "pr-skills-primary" in p.stdout, p
    assert "Traceback" not in p.stderr
