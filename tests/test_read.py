"""Targeted Markdown reads: selectors, headings, budgets, cursors and containment."""

import os
import shlex
import json
import subprocess
import sys
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless

from aos.docs import reader
from aos.docs.roots import Roots
from aos.host import config
from tests.test_host import LAUNCHER, repo
from aos.docs.reader import outline, read, render, slug

GUIDE = """\
---
title: Guide
# not a heading in front matter
---
# Top

Intro with `code` and [a link](https://example.invalid/#frag).

## Repeat

First repeat.

### Child

Child text.

## Repeat

Second repeat.

```sh
## not a heading in a backtick fence
```

~~~
## not a heading in a tilde fence
~~~

````md
```
## still inside the longer fence
```
````

## Repeat-1

Literal collision.

## Café `snake_case` [Link *label*](x.md) closing ##

#Not a heading
####### too many
    ### indented code

   ### Indented ok
Last line.
"""


def text(root, specs, cap=25000, context=3, **options):
    data, failed, facts = read(Path(root).resolve(), specs, context, cap, **options)
    return render(data, cap), data, failed, facts


class Tree(TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        (self.root / "guide.md").write_text(GUIDE)
        (self.root / "notes.txt").write_text("alpha\nbeta\ngamma\ndelta\nepsilon\n")


class Headings(Tree):
    def test_fragments_follow_document_order_and_skip_fences(self):
        found = outline(GUIDE.split("\n")[:-1])
        self.assertEqual(
            [(h["line"], h["level"], h["fragment"]) for h in found],
            [
                (5, 1, "top"),
                (9, 2, "repeat"),
                (13, 3, "child"),
                (17, 2, "repeat-1"),
                (35, 2, "repeat-1-1"),
                (39, 2, "café-snake_case-link-label-closing"),
                (45, 3, "indented-ok"),
            ],
        )

    def test_section_includes_children_and_stops_at_equal_rank(self):
        out, data, failed, _ = text(self.root, ["guide.md#repeat"])
        self.assertFalse(failed)
        self.assertIn(f"==> {self.root}/guide.md (lines 9-16 of 46)\n9 | ## Repeat\n10 |\n", out)
        self.assertIn("13 | ### Child", out)
        self.assertNotIn("Second repeat", out)
        self.assertEqual(data["blocks"][0]["end"], 16)
        out, *_ = text(self.root, ["guide.md#repeat-1"])
        self.assertIn("17 | ## Repeat", out)
        self.assertIn("Second repeat", out)
        self.assertNotIn("Literal collision", out)

    def test_slug_renders_formatting_and_keeps_unicode(self):
        cases = {
            "Plain Words": "plain-words",
            "`aos read` and **bold**": "aos-read-and-bold",
            "[Label](http://x/y) text": "label-text",
            "![alt](i.png) pic": "alt-pic",
            "snake_case and _emphasis_": "snake_case-and-emphasis",
            "A & B: C?": "a--b-c",
            "Ünï 日本語": "ünï-日本語",
            "`a*b` *c*": "ab-c",
        }
        for heading, want in cases.items():
            self.assertEqual(slug(heading), want, heading)

    def test_percent_encoded_fragment_selects_unicode_heading(self):
        out, *_ = text(self.root, ["guide.md#caf%C3%A9-snake_case-link-label-closing"])
        self.assertIn("39 | ## Café", out)

    def test_missing_fragment_gives_outline_command_not_the_file(self):
        out, _, failed, facts = text(self.root, ["guide.md#nothing", "notes.txt:1-1"])
        self.assertTrue(failed)
        self.assertIn("outline aos read --toc guide.md", out)
        self.assertNotIn("Intro", out)
        self.assertIn("1 | alpha", out)
        self.assertEqual(facts[0]["error"], "heading_not_found")

    def test_fragment_needs_markdown_and_a_literal_name_wins(self):
        out, *_ = text(self.root, ["notes.txt#alpha"])
        self.assertIn("ERROR|1|unsupported_heading", out)
        (self.root / "odd#name.md").write_text("one\n")
        out, *_ = text(self.root, ["odd#name.md"])
        self.assertIn("1 | one", out)

    def test_outline_lists_lines_and_exact_selectors(self):
        out, _, failed, facts = text(self.root, ["guide.md"], toc=True)
        self.assertFalse(failed)
        self.assertIn(f"==> {self.root}/guide.md (outline, 7 headings of 46 lines)", out)
        self.assertIn("5 | # Top  -> 'guide.md#top'", out)
        self.assertIn("17 |   ## Repeat  -> 'guide.md#repeat-1'", out)
        self.assertIn("45 |     ### Indented ok  -> 'guide.md#indented-ok'", out)
        self.assertEqual(facts[0]["sel"], "outline")
        out, *_ = text(self.root, ["guide.md:1-2"], toc=True)
        self.assertIn("outline, 7 headings", out)
        out, *_ = text(self.root, ["notes.txt"], toc=True)
        self.assertIn("unsupported_heading", out)

    def test_quoted_path_with_spaces_and_commas(self):
        (self.root / "my docs").mkdir()
        (self.root / "my docs/a, b.md").write_text("# Hello, World\ntext\n")
        out, *_ = text(self.root, ["my docs/a, b.md#hello-world"])
        self.assertIn(f"==> {self.root}/my docs/a, b.md (lines 1-2 of 2)", out)
        out, *_ = text(self.root, ["my docs/a, b.md"], toc=True)
        self.assertIn("-> 'my docs/a, b.md#hello-world'", out)


class Excerpts(Tree):
    def test_header_prefix_and_blank_lines(self):
        out, *_ = text(self.root, ["guide.md:5-7"])
        self.assertEqual(
            out,
            f"==> {self.root}/guide.md (lines 5-7 of 46)\n5 | # Top\n6 |\n"
            "7 | Intro with `code` and [a link](https://example.invalid/#frag).",
        )

    def test_open_range_whole_file_and_empty_file(self):
        out, *_ = text(self.root, ["notes.txt:4-"])
        self.assertEqual(out, f"==> {self.root}/notes.txt (lines 4-5 of 5)\n4 | delta\n5 | epsilon")
        (self.root / "empty").write_text("")
        out, *_ = text(self.root, ["empty"])
        self.assertEqual(out, f"==> {self.root}/empty (empty file)")
        out, _, failed, _ = text(self.root, ["empty:1-1"])
        self.assertTrue(failed)
        self.assertIn("invalid_range", out)

    def test_invalid_ranges(self):
        for spec, code in [
            ("notes.txt:0-2", "invalid_range"),
            ("notes.txt:4-2", "invalid_range"),
            ("notes.txt:9-", "invalid_range"),
            ("notes.txt:/(/", "invalid_selector"),
            ("notes.txt://", "invalid_selector"),
        ]:
            out, _, failed, _ = text(self.root, [spec])
            self.assertTrue(failed, spec)
            self.assertIn(f"ERROR|1|{code}", out, spec)
        out, *_ = text(self.root, ["notes.txt:4-99"])
        self.assertIn("lines 4-5 of 5", out)

    def test_several_files_keep_caller_order(self):
        out, *_ = text(self.root, ["notes.txt:2-2", "guide.md:5-5", "notes.txt:1-1"])
        order = [line for line in out.splitlines() if line.startswith("==>")]
        self.assertEqual(
            order,
            [
                f"==> {self.root}/notes.txt (lines 2-2 of 5)",
                f"==> {self.root}/guide.md (lines 5-5 of 46)",
                f"==> {self.root}/notes.txt (lines 1-1 of 5)",
            ],
        )

    def test_overlap_omits_shown_lines_and_marks_them(self):
        out, _, _, facts = text(self.root, ["notes.txt:1-3", "notes.txt:2-5"])
        self.assertEqual(
            out,
            f"==> {self.root}/notes.txt (lines 1-3 of 5)\n1 | alpha\n2 | beta\n3 | gamma\n"
            f"-- {self.root}/notes.txt lines 2-3 already shown\n"
            f"==> {self.root}/notes.txt (lines 4-5 of 5)\n4 | delta\n5 | epsilon",
        )
        self.assertEqual(facts[1]["omitted"], 2)
        self.assertEqual(facts[1]["ranges"], [[4, 5]])

    def test_regex_windows_merge_and_report_no_match(self):
        out, _, failed, _ = text(self.root, ["notes.txt:/beta|gamma/"], context=0)
        self.assertEqual(out, f"==> {self.root}/notes.txt (lines 2-3 of 5)\n2 | beta\n3 | gamma")
        out, *_ = text(self.root, ["notes.txt:/zeta/"])
        self.assertEqual(out, f"==> {self.root}/notes.txt (no matches in 5 lines)")
        self.assertFalse(failed)

    def test_utf8_crlf_bom_and_unicode_separators(self):
        (self.root / "u.txt").write_bytes(
            b"\xef\xbb\xbf\xe6\x97\xa5\xe6\x9c\xac\r\nline\xe2\x80\xa8two\r\n\r\nend"
        )
        out, *_ = text(self.root, ["u.txt"])
        self.assertEqual(
            out, f"==> {self.root}/u.txt (lines 1-4 of 4)\n1 | 日本\n2 | line\u2028two\n3 |\n4 | end"
        )
        (self.root / "bad.txt").write_bytes(b"ok\n\xff\xfe\n")
        (self.root / "bin.dat").write_bytes(b"ab\0cd\n")
        out, *_ = text(self.root, ["bad.txt", "bin.dat"])
        self.assertIn("ERROR|1|not_utf8", out)
        self.assertIn("ERROR|2|binary", out)

    def test_mixed_errors_keep_good_excerpts(self):
        out, data, failed, _ = text(
            self.root, ["notes.txt:1-1", "missing.md", "notes.txt:5-5"]
        )
        self.assertTrue(failed)
        self.assertEqual(
            [b["type"] for b in data["blocks"]], ["excerpt", "error", "excerpt"]
        )
        self.assertIn("ERROR|2|not_found|", out)


class Containment(Tree):
    def test_escapes_and_git_metadata_are_refused(self):
        outside = Path(self.tmp.name).parent / "outside-target.txt"
        outside.write_text("secret\n")
        self.addCleanup(outside.unlink)
        (self.root / "link.txt").symlink_to(outside)
        (self.root / "inner.txt").symlink_to(self.root / "notes.txt")
        (self.root / ".git").mkdir()
        (self.root / ".git/config").write_text("[core]\n")
        (self.root / "dir").mkdir()
        (self.root / "dir/via-git").symlink_to(self.root / ".git/config")
        specs = [
            "../outside-target.txt",
            str(outside),
            "link.txt",
            ".git/config",
            ".GIT/config",
            "dir/via-git",
            "dir",
            "dir/../../outside-target.txt",
            "inner.txt:1-1",
        ]
        out, data, failed, _ = text(self.root, specs)
        codes = [b["code"] for b in data["blocks"] if b["type"] == "error"]
        self.assertEqual(
            codes,
            ["outside_root"] * 3
            + ["git_metadata"] * 3
            + ["outside_root"],
        )
        self.assertNotIn("secret", out)
        self.assertIn(f"==> {self.root}/notes.txt (lines 1-1 of 5)", out)
        self.assertTrue(failed)

    @skipUnless(hasattr(os, "mkfifo"), "needs named pipes")
    def test_pipe_is_not_opened(self):
        os.mkfifo(self.root / "pipe")
        out, *_ = text(self.root, ["pipe"])
        self.assertIn("not_regular", out)

    def test_size_and_selector_limits(self):
        (self.root / "huge.txt").write_bytes(b"x\n" * (reader.MAX_FILE // 2 + 1))
        out, *_ = text(self.root, ["huge.txt"])
        self.assertIn("too_large", out)
        out, _, failed, _ = text(self.root, ["a" * 1025])
        self.assertIn("invalid_selector", out)
        self.assertTrue(failed)


class Budgets(Tree):
    def test_real_header_and_quoted_continuation_fit(self):
        for name in ["g.md", "a" + "'" * 40 + ".md"]:
            path = self.root / name
            path.write_text("x" * 250)
            out, *_ = text(self.root, [name], cap=200)
            self.assertLessEqual(len(out), 200)
            path.write_text(("y" * 32 + "\n") * 14)
            for cap in (200, 211, 245):
                seen, _ = self.drain([name, "notes.txt"], cap)
                self.assertEqual(len(seen), 19)

    def drain(self, specs, cap, context=1, **options):
        """Follow every cursor. Return emitted (path, line) pairs and call count."""
        seen, resume, calls = [], None, 0
        while True:
            calls += 1
            data, _, _ = read(self.root, specs, context, cap, resume=resume, **options)
            out = render(data, cap)
            self.assertLessEqual(len(out), cap + len(out.splitlines()[0]), out)
            for block in data["blocks"]:
                if block["type"] == "excerpt":
                    seen += [
                        (block["path"], block["start"] + i)
                        for i in range(len(block["lines"]))
                    ]
            mark = data.get("truncated")
            if not mark:
                return seen, calls
            cursor = tuple(map(int, mark["resume"].split(":")))
            if resume:
                self.assertGreater(cursor, resume, "cursor must advance")
            resume = cursor
            self.assertLess(calls, 500)

    def test_truncation_names_next_selector_and_unprocessed(self):
        (self.root / "long.txt").write_text(
            "".join(f"line {i}\n" for i in range(1, 80))
        )
        out, data, _, facts = text(self.root, ["long.txt", "notes.txt"], cap=300)
        self.assertLessEqual(len(out), 300)
        mark = data["truncated"]
        first = int(mark["next"].split(":")[1].split("-")[0])
        self.assertTrue(mark["next"].endswith("-79"))
        self.assertIn(f"{first - 1} | line {first - 1}", out)
        self.assertNotIn(f"{first} | line {first}\n", out + "\n")
        self.assertTrue(
            out.endswith(f"TRUNCATED|next=long.txt:{first}-79|unprocessed=2")
        )
        self.assertTrue(facts[0]["truncated"])
        self.assertEqual(len(facts), 1)

    def test_regex_cursor_and_resume_through_later_windows_and_selectors(self):
        rows = [
            f"row {i:02d} " + "pad" * 8 + (" hit" if i in (5, 30, 55) else "")
            for i in range(1, 70)
        ]
        (self.root / "grid.txt").write_text("\n".join(rows) + "\n")
        specs = ["grid.txt:/hit/", "notes.txt:2-3", "grid.txt:60-62"]
        full, _, _, _ = text(self.root, specs, cap=250000, context=3)
        want = [
            (b["path"], b["start"] + i)
            for b in read(self.root, specs, 3, 250000)[0]["blocks"]
            if b["type"] == "excerpt"
            for i in range(len(b["lines"]))
        ]
        self.assertEqual(len(want), len(set(want)))
        out, data, _, _ = text(self.root, specs, cap=260, context=3)
        mark = data["truncated"]
        index, line = map(int, mark["resume"].split(":"))
        self.assertEqual(index, 1)
        self.assertNotIn("next", mark)
        self.assertTrue(re_in_first_window(line), line)
        self.assertIn(f"TRUNCATED|resume=1:{line}|unprocessed=2-3", out)
        seen, calls = self.drain(specs, 260, context=3)
        self.assertGreater(calls, 2)
        self.assertEqual(sorted(seen), sorted(want))
        self.assertEqual(len(seen), len(set(seen)))
        self.assertIn("2 | beta", full)

    def test_resume_skips_earlier_selectors_and_keeps_overlap_marks(self):
        specs = ["notes.txt:1-3", "notes.txt:2-5"]
        out, *_ = text(self.root, specs, resume=(2, 1))
        self.assertIn(f"-- {self.root}/notes.txt lines 2-3 already shown", out)
        self.assertNotIn("1 | alpha", out)
        out, *_ = text(self.root, specs, resume=(1, 3))
        self.assertTrue(out.startswith(f"==> {self.root}/notes.txt (lines 3-3 of 5)\n3 | gamma"))
        self.assertIn("lines 4-5", out)
        self.assertIn(f"-- {self.root}/notes.txt lines 2-3 already shown", out.replace("2-3", "2-3"))

    def test_single_enormous_line_is_cut_and_the_cursor_advances(self):
        tail = "".join(f"tail {i}\n" for i in range(40))
        (self.root / "wide.txt").write_text("x" * 600_000 + "\n" + tail)
        out, data, _, _ = text(self.root, ["wide.txt"], cap=400)
        self.assertLessEqual(len(out), 400)
        self.assertIn("[line cut]", out)
        self.assertEqual(data["blocks"][0]["cut"], [1])
        self.assertGreater(data["blocks"][0]["end"], 0)
        self.assertEqual(data["truncated"]["index"], 1)
        seen, calls = self.drain(["wide.txt"], 200)
        self.assertEqual(seen, [(str(self.root / "wide.txt"), n) for n in range(1, 42)])
        self.assertGreater(calls, 2)

    def test_tiny_cap_with_a_very_long_path_still_advances(self):
        deep = self.root
        for name in ("a" * 200, "b" * 200, "c" * 200, "d" * 200):
            deep = deep / name
        deep.mkdir(parents=True)
        (deep / "file.md").write_text("# Title\nbody\nmore\n")
        rel = deep.relative_to(self.root) / "file.md"
        seen, _ = self.drain([str(rel), f"{rel}#title"], 200)
        self.assertEqual(len(seen), 3)
        out, *_ = text(self.root, [f"{rel}#missing"], cap=200)
        self.assertLessEqual(len(out), 200)
        self.assertIn("heading_not_found", out)

    def test_outline_truncates_and_resumes(self):
        body = "".join(f"## Section {i}\n\n" for i in range(1, 60))
        (self.root / "many.md").write_text(body)
        seen, resume, calls = [], None, 0
        while True:
            calls += 1
            data, _, _ = read(self.root, ["many.md"], 3, 400, toc=True, resume=resume)
            self.assertLessEqual(len(render(data, 400)), 400)
            seen += [h["line"] for b in data["blocks"] for h in b["headings"]]
            mark = data.get("truncated")
            if not mark:
                break
            cursor = tuple(map(int, mark["resume"].split(":")))
            self.assertTrue(resume is None or cursor > resume)
            resume = cursor
        self.assertEqual(seen, list(range(1, 119, 2)))
        self.assertGreater(calls, 1)

    def test_budget_counts_errors_and_omissions(self):
        specs = [f"missing{i}.md" for i in range(30)]
        out, data, failed, _ = text(self.root, specs, cap=300)
        self.assertLessEqual(len(out), 300)
        self.assertTrue(failed)
        self.assertEqual(data["truncated"]["resume"].split(":")[1], "1")
        self.assertEqual(
            data["unprocessed"], [data["truncated"]["index"] + 1, len(specs)]
        )


def re_in_first_window(line):
    return 2 < line <= 8


class Facts(Tree):
    def test_facts_hold_no_text_and_share_a_revision_per_content(self):
        *_, facts = text(self.root, ["notes.txt:/gamma/", "notes.txt:1-2"])
        self.assertEqual(
            {k: v for k, v in facts[0].items()},
            facts[0] | {"sel": "regex", "target": "notes.txt"},
        )
        self.assertEqual(facts[0]["revision"], facts[1]["revision"])
        self.assertEqual(facts[0]["lines"], 5)
        self.assertEqual(facts[0]["ranges"], [[1, 5]])
        self.assertEqual(facts[1]["omitted"], 2)
        for fact in facts:
            self.assertNotIn("gamma", repr(fact))
        (self.root / "notes.txt").write_text("changed\n")
        *_, later = text(self.root, ["notes.txt"])
        self.assertNotEqual(later[0]["revision"], facts[0]["revision"])

    def test_bounded_ranges(self):
        (self.root / "grid").write_text("hit\nmiss\n" * 100)
        *_, facts = text(self.root, ["grid:/hit/"], context=0)
        self.assertEqual(len(facts[0]["ranges"]), 16)
        self.assertEqual(facts[0]["ranges_more"], 84)


class DocRoots(Tree):
    def setUp(self):
        super().setUp()
        self.cfg = repo(self.root) / "project.jsonc"
        self.home = self.root / "home"
        self.enterContext(patch.dict(os.environ, AIRSTACK_AOS_HOME=str(self.home)))
        self.docs = dict(pr="rules", docs="docs", extra="extra")
        self.aliases = dict(review="pr:x.md#Review focus", first="pr:x.md:1-2",
                            absent="pr:y.md", whole="pr:x.md")
        for folder in self.docs.values():
            (self.root / folder).mkdir()
            (self.root / folder / "x.md").write_text("# Review focus\n" + "body\n" * 60)
        self.save()
        self.roots = Roots(self.root, self.docs, self.aliases)

    def save(self):
        self.cfg.write_text(json.dumps(dict(id="demo", docs=self.docs, docAliases=self.aliases)))

    def cli(self, *args, status=0):
        result = subprocess.run([LAUNCHER, *args], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, status, result.stderr)
        return result.stderr if status == 2 else result.stdout.rstrip()

    def collect(self, *specs, cap=25000, **opts):
        return read(self.roots, specs, 3, cap, **opts)

    def test_follow_printed_command_through_sections_and_aliases(self):
        section = "docs:x.md#Review focus"
        specs = ["@first", section, "@whole", "notes.txt"]
        args = ["read", "--max-chars", "500", *specs]
        pages, lines = [], []
        for _ in range(20):
            out = self.cli(*args)
            self.assertLessEqual(len(out), 500)
            pages.append(out)
            lines.extend(row for row in out.splitlines() if " | " in row)
            if "TRUNCATED|" not in out:
                break
            self.assertTrue(out.startswith("Cut: more to read. The last 3 lines show the command."))
            remaining, command, marker = out.splitlines()[-3:]
            self.assertTrue(remaining.startswith("Still to read: "))
            self.assertTrue(marker.startswith("TRUNCATED|"))
            words = shlex.split(command.removeprefix("Run: "))
            self.assertEqual(words[:3], ["aos", "read", "--resume"])
            self.assertEqual(words[-len(specs):], specs)
            args = words[1:]
        else:
            self.fail("continuation did not finish")
        self.assertIn(f"Still to read: {section}, @whole, notes.txt", pages[0])
        self.assertNotIn("/docs/x.md", pages[0])
        self.assertIn(f"{section} (rest), @whole, notes.txt", pages[1])
        self.assertTrue(any("@whole (rest), notes.txt" in page for page in pages))
        self.assertNotIn("Cut: more to read", pages[-1])
        full = self.cli("read", *specs)
        self.assertEqual(lines, [row for row in full.splitlines() if " | " in row])

    def test_long_alias_and_json_cursor(self):
        args = ["read", "@review", "--max-chars", "450"]
        out = self.cli(*args)
        data = json.loads(self.cli(*args, "--json"))["result"]
        mark = data["truncated"]
        args = shlex.split(mark["command"])
        self.assertIn("--json", args)
        following = json.loads(self.cli(*args[1:]))["result"]
        self.assertEqual(following["blocks"][0]["start"], data["blocks"][0]["end"] + 1)
        self.assertIn("Run: " + mark["command"], render(data, 450))
        self.assertEqual(mark["remaining"], ["@review (rest)"])
        self.assertEqual(mark["reason"], "max_chars")
        self.assertIn(f"TRUNCATED|next={mark['next']}", render(data, 450))
        self.assertRegex(out, r"Run: aos read --resume 1:\d+ --max-chars 450 @review")
        self.assertEqual(self.cli("read", "@first"),
                         f"==> {self.root}/rules/x.md (lines 1-2 of 61)\n1 | # Review focus\n2 | body")

    def test_shorter_document_on_resume(self):
        out = self.cli("read", "@whole", "notes.txt", "--max-chars", "500")
        args = shlex.split(out.splitlines()[-2].removeprefix("Run: "))
        (self.root / "rules/x.md").write_text("short\n")
        resumed = self.cli(*args[1:])
        self.assertEqual(resumed.splitlines()[0], "@whole changed. Read it again: aos read @whole")
        self.assertIn("5 | epsilon", resumed)

    def test_default_limit_and_resume_options(self):
        (self.root / "guide.md").write_text("".join(f"## Part {i}\n" for i in range(3000)))
        for args in (["--toc", "guide.md"], ["-C", "0", "guide.md:/Part/"]):
            out = self.cli("read", *args)
            self.assertLessEqual(len(out), 25000)
            self.assertTrue(out.startswith("Cut: more to read. The last 3 lines show the command."))
            command = shlex.split(out.splitlines()[-2].removeprefix("Run: "))
            self.assertEqual(command[:3], ["aos", "read", "--resume"])
            self.assertEqual(command[4:], args)

    def test_exact_boundary(self):
        first = self.cli("read", "@whole")
        cap = len(first) + 1 + reader.TRAILER
        data, _, _ = self.collect("@whole", "docs:x.md", cap=cap)
        self.assertEqual(data["truncated"]["resume"], "2:1")
        self.assertEqual(render(data, cap).split("\nTRUNCATED|")[0], first)

    def test_mixed_and_aliases(self):
        args = ["read", "aos:setup.md:1-2", "pr:x.md", "docs:x.md", "extra:x.md", "notes.txt", "rules/x.md"]
        result = json.loads(self.cli(*args, "--json"))["result"]
        self.assertEqual(render(result, 25000), self.cli(*args))
        self.assertEqual([b["selector"] for b in result["blocks"]], args[1:])
        self.assertEqual(result["blocks"][-1]["type"], "omitted")
        excerpts = []
        for spec in ("@review", "pr:x.md#Review focus", "pr:x.md#review-focus", "pr:x.md#Review%20focus"):
            data, failed, facts = self.collect(spec)
            self.assertFalse(failed)
            excerpts.append(render(data, 25000))
            self.assertEqual(facts[0]["target"], "pr:x.md#review-focus")
        self.assertEqual(len(set(excerpts)), 1)
        self.assertIn("pr:x.md#review-focus", self.cli("read", "--toc", "@review"))
        self.assertIn("next=pr:x.md:", self.cli("read", "@whole", "--max-chars", "200"))
        self.assertIn("@first -> pr:x.md:1-2", self.cli("read", "--aliases"))
        self.aliases.clear()
        self.save()
        self.assertIn("No aliases", self.cli("read", "--aliases"))

    def test_errors(self):
        self.aliases["chain"] = "@first"
        data, failed, _ = self.collect("@first", "@revew", "@owner-2", "@first:1-2", "@chain",
                                       "@absent", "pr:xx.md", "other:x", "pr:x.md#Review foc")
        self.assertTrue(failed)
        good, typo, seat, suffix, chain, absent, missing, unknown, heading = data["blocks"]
        self.assertEqual(good["end"], 2)
        self.assertIn("@review", typo["similar"])
        self.assertIn("not seats", seat["detail"])
        self.assertEqual(chain["code"], "invalid_selector")
        self.assertEqual(suffix["code"], "invalid_selector")
        self.assertEqual(absent["code"], "not_found")
        self.assertEqual(absent["detail"], "@absent -> pr:y.md · no such file")
        self.assertEqual(missing["similar"], ["pr:x.md"])
        self.assertEqual(missing["tried"], str(self.root / "rules/xx.md"))
        self.assertEqual(missing["searched"], str(self.root / "rules"))
        self.assertEqual(unknown["next"], "aos read --dirs")
        self.assertIn("pr:x.md#review-focus", heading["similar"])

    def test_reserved_prefixes_take_priority_over_checkout_paths(self):
        (self.root / "pr").mkdir()
        (self.root / "notes").write_text("first\nsecond\n")
        self.docs.clear()
        self.save()
        for code in ("unconfigured_prefix", "config"):
            if code == "config":
                self.cfg.write_text("{")
            result = json.loads(self.cli("read", "--json", "docs:x.md", "pr:x.md", status=1))
            self.assertEqual([b["code"] for b in result["result"]["blocks"]], [code, code])
        self.save()
        self.assertIn("1 | first", self.cli("read", "notes:1-1"))

    def test_boundaries(self):
        (self.root / "rules/link").symlink_to(self.root / "notes.txt")
        (self.root / "outside").symlink_to(self.root.parent)
        self.docs["outside"] = "outside"
        data, _, facts = self.collect("pr:../x", "pr:/etc/passwd", "pr:link", "outside:x",
                                      "pr:.git/config", "aos:../other/guides/x.md")
        self.assertEqual([b["code"] for b in data["blocks"]],
                         ["outside_root", "invalid_selector", "outside_root",
                          "outside_root", "git_metadata", "outside_root"])
        self.assertFalse(any("target" in row for row in facts))

    def test_listing(self):
        base = self.root / "rules"
        (base / ".hidden").touch()
        (base / "escape").symlink_to(self.root / "notes.txt")
        (base / "sub").mkdir()
        for i in range(105):
            (base / f"x{i:03}.md").write_text("text")
        data, _, _ = self.collect("pr:", "pr:sub", "pr:sub/", "rules/sub")
        first, *subs = data["blocks"]
        self.assertEqual([b["count"] for b in subs], [0, 0, 0])
        self.assertEqual(first["shown"], 100)
        self.assertEqual(first["entries"][0]["kind"], "dir")
        self.assertEqual(first["entries"][1]["kind"], "link")
        self.assertEqual(sum(e["lines"] is not None for e in first["entries"]), 64)
        self.assertIn("8 more entries", render(data, 25000))
        self.assertNotIn(".hidden", str(first))

    def test_dirs_and_usage(self):
        self.docs.pop("pr")
        self.docs["other"] = "missing"
        self.save()
        dirs = self.cli("read", "--dirs", "--aliases")
        self.assertTrue(dirs.startswith("aos:"))
        self.assertIn(str(LAUNCHER.parents[1] / "guides"), dirs)
        self.assertIn("docs.other · missing", dirs)
        self.assertIn(str(self.root / "missing"), self.cli("read", "other:", status=1))
        self.assertIn('"pr": ".agents/skills/pr-protocol"', self.cli("read", "pr:", status=1))
        for args in (["--dirs", "x"], ["--aliases", "-C", "3"], ["--max-chars", "199", "x"],
                     ["x", "--max-chars", "250001"], ["x", "--resume", "2:1"], ["x", "--resume", "1:0"],
                     ["--bad"], ["x"] * 65, ["-C", "1001", "x"], []):
            error = json.loads(self.cli("read", "--json", *args, status=2))
            self.assertEqual(error["code"], "USAGE")
        self.assertIn("Find guides: aos read --dirs · aos read --aliases", self.cli("--help"))
        self.assertIn("aos read @testing @worktrees", self.cli("read", "--help"))

    def test_uninitialized_and_imports(self):
        self.cfg.unlink()
        self.cli("read", "aos:setup.md")
        self.cfg.write_text("{")
        out = self.cli("read", "aos:setup.md", "notes.txt", "pr:", "@test", status=1)
        self.assertIn("# Configure a checkout", out)
        self.assertIn("epsilon", out)
        self.assertEqual(out.count("|config|"), 2)
        self.assertFalse(self.home.exists())
        result = subprocess.run([sys.executable, "-X", "importtime", "-m", "aos.entry", "read", "aos:"],
                                capture_output=True, text=True, check=True)
        self.assertNotRegex(result.stderr, r"aos\.(docs\.expect|plugins|core\.store|adapters|integrations\.t3\.)")

    def test_role_reading_validation(self):
        def validate(reads):
            config.validate("runtime", {"roles": {"owner": {"reads": reads}}})

        validate([])
        validate(["missing.md", "@development", "docs:a.md:1-5"])
        for bad in ["first", "a:/rx/", "docs:", "folder/", "", None, "x" * 1025, "a\n"]:
            with self.subTest(bad=bad), self.assertRaisesRegex(ValueError, r"Invalid roles.owner.reads\[1\]"):
                validate(["first", bad])
        with self.assertRaisesRegex(ValueError, r"Invalid roles.owner.reads\[16\]"):
            validate([str(i) for i in range(17)])
        with self.assertRaisesRegex(ValueError, "Invalid roles.owner.reads"):
            validate("file.md")

    def test_validation(self):
        config.validate("project", {"id": "example"})
        config.validate("project", {"id": "example", "docs": {"here": "."}, "docAliases": self.aliases})
        for name, cases in {
            "docs": [[], {"aos": "."}, {f"k{i}": "." for i in range(33)},
                     *[{k: "."} for k in ("A", "", "0", "a"*33)],
                     *[{"pr": v} for v in (None, "", "/a", "x\\y", "a\0", "x/..", "x/.Git", "a//b",
                                          "./b", "b/", "x"*257)]],
            "docAliases": [[], {"a b": "."}, {f"k{i}": "." for i in range(201)},
                           *[{"x": v} for v in (1, "", "a"*1025, "a\n", "@other")]],
        }.items():
            for value in cases:
                with self.subTest(key=name, value=value), self.assertRaises(ValueError):
                    config.validate("project", {"id": "example", name: value})
