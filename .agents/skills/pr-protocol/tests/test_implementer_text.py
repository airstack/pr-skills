"""pr-implementer builds to the PR's own design: no spec sweep, no build steering (#147)."""

from __future__ import annotations

from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
IMPLEMENTER = SKILLS / "pr-implementer" / "SKILL.md"
BRIEF = SKILLS / "pr-coordinator" / "pr-implementer-prompt.md"


def flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def test_the_implementer_does_not_sweep_the_specs():
    text = flat(IMPLEMENTER)
    assert "grep -rl" not in text
    assert "AOS_DOC_DOMAIN" not in text
    assert ("Check the PR body's claims against the code. The PR and its brief name the design to build. Do not "
            "search other specs.") in text  # fmt: skip


def test_the_implementer_has_no_build_steering():
    text = flat(IMPLEMENTER)
    for gone in ("cheapest tier", "A subagent may check the PR body's claims", "**Turns**"):
        assert gone not in text, gone


def test_the_implementer_brief_names_the_design():
    # The skill says the brief names the design, so the coordinator's template carries it.
    text = flat(BRIEF)
    assert 'Design: [DESIGN — the spec file and the sections this PR builds, or "none"]. Do not search other specs.' in text
    assert "- [DESIGN]:" in text
