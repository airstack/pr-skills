"""aos-read-protocol.py prints each role's required files, from the Roles table; role skills run it first (#75)."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
SKILLS = SCRIPTS.parents[1]
CMD = SCRIPTS / "aos-read-protocol.py"
sys.path.insert(0, str(SCRIPTS))
import aos_protocol  # noqa: E402

# Skills with `aos-compact-at` that are not fleet seats: they read no protocol first.
NOT_FLEET = {"pr-session-analyze"}


def run(*args: str, skills: Path | None = None) -> subprocess.CompletedProcess:
    env = {**os.environ}
    env.pop("AOS_SKILLS_DIR", None)
    if skills:
        env["AOS_SKILLS_DIR"] = str(skills)
    return subprocess.run([sys.executable, str(CMD), *args], capture_output=True, text=True, env=env, timeout=30)


def test_lists_the_roles_files_as_absolute_paths_and_prints_no_text():
    # An index, not the text: the text of five files passes Claude Code's 30k-char Bash output limit (review of #75).
    out = run("pr-merger")
    assert out.returncode == 0
    lines = out.stdout.splitlines()
    assert all(ln.startswith("READ|") for ln in lines) and lines[-1] == "READ|done|files=3"
    paths = [Path(ln.split("|")[1]) for ln in lines[:-1]]
    assert [p.relative_to(SKILLS / "pr-protocol").as_posix() for p in paths] == [
        "SKILL.md", "references/harness.md", "references/lifecycle.md"]  # fmt: skip
    assert all(p.is_absolute() and p.is_file() for p in paths)
    assert lines[0].endswith(f"|tokens={len((SKILLS / 'pr-protocol' / 'SKILL.md').read_text()) // 4}")


def test_every_roles_index_stays_small():
    for name in aos_protocol.roles(SKILLS / "pr-protocol"):
        assert len(run(name).stdout) < 2000, name


def test_an_unknown_role_exits_1():
    out = run("pr-status")
    assert (out.returncode, out.stdout.strip()) == (1, "READ|unknown-role|pr-status")


def test_a_missing_file_exits_2(tmp_path):
    (tmp_path / "pr-protocol").mkdir()
    (tmp_path / "pr-protocol" / "SKILL.md").write_text("## Roles\n\n| merger | `pr-merger` | `lifecycle.md` |\n\n## Next\n")
    out = run("pr-merger", skills=tmp_path)
    assert out.returncode == 2 and out.stdout.startswith("READ|error|")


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
            assert not re.search(r"Read `\.\./pr-protocol/SKILL\.md`", text), f"{name} still says it in prose"


def test_every_role_reads_the_protocol_and_harness_first():
    for name, files in aos_protocol.roles(SKILLS / "pr-protocol").items():
        assert files[:2] == ["SKILL.md", "references/harness.md"], name
        for f in files:
            assert (SKILLS / "pr-protocol" / f).is_file(), (name, f)
