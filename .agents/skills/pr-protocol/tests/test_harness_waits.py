"""The skill docs never teach a wait, a send or a seat brief that T3 or the harness refuses or wastes (#72)."""

from __future__ import annotations

import re
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
HARNESS = SKILLS / "pr-protocol" / "references" / "harness.md"


def _docs():
    for md in sorted(SKILLS.glob("pr-*/**/*.md")):
        if "tests" not in md.relative_to(SKILLS).parts:
            yield md


def _lines(pattern: str, allow: str):
    """Doc lines that match `pattern`, less those that also match `allow` (the rule that forbids it)."""
    hits = []
    for md in _docs():
        for n, line in enumerate(md.read_text().splitlines(), 1):
            if re.search(pattern, line) and not re.search(allow, line):
                hits.append(f"{md.relative_to(SKILLS)}:{n}: {line.strip()}")
    return hits


def test_background_wait_takes_task_ids():
    # T3 refuses `taskId`: "Unknown argument. Accepted arguments: taskIds, waiting." A doc that says "its task id"
    # next to the tool taught seats the wrong name.
    assert _lines(r"`taskId`", r"never `taskId`") == []
    for md in _docs():
        flat = " ".join(md.read_text().split())  # the old merger line broke across two lines
        assert not re.search(r"t3_background_wait` with (its )?task id", flat), md


def test_no_send_uses_steer():
    # A steer to a child whose turn ended fails with `thread_not_sendable`; `auto` steers a running turn anyway.
    assert _lines(r"mode: \"?steer", r"[Nn]ever\s*$|[Nn]ever\s+`mode: steer`") == []


def test_no_doc_starts_a_command_with_sleep():
    # The harness blocks `sleep N; <check>`. A loop with sleep inside is allowed.
    assert _lines(r"`sleep \d+;", r"[Nn]ever start a command with `sleep`") == []


def test_harness_states_each_rule():
    text = HARNESS.read_text()
    for rule in ('taskIds: ["<id>"]', "None of these IDs is running", "Never start a command with `sleep`",
                 "`mode: steer`", "thread_not_sendable"):  # fmt: skip
        assert rule in text, rule


def test_every_seat_brief_names_its_skill_first():
    # #72: seats briefed with "you are the merger (skill: pr-merger)" or "read this file" never loaded the skill.
    text = " ".join(HARNESS.read_text().split())
    assert "opens with `Use the <role> skill.`" in text
    tmpl = (SKILLS / "pr-coordinator" / "pr-implementer-prompt.md").read_text()
    prompt = tmpl.split("prompt: |", 1)[1].lstrip("\n").splitlines()
    assert prompt[0].strip() == "Use the pr-implementer skill. Load it through the harness's skill tool;"
