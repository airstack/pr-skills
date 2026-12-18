"""Run targeted reads through installed launchers with no seat, store or provider."""

import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from aos.distribution.packaging import prepare
from aos.plugins.runtime.reader import render
from scripts.candidate import candidate

FOOTER = re.compile(r"\n?\[aos:trace:([A-Za-z0-9_-]{8})\]\n?$")
SECRET = "needle-7f3a-unique"
REVIEW = f"""\
# Review

General words about reviews.

## Intake

Collect the PR and the head.

## Corrections

Return the fix to the original reviewer.
Never reread unrelated sections. {SECRET}

### Escalation

Ask the owner.

## Closing

Report once.
"""


def reference_tree(root):
    """Twelve reference pages. Only one holds the procedure for the task."""
    docs = root / "docs"
    (docs / "sub").mkdir(parents=True)
    (docs / "review.md").write_text(REVIEW)
    for number in range(1, 12):
        sections = "".join(
            f"## Topic {number}.{part}\n\n"
            + f"Unrelated filler {number}.{part}. " * 40
            + "\n\n"
            for part in range(1, 6)
        )
        (docs / f"ref{number:02d}.md").write_text(f"# Reference {number}\n\n{sections}")
    (docs / "sub/local.md").write_text("# Local\nonly under docs/sub\n")
    (root / "policy.md").write_text("".join(f"rule {n}\n" for n in range(1, 41)))


def git(repo, *args):
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=t",
            "-c",
            "user.email=t@example.invalid",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=repo,
        env={
            **os.environ,
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_SYSTEM": os.devnull,
        },
        check=True,
        capture_output=True,
    )


class Launcher:
    """One installed checkout. Seats and execution variables are never set."""

    def __init__(self, root, cache):
        self.root = root
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("AOS_")},
            "AOS_RUNTIME_CACHE": str(cache),
            "GIT_CONFIG_GLOBAL": os.devnull,
        }

    def run(self, *args, cwd=None, code=0):
        result = subprocess.run(
            [str(self.root / ".aos-pr-skills/aos"), *args],
            cwd=cwd or self.root,
            env=self.env,
            text=True,
            capture_output=True,
            timeout=20,
            check=False,
        )
        assert result.returncode == code, (
            result.returncode,
            result.stderr,
            result.stdout,
        )
        assert "Traceback" not in result.stderr, result.stderr
        return result

    def body(self, *args, **kwargs):
        return FOOTER.sub("", self.run(*args, **kwargs).stdout)

    def json(self, *args, **kwargs):
        return json.loads(self.run(*args, "--json", **kwargs).stdout)


def install(path, cache):
    candidate(path)
    subprocess.run(["git", "init", "-q", path], check=True)
    reference_tree(path)
    git(path, "add", "docs", "policy.md")
    git(path, "commit", "-qm", "reference tree")
    prepare(path)
    return Launcher(path, cache)


def link(main, path, cache):
    """A linked worktree with its own pinned launcher, as an installed agent has."""
    git(main, "worktree", "add", "-q", str(path), "-b", "linked")
    build = path.parent / "linked-build"
    candidate(build)
    for name in (".aos-pr-skills", ".agents"):
        (build / name).rename(path / name)
    prepare(path)
    return Launcher(path, cache)


