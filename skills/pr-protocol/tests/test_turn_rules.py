"""The turn rules of #103: each line that keeps a seat from spending a full-context turn on nothing.

1. Tools stay loaded after a compaction. 2. A child sends no second run-end report. 3. A notice with no decision
ends the turn. 4. Under T3 the scripts read the identity record. 5. The time comes from a script's line.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[2]
PROTOCOL = SKILLS / "pr-protocol"
RUNTIME = PROTOCOL / "runtime"
SCRIPTS = PROTOCOL / "scripts"
CORE = PROTOCOL / "SKILL.md"

CHILDREN = ("pr-implementer", "pr-owner", "pr-merger", "pr-designer", "pr-reviewer",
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
            "not also send it to your parent as a message. Send a message during a run only for a question or a "
            "blocker that cannot wait.") in text  # fmt: skip


def test_the_run_end_rule_loads_no_send_text_into_a_role_that_does_not_message():
    # The runbook's send section is about 280 words: a role that sends nothing else does not load it.
    sys.path.insert(0, str(SCRIPTS))
    import aos_protocol

    for role in ("pr-owner", "pr-merger"):
        assert "message-seat" in aos_protocol.role_ops(role), role
    for role in ("pr-implementer", "pr-reviewer"):
        assert "message-seat" not in aos_protocol.role_ops(role), role


def test_the_runbooks_say_the_run_end_already_carries_the_last_message():
    assert "The run-end notice already carries the child's last message." in section("t3.md", "message-seat")
    assert "The result already carries its last message." in section("claude.md", "message-seat")


@pytest.mark.parametrize("role", ["pr-coordinator", "pr-director"])
def test_a_notice_with_no_decision_ends_the_turn(role):
    assert ("A child notice that needs no decision (a compaction, an empty result, a status already in the sweep): "
            "end the turn with no tool call") in flat(SKILLS / role / "SKILL.md")  # fmt: skip


def test_bindings_are_explicit_for_children():
    core=flat(SKILLS / "pr-protocol" / "SKILL.md")
    assert "AOS_EXECUTION=<execution>" in core and "--parent <seat>" in core
    assert "--seat <id>" in core and "Never copy a parent's exports" in core


@pytest.mark.parametrize("role", ["pr-coordinator", "pr-director"])
def test_the_seats_that_run_a_tick_read_the_time_from_it(role):
    text = flat(SKILLS / role / "SKILL.md")
    assert "Do not call `date` for the time: read the newest `TIME|<UTC time>` line" in text
    assert "If it is older than the decision needs" in text and "still without `date`." in text
    # The rule left the generic Handoff section: a seat that runs no tick has no TIME line to read.
    assert "Do not call `date`" not in flat(CORE)


def test_the_scripts_print_the_time_line():
    # Each script the rule names prints the line: test_pr_sweep.py and test_board.py run them.
    assert "TIME|%s" in (SCRIPTS / "pr-sweep.sh").read_text(encoding="utf-8")
    board = (SCRIPTS / "board.py").read_text(encoding="utf-8")
    for cmd in ("cmd_sweep", "cmd_inbox"):
        assert "time_line()" in board.split(f"def {cmd}(", 1)[1].split("\ndef ", 1)[0], cmd


# --- #117: batch reads ---------------------------------------------------------------------------------------------

BATCH_RULE = (
    "Batch independent reads in one turn. Use parallel calls or one call for several files or ranges. "
    "Do not reread unchanged files since the last compaction. Use grep for a missing line. "
    "For repeated tasks, use the runbook's TOOLS list."
)


def test_every_role_skill_has_the_batching_rule_and_it_names_no_tool_or_path():
    sys.path.insert(0, str(SCRIPTS))
    import aos_models

    # #147: pr-implementer drops the paragraph; #148 moves the rule to the seat hook and the repo instructions.
    skills = (set(aos_models.SKILL_ROLES) | {"pr-reviewer"}) - {"pr-implementer"}
    assert len(skills) >= 9
    for skill in sorted(skills):
        assert BATCH_RULE in flat(SKILLS / skill / "SKILL.md"), skill
    assert BATCH_RULE not in flat(SKILLS / "pr-implementer" / "SKILL.md")
    assert "read-files" not in BATCH_RULE and "/" not in BATCH_RULE


# --- #118: message hygiene -----------------------------------------------------------------------------------------

STANDING = ("Put a standing rule in the launch brief, once. Do not repeat it in each message; repeat it only when it "
            "changes.")  # fmt: skip
HANDOFF = ("Write a handoff line in the same tool call as the action it records (one shell command that runs the "
           "action and appends the line), or as a parallel call in the same turn. Never in its own turn.")  # fmt: skip
OWN_THREAD = ("pr-coordinator", "pr-designer", "pr-implementer", "pr-owner", "pr-merger", "pr-director",
              "pr-ruler", "pr-security-review")  # fmt: skip


def test_the_coordinator_and_director_send_standing_rules_once_and_write_handoff_lines_with_their_action():
    for skill in ("pr-coordinator", "pr-director"):
        text = flat(SKILLS / skill / "SKILL.md")
        assert STANDING in text and HANDOFF in text, skill


def test_each_role_uses_the_execution_from_its_binding():
    for skill in (*OWN_THREAD,"pr-reviewer","pr-work-on-issue"):
        text=flat(SKILLS / skill / "SKILL.md")
        assert "identity set" not in text and "AOS_EXECUTION" in text and "--seat <id>" in text,skill
    # No brief template carries an export line.
    for brief in ("pr-owner/pr-implementer-prompt.md", "pr-owner/review-subagent-prompt.md",
                  "pr-director/references/seats.md"):  # fmt: skip
        assert "export AOS_" not in (SKILLS / brief).read_text(encoding="utf-8"), brief


def test_a_report_goes_on_one_channel_and_a_wake_message_is_one_line():
    # #141, point 1: the lane-report is the record; a message to the director only wakes it.
    reports = flat(SKILLS / "pr-coordinator" / "references" / "board-mode.md").split("## Reports", 1)[1]
    reports = reports.split(" ## ", 1)[0]
    assert "as one line: `lane-report <comment id>: <the urgent point>`" in reports
    assert "Never repeat the report's text in a message." in reports
    assert "`aos tag` prints the comment id." in reports
    assert "public issue and latest pass number" in reports and "followups: none" in reports
    wake = flat(SKILLS / "pr-director" / "references" / "wake.md")
    assert "as a `directive` before you wake the lane" in wake
    assert "set the control first" in wake and "board and comment ID" in wake
    messages = flat(SKILLS / "pr-director" / "SKILL.md").split("**Messages**", 1)[1].split(" ## ", 1)[0]
    assert "Ask seats for reports on the board, not by message. A standing report order goes on the board too" in (
        messages
    )
