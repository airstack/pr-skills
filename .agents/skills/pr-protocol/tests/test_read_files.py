"""tools/read-files.py: several files, ranges and regex matches in one call, under a cap (#117)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

TOOL = Path(__file__).resolve().parents[1] / "tools" / "read-files.py"


def run(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(TOOL), *args], cwd=cwd, capture_output=True, text=True, timeout=30)


def put(d: Path, name: str, lines: list[str]) -> Path:
    p = d / name
    p.write_text("".join(ln + "\n" for ln in lines))
    return p


def test_ranges_and_whole_files_are_numbered_as_the_read_tool_numbers_them(tmp_path):
    put(tmp_path, "a.md", [f"a{i}" for i in range(1, 11)])
    put(tmp_path, "b.md", ["one", "two"])
    out = run(tmp_path, "a.md:3-4", "a.md:9-", "b.md")
    assert out.returncode == 0, out.stderr
    assert out.stdout.splitlines() == [
        "==> a.md:3-4 (of 10 lines)", "     3\ta3", "     4\ta4",
        "==> a.md:9- (of 10 lines)", "     9\ta9", "    10\ta10",
        "==> b.md (of 2 lines)", "     1\tone", "     2\ttwo",
    ]  # fmt: skip


def test_a_regex_prints_each_match_with_context_and_merges_groups_that_touch(tmp_path):
    put(tmp_path, "c.md", ["x", "hit", "x", "x", "hit", "x", "x", "x", "x", "x", "hit", "x"])
    out = run(tmp_path, "-C", "1", "c.md:/hit/")
    assert out.stdout.splitlines() == [
        "==> c.md:/hit/ (3 matches, of 12 lines)",
        "     1\tx", "     2\thit", "     3\tx", "     4\tx", "     5\thit", "     6\tx",
        "--",
        "    10\tx", "    11\thit", "    12\tx",
    ]  # fmt: skip
    assert run(tmp_path, "c.md:/nothing/").stdout == "==> c.md:/nothing/ (0 matches, of 12 lines)\n"


def test_the_spec_parse_order_regex_then_range_then_path(tmp_path):
    put(tmp_path, "a.md", ["foo:bar", "x:/y", "plain"])
    put(tmp_path, "t:1-2", ["a file whose name looks like a range"])  # a path with `:` still works as a path
    assert "     1\tfoo:bar" in run(tmp_path, "-C", "0", "a.md:/foo:bar/").stdout  # the path ends at the FIRST `:/`
    out = run(tmp_path, "-C", "0", "a.md:/x:/y/").stdout
    assert out.splitlines() == ["==> a.md:/x:/y/ (1 match, of 3 lines)", "     2\tx:/y"]
    assert run(tmp_path, "a.md:2-3").stdout.splitlines()[0] == "==> a.md:2-3 (of 3 lines)"
    put(tmp_path, "c:d.md", ["colon"])
    assert run(tmp_path, "c:d.md").stdout.splitlines() == ["==> c:d.md (of 1 line)", "     1\tcolon"]


def test_the_cap_cuts_at_a_line_and_names_the_next_range_and_the_specs_left(tmp_path):
    put(tmp_path, "big.md", ["y" * 90 for _ in range(400)])
    put(tmp_path, "z.md", ["z"])
    out = run(tmp_path, "--max-chars", "5000", "big.md:10-300", "z.md", "big.md")
    lines = out.stdout.splitlines()
    assert out.returncode == 0 and len(out.stdout) <= 5000
    last_printed = int(lines[-2].split("\t")[0])
    assert lines[-1] == f"TRUNCATED|big.md|next=big.md:{last_printed + 1}-300|then=z.md big.md"
    out = run(tmp_path, "--max-chars", "5000", "big.md")
    assert out.stdout.splitlines()[-1].startswith("TRUNCATED|big.md|next=big.md:") and "then=" not in out.stdout
    assert out.stdout.splitlines()[-1].endswith("-")  # to the end of the file
    # The default cap stays under Claude Code's Bash output limit (about 30k characters).
    assert len(run(tmp_path, "big.md", "big.md").stdout) <= 25_000


def test_binary_and_missing_files_fail_but_the_other_specs_print(tmp_path):
    (tmp_path / "img.png").write_bytes(b"\x89PNG\r\n\x1a\n\0\0\0")
    put(tmp_path, "ok.md", ["fine"])
    out = run(tmp_path, "img.png", "nope.md", "ok.md", "ok.md:/(/")
    assert out.returncode == 1
    lines = out.stdout.splitlines()
    assert lines[:4] == ["ERROR|img.png|binary file, refused", "ERROR|nope.md|no such file",
                         "==> ok.md (of 1 line)", "     1\tfine"]  # fmt: skip
    assert lines[4].startswith("ERROR|ok.md|bad regex: ")


def test_a_range_past_the_end_is_a_message_not_an_error(tmp_path):
    put(tmp_path, "a.md", ["1", "2"])
    out = run(tmp_path, "a.md:5-9", "a.md:2-1")
    assert out.returncode == 0
    assert out.stdout.splitlines() == ["==> a.md:5-9 (of 2 lines): past the end, nothing to print",
                                       "==> a.md:2-1 (of 2 lines): empty range, nothing to print"]  # fmt: skip


def test_help_and_usage(tmp_path):
    out = run(tmp_path, "--help")
    assert out.returncode == 0
    for want in ("usage: read-files [-C N] [--max-chars N] [--] SPEC...", "path:/regex/", "a.md:/x:/y/      path a.md, regex x:/y",
                 "TRUNCATED|b.md|next=b.md:241-", "binary file, refused", "Examples:", "Exit: 0"):  # fmt: skip
        assert want in out.stdout, want
    assert run(tmp_path).returncode == 2
    assert run(tmp_path, "--max-chars", "lots", "a.md").returncode == 2
    assert run(tmp_path, "--bogus", "a.md").returncode == 2
    put(tmp_path, "-x.md", ["dash"])
    assert run(tmp_path, "--", "-x.md").stdout.splitlines()[-1] == "     1\tdash"


def test_the_file_opens_with_a_comment_on_what_it_is_for_and_its_output():
    head = TOOL.read_text(encoding="utf-8").splitlines()[:7]
    assert head[0].startswith("#!") and all(ln.startswith("#") for ln in head[1:6])
    text = " ".join(head)
    assert "ONE call" in text and "TRUNCATED|<path>|next=<spec>" in text and "Read tool" in text
