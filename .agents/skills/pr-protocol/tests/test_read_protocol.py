"""aos-read-protocol.py prints each role's required files, from the Roles table, and writes its runbook (#75, #89)."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
SKILLS = SCRIPTS.parents[1]
CMD = SCRIPTS / "aos-read-protocol.py"
sys.path.insert(0, str(SCRIPTS))
import aos_protocol  # noqa: E402

# Skills with `aos-compact-at` that are not fleet seats: they read no protocol first.
NOT_FLEET = {"pr-session-analyze"}


def checkout(state: Path) -> Path:
    """A fixture checkout beside the state dir: the loader reads its setup files and runs its machine migrations
    there, never in this repo."""
    repo = state.parent / f"{state.name}-checkout"
    (repo / ".git").mkdir(parents=True, exist_ok=True)
    return repo


def run(*args: str, state: Path, skills: Path | None = None, harness: str = "claude", t3: str = "0",
        cwd: Path | None = None, **extra: str):
    env = {k: v for k, v in os.environ.items()
           if k not in ("AOS_SKILLS_DIR", "CLAUDECODE", "T3CODE_THREAD_ID", "AOS_MIGRATIONS_DIR")}
    env.update(AOS_DIR=str(state), AOS_RUNTIME=harness, AOS_T3=t3, **extra)
    if skills:
        env["AOS_SKILLS_DIR"] = str(skills)
    return subprocess.run([sys.executable, str(CMD), *args], capture_output=True, text=True, env=env, timeout=30,
                          cwd=cwd or checkout(state))


def reads(out) -> list[Path]:
    return [Path(ln.split("|")[1]) for ln in out.stdout.splitlines() if ln.startswith("READ|/")]


def test_runtime_comes_first_then_the_files_then_the_runbook(tmp_path):
    out = run("pr-implementer", state=tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    lines = out.stdout.splitlines()
    assert lines[:2] == ["RUNTIME|harness=claude|t3=no", "SETUP|missing-policy|note|run /pr-setup to set models for this repo"]
    assert lines[-1] == "READ|done|files=3"
    paths = reads(out)
    assert [p.relative_to(SKILLS / "pr-protocol").as_posix() for p in paths[:2]] == ["SKILL.md", "references/tags.md"]
    assert all(p.is_absolute() and p.is_file() for p in paths)
    assert lines[2].endswith(f"|tokens={len((SKILLS / 'pr-protocol' / 'SKILL.md').read_text()) // 4}")
    runbook = paths[2]
    assert runbook.parent == tmp_path / "runtime"
    # #117: the runbook's TOOLS section, last before its end line: the built-in read-files, and how to learn a tool.
    tail = runbook.read_text().split("\n## TOOLS\n\n", 1)[1].splitlines()
    assert tail[:2] == ["TOOLS|Run `<command> --help` once before the first use of a tool.",
                        "TOOL|read-files|Read several files or line ranges in one call, with line numbers|"
                        ".agents/skills/pr-protocol/tools/read-files.py"]  # fmt: skip
    assert tail[-1].startswith("RUNBOOK|end|pr-implementer|")
    assert re.fullmatch(r"claude-pr-implementer-[0-9a-f]{8}\.md", runbook.name), runbook.name


def test_the_tools_lines_follow_the_repos_tools_section(tmp_path):
    # #117: a repo points a shipped tool at its own command, turns one off, or adds its own.
    import json

    repo = checkout(tmp_path)
    cfg = repo / ".aos-pr-skills" / "config" / "config.json"
    cfg.parent.mkdir(parents=True)
    tools = {"read-files": {"run": ".agents/skills/pr-protocol/tools/read-files.py --max-chars 12000",
                            "use": "Read files, ranges or matches"},
             "test-reds": {"run": "scripts/fleet/test-reds.sh", "use": "List failing tests by class"}}  # fmt: skip
    cfg.write_text(json.dumps({"schema": 1, "roles": {}, "tools": tools}))
    def tool_lines() -> list[str]:
        book = reads(run("pr-merger", state=tmp_path))[-1].read_text()
        return [ln for ln in book.splitlines() if ln.startswith("TOOL")]

    lines = tool_lines()
    assert lines[1:] == ["TOOL|read-files|Read files, ranges or matches|"
                         ".agents/skills/pr-protocol/tools/read-files.py --max-chars 12000",
                         "TOOL|test-reds|List failing tests by class|scripts/fleet/test-reds.sh"]  # fmt: skip
    cfg.write_text(json.dumps({"schema": 1, "roles": {}, "tools": {"read-files": None}}))
    assert tool_lines() == []


def test_the_runbook_ends_in_its_marker_and_its_name_carries_the_hash(tmp_path):
    runbook = reads(run("pr-merger", state=tmp_path, t3="1"))[-1]
    assert runbook.name.startswith("claude-t3-pr-merger-")
    last = runbook.read_text().splitlines()[-1]
    assert last == f"RUNBOOK|end|pr-merger|{runbook.stem.rsplit('-', 1)[1]}"
    assert [s for s in re.findall(r"^## (OP\|.*)$", runbook.read_text(), re.M)] == [
        f"OP|{op}" for op in aos_protocol.role_ops("pr-merger")]  # fmt: skip


def test_equal_pieces_write_one_file_with_stable_bytes(tmp_path):
    first = reads(run("pr-coordinator", state=tmp_path))[-1]
    text = first.read_bytes()
    again = reads(run("pr-coordinator", state=tmp_path))[-1]
    assert again == first and first.read_bytes() == text
    assert sorted(p.name for p in (tmp_path / "runtime").iterdir()) == [first.name]  # no temp file left


def test_other_pieces_write_another_file(tmp_path):
    # Two checkouts with other runtime pieces (an update PR's tree and main) never write one file with two texts.
    skills = tmp_path / "skills"
    shutil.copytree(SKILLS / "pr-protocol", skills / "pr-protocol", ignore=shutil.ignore_patterns("tests", "scripts"))
    a = reads(run("pr-implementer", state=tmp_path / "s", harness="unknown"))[-1]
    generic = skills / "pr-protocol" / "runtime" / "generic.md"
    generic.write_text(generic.read_text().replace("## OP|compact\n", "## OP|compact\n\nA changed line.\n"))
    b = reads(run("pr-implementer", state=tmp_path / "s", skills=skills, harness="unknown"))[-1]
    assert a != b and a.is_file() and b.is_file()


def test_runbooks_not_written_for_7_days_are_deleted(tmp_path):
    d = tmp_path / "runtime"
    d.mkdir()
    old, recent = d / "claude-pr-x-00000000.md", d / "claude-pr-y-11111111.md"
    for p, days in ((old, 8), (recent, 6)):
        p.write_text("x")
        t = time.time() - days * 86400
        os.utime(p, (t, t))
    run("pr-implementer", state=tmp_path)
    assert not old.exists() and recent.exists()


def test_a_runbook_read_again_counts_as_written(tmp_path):
    path = reads(run("pr-implementer", state=tmp_path))[-1]
    t = time.time() - 8 * 86400
    os.utime(path, (t, t))
    run("pr-implementer", state=tmp_path)
    assert path.exists() and path.stat().st_mtime > time.time() - 60


def test_launched_by_is_accepted_and_changes_no_line(tmp_path):
    plain = run("pr-implementer", state=tmp_path)
    launched = run("pr-implementer", "--launched-by", "pr-coordinator", state=tmp_path)
    assert (launched.returncode, launched.stdout) == (0, plain.stdout)


def test_a_director_without_t3_is_refused_early_and_still_listed(tmp_path):
    out = run("pr-director", state=tmp_path, t3="0")
    lines = out.stdout.splitlines()
    assert out.returncode == 1
    assert lines[0] == "RUNTIME|harness=claude|t3=no" and lines[1].startswith("SETUP|")
    assert lines[2] == "ROLE|unsupported|pr-director|needs t3"
    assert lines[-1].startswith("READ|done|")
    with_t3 = run("pr-director", state=tmp_path, t3="1")
    assert with_t3.returncode == 0 and "ROLE|" not in with_t3.stdout


@pytest.mark.parametrize(("harness", "line"), [("codex", "harness=codex"), ("nonesuch", "harness=unknown")])
def test_the_runtime_line_names_the_harness(tmp_path, harness, line):
    out = run("pr-implementer", state=tmp_path, harness=harness, t3="1")
    assert out.stdout.splitlines()[0] == f"RUNTIME|{line}|t3=yes"


def test_an_unknown_role_exits_1(tmp_path):
    out = run("pr-status", state=tmp_path)
    assert (out.returncode, out.stdout.splitlines()) == (1, ["RUNTIME|harness=claude|t3=no", "READ|unknown-role|pr-status"])


def test_a_missing_file_exits_2(tmp_path):
    (tmp_path / "pr-protocol").mkdir()
    (tmp_path / "pr-protocol" / "SKILL.md").write_text(
        "## Roles\n\n| merger | `pr-merger` | none | `lifecycle.md` |\n\n## Next\n")
    out = run("pr-merger", state=tmp_path / "s", skills=tmp_path)
    assert out.returncode == 2 and out.stdout.splitlines()[-1].startswith("READ|error|")


def test_every_fleet_role_skill_is_in_the_roles_table_and_runs_the_command_first():
    roles = aos_protocol.roles(SKILLS / "pr-protocol")
    for md in sorted(SKILLS.glob("pr-*/SKILL.md")):
        name = md.parent.name
        text = md.read_text()
        if "aos-compact-at" in text and name not in NOT_FLEET:
            assert name in roles, f"{name} has compaction limits but no Roles row"
        if name in roles:
            flat = " ".join(text.split())
            assert f"**First action:** run `../pr-protocol/scripts/aos-read-protocol.py {name}`" in flat, name
            assert "your runbook" in flat, name
            assert not re.search(r"Read `\.\./pr-protocol/SKILL\.md`", text), f"{name} still says it in prose"


def test_every_role_reads_the_protocol_first():
    for name, files in aos_protocol.roles(SKILLS / "pr-protocol").items():
        assert files[0] == "SKILL.md", name
        for f in files:
            assert (SKILLS / "pr-protocol" / f).is_file(), (name, f)


# --- setup lines and machine migrations (#90) ------------------------------------------------------------------


def _missing_machine(tmp_path):
    repo = checkout(tmp_path)
    (repo / ".aos-pr-skills" / "config").mkdir(parents=True)
    (repo / ".aos-pr-skills" / "config" / "config.json").write_text('{"schema": 1, "roles": {}}')


def test_a_stop_state_stops_only_a_session_the_owner_started(tmp_path):
    _missing_machine(tmp_path)
    owner = run("pr-implementer", state=tmp_path)
    lines = owner.stdout.splitlines()
    assert owner.returncode == 1
    assert lines[:2] == ["RUNTIME|harness=claude|t3=no", "SETUP|missing-machine|stop|run /pr-setup-machine"]
    assert lines[-1] == "READ|done|files=3"  # still listed
    launched = run("pr-implementer", "--launched-by", "pr-coordinator", state=tmp_path)
    assert launched.returncode == 0
    assert launched.stdout.splitlines()[1] == "SETUP|missing-machine|go|launched by pr-coordinator"
    fixer = run("pr-setup-machine", state=tmp_path)
    assert fixer.returncode == 0 and fixer.stdout.splitlines()[1] == "SETUP|missing-machine|go|pr-setup-machine goes on"


def test_setup_lines_come_before_the_role_line(tmp_path):
    _missing_machine(tmp_path)
    lines = run("pr-director", state=tmp_path, t3="0").stdout.splitlines()
    assert [ln.split("|")[0] for ln in lines[:3]] == ["RUNTIME", "SETUP", "ROLE"]


MIGRATION = """
import aos_migrate
def machine_needed(primary):
    return not (primary / "made").exists()
