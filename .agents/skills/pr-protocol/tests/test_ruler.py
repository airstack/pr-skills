"""The ruler role (#119): a small pr-ruler skill, started by the director and the coordinator under its role key."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
SCRIPTS = SKILLS / "pr-protocol" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import aos_protocol  # noqa: E402
import aos_transcripts  # noqa: E402


def flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def test_the_ruler_skill_says_one_ask_one_ruling_and_reads_the_pass_file():
    text = flat(SKILLS / "pr-ruler" / "SKILL.md")
    assert "One ask in, one ruling out (#119)." in text
    assert "Your state lives in the pass history file and the forge comments, not in your context" in text
    assert "After each ruling, the context may be compacted" in text
    assert "Mint the signature `<id>[pr-ruler|<model>:<effort>]@<machine>`" in text
    assert aos_protocol.role_ops("pr-ruler") == ["message-seat", "compact", "settle"]


def test_the_loader_knows_the_ruler(tmp_path):
    # The runbook goes to a temp state dir, never into this checkout.
    env = {**os.environ, "AOS_DIR": str(tmp_path / "state")}
    out = subprocess.run([sys.executable, str(SCRIPTS / "aos-read-protocol.py"), "pr-ruler"], capture_output=True,
                         text=True, timeout=60, env=env, cwd=tmp_path)  # fmt: skip
    assert out.returncode in (0, 1), out.stderr
    assert "references/tags.md" in out.stdout


def test_the_director_and_coordinator_start_a_ruling_seat_as_a_ruler():
    seats = flat(SKILLS / "pr-director" / "references" / "seats.md")
    assert "Model from `pick ruler`, never `pick coordinator`" in seats
    brief = "Use the pr-ruler skill. Rule on: security passes. Pass history file: x.md."
    assert "> Use the pr-ruler skill. Rule on: <what>." in (SKILLS / "pr-director/references/seats.md").read_text()
    assert aos_transcripts.prompt_role(brief) == "pr-ruler"
    coord = flat(SKILLS / "pr-coordinator" / "SKILL.md")
    assert "start it on pr-ruler (`Use the pr-ruler skill.`, model from `pick ruler`), never as a coordinator" in coord
