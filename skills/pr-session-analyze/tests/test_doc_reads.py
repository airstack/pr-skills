"""doc_reads tells a whole-file read of a cited doc from a section read, and whose file it is."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
_spec = importlib.util.spec_from_file_location("doc_reads", SCRIPTS / "doc_reads.py")
dr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dr)

F = ".agents/skills/pr-review-owner/SKILL.md"


@pytest.mark.parametrize(("tool", "inp", "kind"), [
    ("Read", {"file_path": "/w/" + F}, "whole"),
    ("Read", {"file_path": "/w/" + F, "offset": 40, "limit": 30}, "section"),
    ("Bash", {"command": f"cat {F}"}, "whole"),
    ("Bash", {"command": f"sed -n '/^## Stage 2/,/^## /p' {F}"}, "section"),
    ("Bash", {"command": f"sed -n 30,80p {F}"}, "section"),
    ("Bash", {"command": f"grep -n Cold {F}"}, "grep"),
    ("Bash", {"command": f"cd /w && cat docs/x.md; grep -n bar {F}"}, "grep"),
    ("Bash", {"command": f"cat {F} > /tmp/brief.md"}, "copy"),
])
def test_read_kind(tool, inp, kind):
    assert dr.read_kind(tool, inp, F) == kind


@pytest.mark.parametrize(("path", "doc"), [
    ("/home/u/.t3/worktrees/r/t3-1/.claude/skills/pr-merger/SKILL.md", ".agents/skills/pr-merger/SKILL.md"),
    ("/r/.agents/skills/pr-protocol/references/tags.md", ".agents/skills/pr-protocol/references/tags.md"),
    ("/r/docs/agents/testing.md", "docs/agents/testing.md"),
    ("/r/src/index.ts", None),
])
def test_docs_in(path, doc):
    assert dr.docs_in(path, ("docs/agents/testing.md",)) == ({doc} if doc else set())


def test_a_repo_doc_is_the_path_its_key_names_or_the_default(tmp_path, monkeypatch):
    # #87: the docs counted are the ones the skills cite in this repo, not a fixed layout.
    env = tmp_path / "pr-skills.env"
    env.write_text('AOS_DOC_TESTING="handbook/tests.md"\nAOS_DOC_WORKTREES="handbook/dev.md#Worktrees"\n')
    monkeypatch.setenv("AOS_PR_SKILLS_ENV", str(env))
    docs = dr.repo_docs(tmp_path)
    assert {"handbook/tests.md", "handbook/dev.md", ".aos-pr-skills/policy/pr-merge.md", "AGENTS.md"} <= set(docs)
    assert "docs/agents/testing.md" not in docs
    assert dr.docs_in("sed -n 1,40p handbook/tests.md", docs) == {"handbook/tests.md"}
    assert dr.docs_in("/r/handbook/dev.md", docs) == {"handbook/dev.md"}
    assert dr.docs_in("/r/.aos-pr-skills/policy/pr-merge.md", docs) == {".aos-pr-skills/policy/pr-merge.md"}
    assert dr.docs_in("cat /r/docs/agents/testing.md", docs) == set()


def test_own_files_are_the_roles_skill_and_the_protocol():
    assert dr.is_own("pr-review-owner", F)
    assert dr.is_own("sub:pr-review-subagent", ".agents/skills/pr-review-subagent/SKILL.md")
    assert dr.is_own("pr-merger", ".agents/skills/pr-protocol/SKILL.md")
    assert not dr.is_own("pr-coordinator", F)
    assert not dr.is_own("pr-coordinator", "docs/agents/testing.md")


def test_slices_that_cover_most_of_a_file_count_as_a_whole_read():
    assert dr.chunked_whole(section_tokens=850, file_tokens=1000)
    assert not dr.chunked_whole(section_tokens=300, file_tokens=1000)
    assert not dr.chunked_whole(section_tokens=300, file_tokens=0)


# --- required reads (#75) --------------------------------------------------


def _transcript(path, calls):
    """A transcript with one tool_use and its tool_result per (tool, input[, result])."""
    import json

    with open(path, "w") as fh:
        for n, (tool, inp, *res) in enumerate(calls):
            fh.write(json.dumps({"message": {"content": [{"type": "tool_use", "id": f"t{n}", "name": tool,
                                                          "input": inp}]}}) + "\n")  # fmt: skip
            fh.write(json.dumps({"message": {"content": [{"type": "tool_result", "tool_use_id": f"t{n}",
                                                          "content": res[0] if res else "x" * 400}]}}) + "\n")  # fmt: skip
    return str(path)


def test_required_reads_count_whole_reads_and_the_read_command(tmp_path):
    p = ".agents/skills/pr-protocol/"
    digest = {"sessions": [
        # read all three merger files whole
        {"path": _transcript(tmp_path / "a.jsonl", [("Bash", {"command": f"cat /r/{p}SKILL.md /r/.aos/runtime/claude-t3-pr-merger-0123abcd.md"}),
                                                     ("Read", {"file_path": f"/r/{p}references/lifecycle.md"})]),
         "role": "pr-merger", "models": {"claude-sonnet-5-5": 9}},
        # only grepped the protocol: reads nothing required
        {"path": _transcript(tmp_path / "b.jsonl", [("Bash", {"command": f"grep -n Roles /r/{p}SKILL.md"})]),
         "role": "pr-merger", "models": {"claude-sonnet-5-5": 9}},
        # ran the command (it lists the files) but read none of them: not a read
        {"path": _transcript(tmp_path / "c.jsonl", [("Bash", {"command": f"/r/{p}scripts/aos-read-protocol.py pr-merger"},
                                                      "READ|/r/a|tokens=1\nREAD|done|files=2")]),
         "role": "pr-merger", "models": {"claude-opus-5-5": 3}},
        # a wrong-role run, and a cat of the script (its source has `READ|done|files={...}`): neither counts
        {"path": _transcript(tmp_path / "h.jsonl", [("Bash", {"command": f"/r/{p}scripts/aos-read-protocol.py pr-status"},
                                                      "READ|unknown-role|pr-status"),
                                                     ("Bash", {"command": f"cat /r/{p}scripts/aos-read-protocol.py"},
                                                      'print(f"READ|done|files={len(sizes)}")')]),
         "role": "pr-merger", "models": {"claude-haiku-5-5": 1}},
        # not a fleet role: no row
        {"path": _transcript(tmp_path / "d.jsonl", []), "role": "other", "models": {}},
        # a director's reader carries its parent's role: no row; a review subagent has no refs of its own
        {"path": _transcript(tmp_path / "e.jsonl", []), "role": "pr-director", "models": {},
         "subagents": [{"path": _transcript(tmp_path / "f.jsonl", []), "role": "pr-director", "models": {}},
                       {"path": _transcript(tmp_path / "g.jsonl", []), "role": "pr-review-subagent", "models": {}}]},
    ]}  # fmt: skip
    seat_reads: list = []
    dr.scan(digest, seat_reads=seat_reads)
    rows = dr.required_rows(seat_reads)
    assert rows == [
        ["pr-director", "?", 1, 0, 0, 0, 0, 0],
        ["pr-merger", "haiku-5-5", 1, 0, 0, 0, "-", 0],
        ["pr-merger", "opus-5-5", 1, 0, 0, 0, "-", 1],
        ["pr-merger", "sonnet-5-5", 2, 1, 1, 1, "-", 0],
        ["sub:pr-review-subagent", "?", 1, 0, 0, 0, "-", 0],
    ]


def test_a_read_run_with_a_quoted_path_is_seen():
    assert dr.READ_RUN.search('"/r/.agents/skills/pr-protocol/scripts/aos-read-protocol.py" pr-merger').group(1) == "pr-merger"
    assert dr.READ_RUN.search('"/a b/.aos-pr-skills/aos" protocol pr-owner').group(1) == "pr-owner"
