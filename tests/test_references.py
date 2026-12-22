import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from aos import LIB
from aos.docs.check import Checker, STANDARD_ALIASES
from aos.docs.roots import Roots


class References(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.guides = self.root / "guides"
        self.guides.mkdir()
        folder = self.guides / "starters"
        folder.mkdir()
        for name in STANDARD_ALIASES:
            (folder / (name + ".md")).touch()
        pr = self.root / "skills/pr-protocol"
        pr.mkdir(parents=True)
        self.path = pr / "protocol.md"
        self.path.write_text("# Héllo world\n")
        self.roots = Roots(self.root, {"pr": "skills/pr-protocol", "docs": "skills"},
                           dict.fromkeys(STANDARD_ALIASES, "pr:protocol.md"))
        self.roots.release = self.root

    def check(self, ci=True):
        checker = Checker(self.roots, ci=ci)
        checker.run([(self.path, self.root)])
        return [(p["line"], p["target"], p["reason"]) for p in checker.problems]

    def test_links_reads_and_lines(self):
        self.path.write_text("""# Héllo world
[ok](#H%C3%A9llo%20world) [bad](missing.md)
[old]: protocol.md#gone
[web](https://example.org) [file](<name>) `[code](missing)`
aos read pr:prose.md
````sh
aos read --toc -C 2 --resume 1:2 --max-chars 500 'pr:protocol.md#Héllo world' pr:no.md | cat
```
[code](missing)
aos read pr:fenced.md && other
````
`aos read docs:<file>.md @<name> ... $var * {x} …`
`aos read pr:bad.md ; ignored` and `aos read pr:other.md > ignored`
""")
        self.assertEqual(self.check(), [
            (2, "missing.md", "broken_link"), (3, "protocol.md#gone", "heading_not_found"),
            (7, "pr:no.md", "not_found"), (10, "pr:fenced.md", "not_found"),
            (13, "pr:bad.md", "not_found"), (13, "pr:other.md", "not_found"),
        ])

    def test_shell_boundaries(self):
        self.path.write_text("""~~~sh
aos read pr:a;
aos read pr:b|head
aos read pr:c 2>/dev/null
aos read pr:d >>log
aos read pr:e || aos read pr:f
aos read pr:g  # don't read this
~~~
`aos read pr:h&&aos read pr:i`
`aos read pr:protocol.md#missing`
""")
        self.assertEqual(self.check(), [
            (2, "pr:a", "not_found"), (3, "pr:b", "not_found"),
            (4, "pr:c", "not_found"), (5, "pr:d", "not_found"),
            (6, "pr:e", "not_found"), (6, "pr:f", "not_found"),
            (7, "pr:g", "not_found"), (9, "pr:h", "not_found"),
            (9, "pr:i", "not_found"), (10, "pr:protocol.md#missing", "heading_not_found"),
        ])

    def test_only_ci_restricts_shipped_selectors_and_links(self):
        self.roots.aliases["custom"] = "pr:protocol.md"
        self.path.write_text("[bad](missing)\n`aos read @review @custom docs: skills/pr-protocol/`")
        self.assertEqual(self.check(False), [])
        self.assertEqual(self.check(), [(1, "missing", "broken_link"),
                                       (2, "@custom", "invalid_selector"),
                                       (2, "docs:", "invalid_selector"),
                                       (2, "skills/pr-protocol/", "invalid_selector")])

    def test_configuration_and_aliases(self):
        self.roots.docs["docs"] = "moved"
        self.roots.aliases.update(a="pr:gone", b="pr:protocol.md:2-",
                                  c="pr:protocol.md:/[/", d="pr:protocol.md#gone",
                                  e="@review", f="pr:../outside", g="pr:protocol.md:/absent/")
        self.assertEqual(self.check(), [
            (1, "docs.docs", "missing_dir"), (1, "pr:gone", "not_found"),
            (1, "pr:protocol.md:2-", "invalid_range"), (1, "pr:protocol.md:/[/", "invalid_selector"),
            (1, "pr:protocol.md#gone", "heading_not_found"), (1, "@review", "invalid_selector"),
            (1, "pr:../outside", "outside_root"),
        ])

    def test_starters(self):
        folder = self.guides / "starters"
        self.roots.aliases["security"] = "aos:starters/security.md"
        checker = Checker(self.roots)
        self.assertEqual(checker.run([])["starters"], 1)
        self.assertEqual(checker.problems, [])
        self.assertEqual(self.check(), [])
        (folder / "review.md").unlink()
        self.assertEqual(self.check(), [(1, "review.md", "not_found")])

    def test_budget_includes_alias_targets_once(self):
        for index in range(5):
            path = self.guides / str(index)
            path.write_bytes(b"x" * (2 * 1024 * 1024))
            self.roots.aliases["x" + str(index)] = "aos:" + path.name
        checker = Checker(self.roots)
        checker.run([])
        self.assertTrue(checker.partial)
        self.assertEqual(len(checker.docs), 4)

    def test_script_fixture_break(self):
        for folder in ("aos", "tests/fixtures/docs-consumer"):
            shutil.copytree(LIB / folder, self.root / folder, ignore=shutil.ignore_patterns("__pycache__"))
        (self.root / "scripts").mkdir()
        script = self.root / "scripts/check-references.py"
        shutil.copyfile(LIB / "scripts/check-references.py", script)
        self.path.write_text("# Heading\n\n`aos read pr:gone.md`")
        result = subprocess.run([sys.executable, script], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertEqual(result.stdout.strip(), "skills/pr-protocol/protocol.md:3 · pr:gone.md · not_found")
