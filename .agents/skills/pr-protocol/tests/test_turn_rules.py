"""The turn rules of #103: each line that keeps a seat from spending a full-context turn on nothing.

1. Tools stay loaded after a compaction. 2. A child sends no second run-end report. 3. A notice with no decision
ends the turn. 4. Under T3 the scripts read the identity record. 5. The time comes from a script's line.
"""

from __future__ import annotations

import re
import sys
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
            "not also send it to your parent as a message. Send a message during a run only for a question or a "
            "blocker that cannot wait.") in text  # fmt: skip


def test_the_run_end_rule_loads_no_send_text_into_a_role_that_does_not_message():
    # The runbook's send section is about 280 words: a role that sends nothing else does not load it.
    sys.path.insert(0, str(SCRIPTS))
    import aos_protocol

    for role in ("pr-implementer", "pr-review-owner", "pr-merger", "pr-review-subagent"):
        assert "message-seat" not in aos_protocol.role_ops(role), role


def test_the_runbooks_say_the_run_end_already_carries_the_last_message():
    assert "The run-end notice already carries the child's last message." in section("t3.md", "message-seat")
    assert "The result already carries its last message." in section("claude.md", "message-seat")


@pytest.mark.parametrize("role", ["pr-coordinator", "pr-director"])
def test_a_notice_with_no_decision_ends_the_turn(role):
    assert ("A child notice that needs no decision (a compaction, an empty result, a status already in the sweep): "
            "end the turn with no tool call (#103).") in flat(SKILLS / role / "SKILL.md")  # fmt: skip


def test_under_t3_the_skills_drop_the_per_call_export():
    core = flat(CORE)
    assert ("Under T3 (`t3=yes`), a seat in its own thread (started as a seat) records its identity once, after it "
            "mints: `scripts/aos_seats.py identity set '<signature>' <skill>`. Scripts read it there: do not "
            "export.") in core  # fmt: skip
    # The exceptions: a subagent or read shares its parent's thread; the issue seat posts under two roles.
    assert ("A subagent or read (in its parent's thread) and the issue seat (two roles) never run it: they export "
            "both, each post.") in core  # fmt: skip
    issue = flat(SKILLS / "pr-work-on-issue" / "SKILL.md")
    assert "Never run `identity set`, under T3 too" in issue and "Export both `AOS_AGENT` and `AOS_SKILL` on every" in issue
    sub = flat(SKILLS / "pr-review-subagent" / "SKILL.md")
    assert "Never run `identity set`: the record there is your parent's." in sub
    prompt = flat(SKILLS / "pr-review-owner" / "review-subagent-prompt.md")
    assert "Never run `identity set`" in prompt and "export your own `AOS_AGENT` and `AOS_SKILL`" in prompt
    assert "Under T3 the scripts read your identity from the seat record; else export" in flat(
        SKILLS / "pr-coordinator" / "references" / "board-mode.md")
    # No skill says to export in every call with no T3 exception, other than the exceptions the core rule names:
    # the review subagent (its parent's thread) and the issue seat (two roles).
    plain = re.compile(r"(?<!else )[Ee]xport (it|`AOS_AGENT`)[^.]*in (every|each) shell call")
    hits = [str(p.relative_to(SKILLS)) for p in SKILLS.glob("pr-*/**/*.md")
            if "tests" not in p.parts and RUNTIME not in p.parents and plain.search(flat(p))
            and p != CORE and p.parent.name not in ("pr-review-subagent", "pr-work-on-issue")]  # fmt: skip
    assert hits == []


@pytest.mark.parametrize("role", ["pr-coordinator", "pr-director", "pr-work-on-issue"])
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
