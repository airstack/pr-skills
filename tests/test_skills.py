"""Lint the installed skills against the 0.10 command surface."""

import re
import subprocess
import sys
import unittest
from pathlib import Path

from aos.host.catalog import DOCTOR
from aos.host.registry import Registry
from aos.plugins import installed

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"

GLOBAL_FLAGS = ("--operator", "--override", "--dry-run", "--json", "--version")
WORD = re.compile(r"[a-z][a-z-]*\Z")
REMOVED = re.compile(
    r"(?<![\w./-])aos(?:\s+--(?:operator|override|dry-run))*\s+(?:watch|message|wait|files\s+read)\b"
    r"|--fleet\b"
)
SPAN = re.compile(r"```.*?```|`[^`\n]+`", re.S)
USE = re.compile(r"(?<![\w./-])aos([ \t]+[^`\n;|&]+)")
MARKER = re.compile(r"TODO\(M\d\)")
START = re.compile(r"`aos seat start ([a-z][a-z-]*)")



def setup_paths():
    """Setup commands that cli.main dispatches before the registry, such as `project init`."""
    source = (ROOT / "aos/host/cli.py").read_text()
    from aos.host.setup import parser

    paths = {" ".join(m) for m in re.findall(r'argv\[:2\] == \["([a-z]+)", "([a-z]+)"\]', source)}
    for command in ("install", "update", "list", "prune", "fork", "fork apply", "fork drop", "skills install", "skills update"):
        parser().parse_args(command.split())
        paths.add("setup " + command)
    return paths


def commands(text):
    """Yield the word sequence after each `aos` in code spans and blocks."""
    for span in SPAN.findall(text):
        for match in USE.finditer(span.replace("\\\n", " ")):
            tokens = match.group(1).split()
            while tokens and tokens[0] in GLOBAL_FLAGS:
                tokens.pop(0)
            tokens = [t.strip("`.,;:") for t in tokens]
            if tokens and WORD.match(tokens[0]):
                yield tokens


def resolve(tokens, known):
    """Return the longest known path that the tokens start with, or None."""
    words = []
    for token in tokens[:3]:
        if WORD.match(token) or (words == ["inbox"] and token == "--wait"):
            words.append(token)
        else:
            break
    for n in range(len(words), 0, -1):
        path = " ".join(words[:n])
        if path in known:
            rest = words[n : n + 1]
            # A lowercase word after a path that has subcommands is an unknown verb.
            if rest and any(k.startswith(path + " ") for k in known):
                return None
            return path
    return None


def skill_files():
    return sorted(SKILLS.rglob("*.md"))


