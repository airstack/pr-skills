"""The turn rules of #103: each line that keeps a seat from spending a full-context turn on nothing.

1. Tools stay loaded after a compaction. 2. A child sends no second run-end report. 3. A notice with no decision
ends the turn. 4. Under T3 the scripts read the identity record. 5. The time comes from a script's line.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[2]
PROTOCOL = SKILLS / "pr-protocol"
RUNTIME = PROTOCOL / "runtime"
SCRIPTS = PROTOCOL / "scripts"
CORE = PROTOCOL / "SKILL.md"

CHILDREN = ("pr-implementer", "pr-review-owner", "pr-merger", "pr-designer", "pr-review-subagent",
            "pr-security-review")  # fmt: skip


def flat(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def section(name: str, op: str) -> str:
    text = (RUNTIME / name).read_text(encoding="utf-8")
    return " ".join(text.split(f"## OP|{op}\n", 1)[1].split("\n## ", 1)[0].split())


def test_tools_stay_loaded_after_a_compaction():
    rule = "Tools stay loaded after a compaction. Do not search for or load them again"
    assert rule in flat(CORE).split("## Compaction", 1)[1].split("## ", 1)[0]
    for name in ("claude.md", "t3.md"):
        assert rule in section(name, "compact"), name
    assert "no `ToolSearch` for a tool you loaded before it" in section("claude.md", "compact")


@pytest.mark.parametrize("role", CHILDREN)
def test_a_child_sends_no_second_run_end_report(role):
    text = flat(SKILLS / role / "SKILL.md")
    assert ("When the runtime gives your last message to your parent (a run-end notice or a subagent result), do "
            "not also send it with `OP|message-seat`. Send during a run only for a question or a blocker that "
            "cannot wait.") in text  # fmt: skip


def test_the_runbooks_say_the_run_end_already_carries_the_last_message():
    assert "The run-end notice already carries the child's last message." in section("t3.md", "message-seat")
    assert "The result already carries its last message." in section("claude.md", "message-seat")


@pytest.mark.parametrize("role", ["pr-coordinator", "pr-director"])
def test_a_notice_with_no_decision_ends_the_turn(role):
    assert ("A child notice that needs no decision (a compaction, an empty result, a status already in the sweep): "
            "end the turn with no tool call (#103).") in flat(SKILLS / role / "SKILL.md")  # fmt: skip


def test_under_t3_the_skills_drop_the_per_call_export():
    core = flat(CORE)
    assert "Under T3 (`t3=yes`), the scripts read your identity from the seat record." in core
    assert "`scripts/aos_seats.py identity set '<signature>' <skill>`. Do not export it in each call." in core
    assert "Under T3 the scripts read your identity from the seat record; else export" in flat(
        SKILLS / "pr-coordinator" / "references" / "board-mode.md")
    # No skill says to export in every call with no T3 exception. The review subagent and the issue seat export on
    # purpose (another seat's thread, two roles): the core rule names both.
    plain = re.compile(r"(?<!else )[Ee]xport (it|`AOS_AGENT`)[^.]*in (every|each) shell call")
    hits = [str(p.relative_to(SKILLS)) for p in SKILLS.glob("pr-*/**/*.md")
            if "tests" not in p.parts and RUNTIME not in p.parents and plain.search(flat(p))
            and p.parent.name != "pr-review-subagent"]  # fmt: skip
    assert hits == []
    assert "under T3 too: you may run in your parent's thread" in flat(SKILLS / "pr-review-subagent" / "SKILL.md")


def test_the_skills_read_the_time_from_a_script_line():
    core = flat(CORE)
    assert ("Do not call `date` for the time; read it from the script's line. `pr-sweep.sh`, `board.py sweep` and "
            "`board.py inbox` print `TIME|<UTC time>` first in each tick (#103).") in core  # fmt: skip
    # Each script the rule names prints the line: test_pr_sweep.py and test_board.py run them.
    assert "TIME|%s" in (SCRIPTS / "pr-sweep.sh").read_text(encoding="utf-8")
    board = (SCRIPTS / "board.py").read_text(encoding="utf-8")
    for cmd in ("cmd_sweep", "cmd_inbox"):
        assert "time_line()" in board.split(f"def {cmd}(", 1)[1].split("\ndef ", 1)[0], cmd
