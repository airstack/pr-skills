"""The skill docs never teach a wait, a send or a seat brief that T3 or the harness refuses or wastes (#72).

The rules live in the runbook pieces (`runtime/*.md`, #89) and in pr-protocol's SKILL.md."""

from __future__ import annotations

import re
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[2]
RUNTIME = SKILLS / "pr-protocol" / "runtime"
CORE = SKILLS / "pr-protocol" / "SKILL.md"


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


def _section(name: str, op: str) -> str:
    text = (RUNTIME / name).read_text()
    return " ".join(text.split(f"## OP|{op}\n", 1)[1].split("\n## ", 1)[0].split())


def test_background_wait_takes_task_ids():
    # T3 refuses `taskId`: "Unknown argument. Accepted arguments: taskIds, waiting." A doc that says "its task id"
    # next to the tool taught seats the wrong name. A delegated task's `taskId` (task_cancel, a send's reply) is
    # another tool's field.
    assert _lines(r"`taskId`", r"never `taskId`|`task_cancel`|`delegate_task`|new `taskId`") == []
    for md in _docs():
        flat = " ".join(md.read_text().split())  # the old merger line broke across two lines
        assert not re.search(r"t3_background_wait` with (its )?task id", flat), md


def test_no_send_uses_steer():
    # A steer to a child whose turn ended fails with `thread_not_sendable`; `auto` steers a running turn anyway.
    assert _lines(r"mode: \"?steer", r"[Nn]ever\s*$|[Nn]ever\s+`mode: steer`") == []


def test_no_doc_starts_a_command_with_sleep():
    # The harness blocks `sleep N; <check>`. A loop with sleep inside is allowed.
    assert _lines(r"`sleep \d+;", r"[Nn]ever start a command with `sleep`") == []


def test_the_runbooks_state_each_rule():
    wait = _section("t3.md", "wait")
    for rule in ('taskIds: ["<id>"]', "None of these IDs is running", "Never start a command with `sleep`"):
        assert rule in wait, rule
    for name in ("generic.md", "claude.md"):
        assert "Never start a command with `sleep`" in _section(name, "wait"), name
    # #72, #89: every role reads the sleep rule, whatever its runbook holds.
    assert "Never start a command with `sleep`" in CORE.read_text()
    send = _section("t3.md", "message-seat")
    assert "`mode: steer`" in send and "thread_not_sendable" in send


def test_every_seat_brief_names_its_skill_first():
    # #72: seats briefed with "you are the merger (skill: pr-merger)" or "read this file" never loaded the skill.
    assert "opens with `Use the <role> skill.`" in " ".join(CORE.read_text().split())
    for piece in sorted(RUNTIME.glob("*.md")):
        if "## OP|start-seat" in piece.read_text():
            brief = _section(piece.name, "start-seat")
            assert "first line: `Use the <role> skill.`" in brief, piece.name
            # #89: the seat's loader names its launcher, so a launched seat skips the owner's setup prompt.
            assert ".aos-pr-skills/aos protocol <role> --launched-by <your role>" in brief, piece.name
    tmpl = (SKILLS / "pr-owner" / "pr-implementer-prompt.md").read_text()
    prompt = tmpl.split("prompt: |", 1)[1].lstrip("\n").splitlines()
    assert prompt[0].strip() == "Use the pr-implementer skill. Load it through the harness's skill tool;"


def test_inbox_wakes_preserve_compaction():
    send = _section("t3.md", "message-seat")
    assert "mode: auto" in send and "queued run ID" in send
    assert "mode: queue" in send and "queued continuation" in send
    assert "t3_queue" in send and "your own obsolete" in " ".join(send.split())