class SkillLint(unittest.TestCase):
    def setUp(self):
        self.registry = Registry()
        for plugin in installed():
            self.registry.add(plugin)
        self.known = set(self.registry.commands) | setup_paths() | {"git", "gh", "read", DOCTOR}

    def test_starters_are_prompts(self):
        from aos.docs.standard import STANDARD_ALIASES

        for name in STANDARD_ALIASES:
            lines = (ROOT / f"guides/starters/{name}.md").read_text().splitlines()
            self.assertEqual(lines[0], "---")
            self.assertTrue(lines[1].startswith("description: "))
            self.assertEqual(lines[2], "---")
            lines = lines[3:]
            self.assertTrue(lines[0].startswith("# "))
            self.assertIn("aos read 'aos:setup.md#aliases-and-starters'", lines[2])
            prompts = [line for line in lines[3:] if line]
            self.assertTrue(prompts)
            for prompt in prompts:
                if name == "improve" and not prompt.startswith("#"):
                    continue
                self.assertRegex(prompt, r"^## .+\?$")
            for span in SPAN.findall("\n".join(lines)):
                if name == "testing" and span.startswith("`aos pr tests publish "):
                    self.check_commands(span)
                    continue
                self.assertTrue(span.startswith("`aos read "), span)

    def test_role_aliases_follow_seat_start(self):
        for skill in SKILLS.glob("*/SKILL.md"):
            text = skill.read_text()
            if skill.parent.name in ("pr-session-analyze", "pr-skills-improve"):
                self.assertNotIn("aos seat start", text)
                continue
            if "aos read @" in text:
                start = text.index("aos seat start ")
                self.assertLess(text.index("\n\n", start), text.index("aos read @"), skill)
        owner = (SKILLS / "pr-owner/SKILL.md").read_text()
        self.assertIn("`aos read @review`", owner.split("## Review")[1].split("## Land")[0])
        security = (SKILLS / "pr-security-reviewer/SKILL.md").read_text()
        self.assertIn("`aos read @security pr:review/security.md`", security)

    def test_skills_exist(self):
        self.assertTrue((SKILLS / "pr-protocol/protocol.md").exists())
        self.assertFalse((SKILLS / "pr-protocol/SKILL.md").exists())
        self.assertGreater(len(skill_files()), 10)
        self.assertIn("project init", setup_paths())

    def test_no_removed_commands(self):
        for path in skill_files():
            for number, line in enumerate(path.read_text().splitlines(), 1):
                with self.subTest(file=path.name, line=number):
                    self.assertIsNone(REMOVED.search(line), line)

    def test_no_milestone_markers(self):
        for path in skill_files():
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.assertIsNone(MARKER.search(path.read_text()))

    def check_commands(self, text):
        from contextlib import redirect_stdout
        from io import StringIO

        for span in SPAN.findall(text):
            for line in span.replace("\\\n", " ").splitlines():
                for command in re.split(r"&&|[;|]", line):
                    if re.search(r"\bgh\s+(pr|issue)\s", command):
                        self.assertRegex(command, r"\s--repo(?:=|\s)\S", command)
        for tokens in commands(text):
            path = resolve(tokens, self.known)
            self.assertIsNotNone(path, tokens)
            args = tokens[len(path.split()):]
            if path == "report":
                self.assertTrue(args, tokens)
                self.assertRegex(args[0], r"^(?:<.+>|@.+|(?:pr|issue|lane|board):.+)$")
            flags = set(re.findall(r"(?<!\w)--[\w-]+", " ".join(args))) - set(GLOBAL_FLAGS)
            if path == "report" and flags:
                from aos.plugins.report import parse
                self.assertTrue(parse(args[:args.index(">")] if ">" in args else args).handoff, tokens)
                continue
            if flags:
                if path == "read":
                    from aos.docs.command import HELP
                    self.assertFalse(flags - set(re.findall(r"--[\w-]+", HELP)))
                    continue
                self.assertIn(path, self.registry.parsers, f"Cannot check flags for aos {path}: {flags}")
                output = StringIO()
                with redirect_stdout(output), self.assertRaises(SystemExit) as exit:
                    self.registry.parsers[path](["--help"])
                self.assertEqual(exit.exception.code, 0)
                known = set(re.findall(r"--[\w-]+", output.getvalue()))
                self.assertFalse(flags - known, (path, flags - known))

    def test_commands_exist(self):
        for path in skill_files():
            with self.subTest(file=str(path.relative_to(ROOT))):
                self.check_commands(path.read_text())

    def test_invalid_commands(self):
        for command in ("aos read --bad", "aos setup install --bad", "aos doctor --bad",
                        "aos report", "aos pr create --draftt", "gh pr view 1",
                        "aos pr create --branch b --title title --draftt", "gh issue list"):
            with self.subTest(command=command), self.assertRaises(AssertionError):
                self.check_commands(f"`{command}`")

    def test_started_roles_have_guidance(self):
        """Every role started by a skill has its own instructions."""
        for path in skill_files():
            for role in START.findall(path.read_text()):
                with self.subTest(file=str(path.relative_to(ROOT)), role=role):
                    self.assertTrue((SKILLS / f"pr-{role}" / "SKILL.md").exists())

    def test_seat_start_points_to_source_skill(self):
        from aos.plugins.coordination import protocol

        text = protocol("owner")
        self.assertIn("# Shared rules", text)
        self.assertNotIn("# Owner", text)
        self.assertIn(str(SKILLS / "pr-owner/SKILL.md"), text)

    def test_worktree_rule_reaches_owners_and_reviewers(self):
        from aos.plugins.coordination import protocol

        for role in ("owner", "reviewer", "security-reviewer"):
            text = protocol(role)
            self.assertIn("Install dependencies in your own worktree", text)
            self.assertIn("Never link `node_modules` or other dependency directories to another checkout", text)

    def test_owner_reader_briefs_and_rechecks(self):
        owner = (SKILLS / "pr-owner/SKILL.md").read_text()
        for role in ("reviewer", "security-reviewer"):
            command = f"aos seat start {role} --return-to"
            self.assertIn(command, owner)
            reader = (SKILLS / f"pr-{role}/SKILL.md").read_text()
            self.assertIn(command, reader)
            self.assertNotIn("--delegated", reader)
            self.assertIn("own session", reader)
        self.assertIn("shares your seat", owner)
        for text in (owner, (SKILLS / "pr-protocol/review/reviewer.md").read_text()):
            self.assertIn("independent replacement of the required tier", text)
            self.assertIn("GitHub", text)
            self.assertIn("outstanding findings", text)
            self.assertRegex(text, r"(?:Omit earlier findings from|For) an initial cold read")
            self.assertIn("recheck", text)

    def test_dispatch_with_only_a_available(self):
        protocol = (SKILLS / "pr-protocol/protocol.md").read_text()
        with self.subTest(brief="Ordered alternatives B, A", outcome="Use A"):
            self.assertIn("ordered alternatives", protocol)
            self.assertIn("first available match", protocol)
        with self.subTest(brief="Independent readers A and B", outcome="Report missing B"):
            self.assertIn("separate independent session", protocol)
            self.assertIn("before substituting", protocol)
            self.assertIn("Name the coverage gap", protocol)
            self.assertIn("Never count one reader twice", protocol)

    def test_compaction_facts(self):
        from aos.plugins.coordination import protocol

        text = protocol("owner")
        for fact in ("send `/compact` to thread `$T3CODE_THREAD_ID` with `t3_thread_send`\n  and `mode: queue`",
                     "`mode: auto` adds plain text to the running turn",
                     "A delegated T3 thread has its own ID",
                     "A native subagent can inherit its parent's ID, so it never compacts",
                     "Without T3, only the harness compacts"):
            self.assertIn(fact, text)

    def test_repeat_notice_and_completed_wait(self):
        from aos.plugins.coordination import protocol

        for role in ("director", "coordinator"):
            text = protocol(role)
            skill = (SKILLS / f"pr-{role}/SKILL.md").read_text()
            self.assertIn("STRANDED", skill)
            self.assertIn("t3_thread_send thread=<id>", skill)
            self.assertIn("no new information or decision and your wait is live, skip repeated inspection", text)
            self.assertIn("If yours finished or is missing, run `aos inbox --wait`", text)
            self.assertIn("Still resume your seat after compaction", text)
            self.assertIn("Handle new blockers and questions", text)

    def test_builder_progress_and_child_return(self):
        for role in ("implementer", "owner", "coordinator"):
            text = (SKILLS / f"pr-{role}/SKILL.md").read_text()
            self.assertIn("plan", text)
            self.assertIn("a push, a PR, a blocker or a named run with an ETA", text)
        implementer = (SKILLS / "pr-implementer/SKILL.md").read_text()
        self.assertNotIn("In your own session, run `aos seat retire`", implementer)
        self.assertIn("Do not run `aos seat retire`", implementer)
        for role in ("owner", "reviewer", "security-reviewer"):
            text = (SKILLS / f"pr-{role}/SKILL.md").read_text()
            self.assertNotIn("aos seat retire", text)
        protocol = (SKILLS / "pr-protocol/protocol.md").read_text()
        self.assertIn("automatically retires an idle seat", protocol)
        self.assertIn("A supervisor can use `aos seat retire @<alias>`", protocol)

    def test_role_skills_locate_the_launcher_before_first_use(self):
        # seat start prints pr-protocol only after it succeeds, so each role
        # skill must say where `aos` lives before its first command.
        for path in SKILLS.glob("pr-*/SKILL.md"):
            text = path.read_text()
            first = text.find("aos seat start")
            if first < 0:
                continue
            with self.subTest(path.parent.name):
                self.assertIn("`.aos/aos`", text[:first])
                self.assertIn('$(dirname "$(git rev-parse --path-format=absolute --git-common-dir)")/.aos/aos', text[:first])
                self.assertNotIn("`aos read pr:protocol.md`", text)
                self.assertRegex(text, r"prints? the shared rules, so do not read them again")

    def test_frontmatter(self):
        for skill in sorted(SKILLS.glob("pr-*/SKILL.md")):
            with self.subTest(skill=skill.parent.name):
                head = skill.read_text().split("---")[1]
                self.assertIn(f"name: {skill.parent.name}\n", head)
                self.assertRegex(head, r"\ndescription: \S")

    def test_links_resolve(self):
        subprocess.run([sys.executable, ROOT / "scripts/check-references.py"], check=True)

    def test_owner_reads_scope_before_delegation_and_checks_closures(self):
        owner = (SKILLS / "pr-owner/SKILL.md").read_text()
        self.assertLess(owner.index("aos issue view"), owner.index("[implementer]"))
        self.assertLess(owner.index("aos pr claim"), owner.index("## Review"))
        self.assertIn("--lane", owner)
        landing = (SKILLS / "pr-protocol/landing.md").read_text()
        for term in (
            "retargeting",
            "closingIssuesReferences",
            "Recheck an open issue twice",
            "integrated tree",
            "base moves",
        ):
            self.assertIn(term, landing)
        reviewer = (SKILLS / "pr-protocol/review/reviewer.md").read_text()
        self.assertIn("--approve-comment", reviewer)

    def test_owner_stack_recipe_finds_first_stale_layer(self):
        import tempfile
        import subprocess

        with tempfile.TemporaryDirectory() as cwd:

            def git(*args):
                return subprocess.check_output(
                    [
                        "git",
                        "-c",
                        "user.name=Test",
                        "-c",
                        "user.email=t@example.org",
                        *args,
                    ],
                    cwd=cwd,
                    text=True,
                ).strip()

            git("init", "-q")
            tree = git("write-tree")
            parent = None
            for layer in ("main", "bottom", "middle", "top"):
                parent = git(
                    "commit-tree",
                    tree,
                    "-m",
                    layer,
                    *(["-p", parent] if parent else []),
                )
                git("update-ref", "refs/heads/" + layer, parent)
            git("remote", "add", "origin", ".")
            owner = (SKILLS / "pr-owner/SKILL.md").read_text()
            recipe = owner.split("```sh\ncheck_stack", 1)[1].split("```", 1)[0]

            def run():
                return subprocess.run(
                    [
                        "sh",
                        "-c",
                        "check_stack" + recipe + "\ncheck_stack main bottom middle top",
                    ],
                    cwd=cwd,
                    capture_output=True,
                    text=True,
                )

            self.assertEqual(run().returncode, 0)
            git(
                "update-ref",
                "refs/heads/bottom",
                git("commit-tree", tree, "-m", "advance", "-p", "bottom"),
            )
            result = run()
            self.assertEqual(result.returncode, 1)
            self.assertIn("First stale layer: middle", result.stdout)
            self.assertIn("target mismatch", owner)

    def test_integrated_generator_check_after_base_move(self):
        import subprocess
        import tempfile

        landing = (SKILLS / "pr-protocol/landing.md").read_text()
        self.assertIn("generator consistency check on the current integrated tree", landing)
        self.assertIn("If the base moves, discard earlier results and rerun the check", landing)
        self.assertIn("scratch merge of the exact head into the current base", landing)

        with tempfile.TemporaryDirectory() as cwd:
            def git(*args):
                return subprocess.check_output(
                    ["git", "-c", "user.name=Test", "-c", "user.email=t@example.org", *args],
                    cwd=cwd, text=True,
                ).strip()

            def revision(files, *parents):
                for name, text in files.items():
                    (Path(cwd) / name).write_text(text)
                    git("add", name)
                return git("commit-tree", git("write-tree"), "-m", "fixture", *parents)

            git("init", "-q")
            base = revision({"input": "v1", "output": "V1"})
            head = revision({"feature": "change"}, "-p", base)
            for file, valid in (("unrelated", True), ("input", False)):
                git("read-tree", base)
                moved = revision({file: "v2"}, "-p", base)
                tree = git("merge-tree", "--write-tree", moved, head)
                generated = git("show", tree + ":input").upper()
                self.assertEqual(generated == git("show", tree + ":output"), valid)

    def test_resolver(self):
        known = {"inbox", "inbox --wait", "inbox send", "pr tests", "pr tests publish", "report"}
        self.assertEqual(resolve(["inbox", "--wait"], known), "inbox --wait")
        self.assertEqual(resolve(["inbox", "--seat", "@x"], known), "inbox")
        self.assertEqual(resolve(["pr", "tests", "publish", "4"], known), "pr tests publish")
        self.assertEqual(resolve(["report", "pr:4"], known), "report")
        self.assertIsNone(resolve(["inbox", "sned"], known))
        self.assertIsNone(resolve(["watch"], known))
        self.assertTrue(REMOVED.search("aos files read f1"))
        self.assertFalse(REMOVED.search("aos inbox attachment f1 and aos inbox read m2"))
        self.assertFalse(REMOVED.search("run aos --override read x"))
        for path in SKILLS.glob("*/SKILL.md"):
            self.assertNotIn("../pr-protocol/", path.read_text())


if __name__ == "__main__":
    unittest.main()