def machine_apply(primary):
    {body}
"""


def _migrations(tmp_path, body: str) -> Path:
    d = tmp_path / "migrations"
    d.mkdir()
    (d / "0001-make.py").write_text(MIGRATION.format(body=body))
    return d


def test_the_loader_runs_the_machine_migrations_first(tmp_path):
    d = _migrations(tmp_path, '(primary / "made").write_text("x"); return "made it"')
    out = run("pr-merger", state=tmp_path, AOS_MIGRATIONS_DIR=str(d))
    lines = out.stdout.splitlines()
    assert out.returncode == 0, out.stdout
    assert lines[:3] == ["RUNTIME|harness=claude|t3=no", "MIGRATE|applied|0001-make|machine|made it",
                         "SETUP|missing-policy|note|run /pr-setup to set models for this repo"]
    assert (checkout(tmp_path) / "made").is_file()
    again = run("pr-merger", state=tmp_path, AOS_MIGRATIONS_DIR=str(d))
    assert "MIGRATE|" not in again.stdout  # MIGRATE|none prints nothing: the loader's stdout stays small


def test_a_refused_machine_migration_is_setup_broken(tmp_path):
    d = _migrations(tmp_path, 'raise aos_migrate.Refused("copy it by hand")')
    out = run("pr-merger", state=tmp_path, AOS_MIGRATIONS_DIR=str(d))
    lines = out.stdout.splitlines()
    assert out.returncode == 1
    assert lines[1] == "MIGRATE|refused|0001-make|machine|copy it by hand"
    assert lines[2] == "SETUP|broken|stop|machine migration refused: 0001-make machine refused: copy it by hand"
    launched = run("pr-merger", "--launched-by", "pr-coordinator", state=tmp_path, AOS_MIGRATIONS_DIR=str(d))
    assert launched.returncode == 0 and "SETUP|broken|go|launched by pr-coordinator" in launched.stdout