class TargetedReads(TestCase):
    @classmethod
    def setUpClass(cls):
        base = Path(cls.enterClassContext(TemporaryDirectory()))
        cls.enterClassContext(
            patch.dict(
                os.environ,
                AOS_RUNTIME_CACHE=str(base / "cache"),
                GIT_CONFIG_GLOBAL=os.devnull,
            )
        )
        cls.fresh = install(base / "fresh", base / "cache")
        cls.main = install(base / "main", base / "cache")
        cls.linked = link(cls.main.root, base / "linked", base / "cache")
        # One ordinary work command creates the events store of this clone.
        cls.main.run("protocol", "pr-merger")

    def test_no_events_store_means_no_creation_footer_or_trace_field(self):
        launcher, common = self.fresh, self.fresh.root / ".git"
        before = sorted(p.name for p in common.iterdir())
        result = launcher.run("read", "docs/review.md#corrections", "policy.md:1-2")
        self.assertNotIn("[aos:trace:", result.stdout + result.stderr)
        self.assertIn("==> docs/review.md (lines 9-17 of 20)", result.stdout)
        self.assertIn(
            "==> policy.md (lines 1-2 of 40)\n1 | rule 1\n2 | rule 2\n", result.stdout
        )
        self.assertNotIn("trace", launcher.json("read", "policy.md:1-1"))
        launcher.run("read", "--toc", "docs/review.md")
        launcher.run("read", "missing.md", code=1)
        self.assertEqual(sorted(p.name for p in common.iterdir()), before)
        self.assertFalse((common / "aos").exists())
        self.assertFalse((common / "aos-scoped-v1").exists())

    def test_subdirectory_resolves_from_the_checkout_root(self):
        sub = self.main.root / "docs/sub"
        out = self.main.body("read", "docs/sub/local.md", "policy.md:1-1", cwd=sub)
        self.assertIn("==> docs/sub/local.md (lines 1-2 of 2)\n1 | # Local\n", out)
        self.assertIn("==> policy.md (lines 1-1 of 40)", out)
        # A path relative to the subdirectory is not found. The root is the base.
        result = self.main.run("read", "local.md", cwd=sub, code=1)
        self.assertIn("ERROR|1|not_found", result.stdout)

    def test_linked_worktree_reads_its_own_files_and_shares_file_keys(self):
        (self.linked.root / "scratch.md").write_text("linked 1\nlinked 2\n")
        (self.main.root / "scratch.md").write_text("main 1\nmain 2\n")
        sub = self.linked.root / "docs/sub"
        self.assertIn("2 | linked 2", self.linked.body("read", "scratch.md", cwd=sub))
        self.assertIn("2 | main 2", self.main.body("read", "scratch.md"))
        keys = {}
        for name, launcher in (("main", self.main), ("linked", self.linked)):
            alias = launcher.json("read", "docs/review.md:1-3")["trace"]
            detail = self.main.json("events", "trace", alias)["data"]
            event = self.events(detail, "read.excerpt")[0]["attributes"]
            keys[name] = (event["file"], event["revision"])
        self.assertEqual(keys["main"], keys["linked"])
        self.assertEqual(len(keys["main"][0]), 24)

    def events(self, detail, name):
        return [
            event
            for span in detail["spans"]
            for event in span["events"]
            if event["name"] == name
        ]

    def test_telemetry_records_selection_ranges_and_revision_without_text(self):
        regex = "Corrections? ."
        result = self.main.run(
            "read",
            "docs/review.md#corrections",
            f"docs/review.md:/{regex}/",
            "docs/review.md:1-3",
        )
        alias = FOOTER.search(result.stdout)[1]
        detail = self.main.json("events", "trace", alias)["data"]
        self.assertEqual(detail["operation"], "read")
        events = self.events(detail, "read.excerpt")
        self.assertEqual(
            [e["attributes"]["selection"] for e in events],
            ["heading", "regex", "range"],
        )
        first = events[0]["attributes"]
        self.assertEqual(first["ranges"], [[9, 17]])
        self.assertEqual(first["lines"], 20)
        self.assertEqual(first["emitted"], 9)
        self.assertEqual(first["truncated"], False)
        self.assertEqual(len(first["revision"]), 16)
        self.assertEqual(events[2]["attributes"]["omitted"], 0)
        # Outlines are a separate event name from body reads.
        outline = self.main.json("read", "--toc", "docs/review.md")
        found = self.main.json("events", "trace", outline["trace"])["data"]
        self.assertEqual(len(self.events(found, "read.outline")), 1)
        self.assertEqual(self.events(found, "read.excerpt"), [])
        # Nothing readable from the document or the pattern reaches the store.
        raw = b"".join(
            path.read_bytes()
            for path in (self.main.root / ".git/aos").glob("events.sqlite*")
        )
        for needle in (SECRET, "Return the fix", "Corrections?", "Corrections? ."):
            self.assertNotIn(needle.encode(), raw)
        # An edit changes the revision. The file key stays.
        path = self.main.root / "docs/review.md"
        original = path.read_text()
        self.addCleanup(path.write_text, original)
        path.write_text(original + "extra\n")
        alias = self.main.json("read", "docs/review.md:1-3")["trace"]
        later = self.events(
            self.main.json("events", "trace", alias)["data"], "read.excerpt"
        )
        changed = later[0]["attributes"]
        self.assertNotEqual(changed["revision"], first["revision"])
        self.assertEqual(changed["file"], first["file"])

    def test_json_and_text_agree_for_every_selector_kind(self):
        specs = [
            "docs/review.md#corrections",
            "docs/review.md:20-25",
            "docs/review.md:/Report|Intake/",
            "policy.md:5-6",
            "missing.md",
            "docs/review.md#absent",
        ]
        for cap in ("25000", "400"):
            args = ["read", "--max-chars", cap, *specs]
            code = 1 if cap == "25000" else 0
            text = self.main.run(*args, code=code).stdout
            payload = self.main.json(*args, code=code)
            self.assertEqual(payload["ok"], not code)
            self.assertEqual(
                FOOTER.sub("", text).rstrip("\n"), render(payload["data"], int(cap))
            )
        outline = ["read", "--toc", "docs/review.md", "docs/ref01.md"]
        text = self.main.run(*outline).stdout
        payload = self.main.json(*outline)
        self.assertEqual(
            FOOTER.sub("", text).rstrip("\n"), render(payload["data"], 25000)
        )

    def test_continuation_by_selector_and_cursor_finishes_the_read(self):
        cap = "500"
        first = self.main.json(
            "read", "--max-chars", cap, "policy.md", "docs/review.md"
        )
        mark = first["data"]["truncated"]
        self.assertEqual(mark["index"], 1)
        self.assertEqual(first["data"]["unprocessed"], [2, 2])
        rest = self.main.body("read", "--max-chars", "25000", mark["next"])
        self.assertTrue(
            rest.startswith(
                f"==> policy.md (lines {mark['next'].split(':')[1].split('-')[0]}-40 of 40)"
            )
        )
        resumed = self.main.body(
            "read",
            "--max-chars",
            "25000",
            "--resume",
            mark["resume"],
            "policy.md",
            "docs/review.md",
        )
        self.assertIn("==> docs/review.md (lines 1-20 of 20)", resumed)
        self.assertIn("40 | rule 40", resumed)
        self.assertNotIn("1 | rule 1\n", resumed)

    def test_targeted_excerpts_beat_a_scripted_full_tree_read(self):
        """Same task: find the correction procedure. Compare invocations and bytes."""
        launcher = self.main
        pages = sorted(p.name for p in (launcher.root / "docs").glob("*.md"))
        loop_calls, loop_bytes, found = 0, 0, False
        for name in pages:
            out = launcher.body("read", f"docs/{name}")
            loop_calls += 1
            loop_bytes += len(out)
            found = found or "Return the fix to the original reviewer." in out
        self.assertTrue(found)
        out = launcher.body("read", "docs/review.md#corrections", "policy.md:1-3")
        self.assertIn("Return the fix to the original reviewer.", out)
        self.assertIn("### Escalation", out)
        for unrelated in ("Collect the PR", "Report once.", "Unrelated filler"):
            self.assertNotIn(unrelated, out)
        self.assertEqual(out.count("==> "), 2)
        self.assertGreater(loop_calls, 10)
        self.assertLess(len(out) * 10, loop_bytes)
        # The outline lets an agent without a link find the same section.
        outline = launcher.body("read", "--toc", "docs/review.md")
        self.assertIn("'docs/review.md#corrections'", outline)
        self.assertNotIn("Return the fix", outline)
