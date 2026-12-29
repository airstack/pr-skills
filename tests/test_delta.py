import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parents[1] / "skills"
REFERENCE = "pr-protocol/review/delta.md"


class Delta(unittest.TestCase):
    def test_links(self):
        for role in ("pr-owner/SKILL.md", "pr-ruler/SKILL.md", "pr-protocol/review/reviewer.md"):
            self.assertIn("aos read pr:review/delta.md", (SKILLS / role).read_text())

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.git("init", "-b", "main")
        self.git("config", "user.name", "Tester")
        self.git("config", "user.email", "test@example.org")
        self.git("remote", "add", "origin", ".")
        self.commit("initial")
        self.git("checkout", "-b", "topic")
        self.reviewed = self.commit("reviewed")

    def git(self, *args, code=0):
        result = subprocess.run(["git", *args], cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return result.stdout.strip()

    def commit(self, value, file="file"):
        (self.root / file).write_text(value + "\n")
        self.git("add", file)
        self.git("commit", "-m", value)
        return self.git("rev-parse", "HEAD")

    def delta(self, stale=False, shell="sh", folder="."):
        self.git("update-ref", "refs/pull/1/head", "topic")
        script = (SKILLS / REFERENCE).read_text().split("```sh")[1].split("```")[0]
        new = self.reviewed if stale else self.git("rev-parse", "topic")
        result = subprocess.run([shell, "-c", script + 'review_delta 1 "$1" "$2" main', "sh", self.reviewed, new],
                                cwd=self.root / folder, text=True, capture_output=True)
        self.assertEqual(result.returncode, int(stale), result.stderr)
        return result.stdout

    def advance(self, file="base"):
        self.git("checkout", "main")
        self.commit("upstream", file)
        self.git("checkout", "topic")

    def test_fix_and_drift(self):
        self.commit("fix")
        self.advance()
        out = self.delta()
        self.assertIn("+fix", out)
        self.assertNotIn("Resolution", out)
        self.assertIn("Behind base: 1 commits", out)
        self.assertIn("Head moved", self.delta(stale=True))

    def test_clean_and_edited(self):
        self.advance()
        self.git("merge", "--no-edit", "main")
        out = self.delta()
        self.assertIn("Resolution in", out)
        self.assertNotIn("diff --git", out)
        self.assertNotIn("Conflicts in", out)
        (self.root / "file").write_text("manual\n")
        self.git("commit", "-a", "--amend", "--no-edit")
        self.assertIn("+manual", self.delta())

    def test_base_merges_are_excluded(self):
        self.advance()
        self.git("checkout", "-b", "side", "main")
        self.commit("side", "side")
        self.git("checkout", "main")
        self.git("merge", "--no-ff", "--no-edit", "side")
        self.git("checkout", "topic")
        self.git("merge", "--no-edit", "main")
        self.assertEqual(self.delta().count("Resolution in"), 1)

    def test_conflict(self):
        self.advance("file")
        self.git("merge", "main", code=1)
        self.commit("resolved")
        self.assertIn("+resolved", self.delta())

    def binary(self, value):
        (self.root / "logo").write_bytes(b"\0" + value)
        self.git("add", "logo")

    def test_conflict_that_keeps_one_side(self):
        # Git keeps one side of a binary file, or of a file that one side deleted, and leaves no markers.
        self.git("checkout", "main")
        self.binary(b"old")
        self.commit("old", "gone")
        self.git("checkout", "topic")
        self.git("merge", "--no-edit", "main")
        self.binary(b"topic")
        self.reviewed = self.commit("topic", "gone")
        self.git("checkout", "main")
        self.binary(b"main")
        self.git("rm", "gone")
        self.git("commit", "-m", "drop gone")
        self.git("checkout", "topic")
        self.git("merge", "main", code=1)
        self.git("checkout", "--ours", "logo")
        self.git("add", "logo", "gone")
        self.git("commit", "--no-edit")
        out = self.delta()
        self.assertNotIn("diff --git", out)
        self.assertIn("Conflicts in this merge:\ngone\nlogo\n", out)

    def test_conflict_without_a_file(self):
        self.git("checkout", "main")
        for name in "abcd":
            (self.root / "dir").mkdir(exist_ok=True)
            self.commit("\n".join(name + str(n) for n in range(30)), f"dir/{name}")
        self.git("checkout", "topic")
        self.git("merge", "--no-edit", "main")
        self.reviewed = self.commit("new", "dir/new")
        self.git("checkout", "main")
        for name, target in zip("abcd", "xxyy"):
            (self.root / target).mkdir(exist_ok=True)
            self.git("mv", f"dir/{name}", target)
        self.git("commit", "-m", "split")
        self.git("checkout", "topic")
        self.git("merge", "main", code=1)
        self.git("commit", "--no-edit")
        out = self.delta()
        self.assertNotIn("diff --git", out)
        self.assertRegex(out, r"Conflicts in this merge:\n\nCONFLICT \(directory rename split\)")

    def test_rewrite_lists_changed_binary_files(self):
        self.binary(b"one")
        self.git("commit", "-m", "logo")
        self.reviewed = self.git("rev-parse", "HEAD")
        self.binary(b"two")
        self.git("commit", "--amend", "--no-edit")
        self.assertRegex(self.delta(), r"Binary files that differ .*\n-\t-\tlogo\n")

    def test_relative_diff_in_a_subdirectory(self):
        (self.root / "sub").mkdir()
        self.git("config", "diff.relative", "true")
        self.binary(b"one")
        self.git("commit", "-m", "logo")
        self.reviewed = self.git("rev-parse", "HEAD")
        self.advance()
        self.git("merge", "--no-edit", "main")
        (self.root / "file").write_text("manual\n")
        self.git("commit", "-a", "--amend", "--no-edit")
        self.assertIn("+manual", self.delta(folder="sub"))
        self.git("reset", "--hard", self.reviewed)
        self.binary(b"two")
        self.git("commit", "--amend", "--no-edit")
        self.assertIn("-\t-\tlogo", self.delta(folder="sub"))

    @unittest.skipUnless(shutil.which("zsh"), "zsh is not installed")
    def test_zsh(self):
        for name in ("base", "next"):
            self.advance(name)
            self.git("merge", "--no-edit", "main")
        self.assertEqual(self.delta(shell="zsh"), self.delta())
        self.assertEqual(self.delta().count("Resolution in"), 2)

    def test_rewrite(self):
        self.advance()
        self.git("rebase", "main")
        out = self.delta()
        self.assertIn("History rewritten", out)
        self.assertIn("= 1:", out)
