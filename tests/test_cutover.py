"""Run the 0.8 upgrade guide's own commands on a real v0.8.5 file set, then both rollbacks."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "migrations/v0.10.0/README.md"
NOTES = ROOT / ".github/scripts/release-notes.sh"
OLD = "v0.8.5"


def block(section, start):
    """One shell block of the guide, by its section and first words."""
    text = GUIDE.read_text().split(f"\n## {section}")[1].split("\n## ")[0]
    for _, body in re.findall(r"^( *)```sh\n(.*?)^\1```", text, re.S | re.M):
        body = textwrap.dedent(body)
        if body.startswith(start):
            return body
    raise AssertionError(f"No block {start!r} in {section}")


class Cutover(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = self.base / "home"
        self.home.mkdir(mode=0o700)
        keep = {k: v for k, v in os.environ.items() if not k.startswith(("AOS_", "GIT_", "T3", "CLAUDE", "CODEX"))}
        self.env = keep | dict(HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1", AOS_PYTHON=sys.executable,
                               AIRSTACK_AOS_HOME=str(self.home / "aos"))
        self.backup = self.base / "backup"
        self.backup.mkdir(mode=0o700)
        self.repo = self.base / "consumer"
        for key, value in (("user.name", "Fixture"), ("user.email", "fixture@example.invalid")):
            subprocess.run(["git", "config", "--global", key, value], env=self.env, check=True)

    def git(self, *args, cwd=None):
        return subprocess.run(["git", *args], cwd=cwd or self.repo, env=self.env, check=True,
                              capture_output=True, text=True).stdout

    def sh(self, script, code=0):
        prelude = f"""python={sys.executable}
cutover() {{ "$python" -B {ROOT}/migrations/v0.10.0/cutover.py "$@"; }}
backup={self.backup}
"""
        run = subprocess.run(["sh", "-ec", prelude + script], cwd=self.repo, env=self.env,
                             capture_output=True, text=True)
        self.assertEqual(run.returncode, code, run.stdout + run.stderr)
        return run.stdout + run.stderr

    def old(self, state=".aos-pr-skills/state"):
        """The v0.8.5 skills with their lock, one skill of the consumer and a started fleet."""
        self.git("init", "-q", self.repo, cwd=self.base)
        skills = self.repo / ".agents/skills"
        skills.mkdir(parents=True)
        try:
            data = subprocess.run(["git", "archive", OLD, "skills"], cwd=ROOT, check=True, capture_output=True).stdout
        except subprocess.CalledProcessError:
            self.skipTest(f"Needs the {OLD} tag")
        subprocess.run(["tar", "-x", "--strip-components=1", "-C", skills], input=data, check=True)
        lines = ["upstream x", f"tag {OLD}", "commit x"]
        for path in sorted(p for p in skills.rglob("*") if p.is_file()):
            data = path.read_bytes()
            blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
            lines.append(f"file {blob} {path.relative_to(self.repo)}")
        settings = self.repo / ".aos-pr-skills/config"
        settings.mkdir(parents=True)
        (settings / "pr-skills.lock").write_text("\n".join(lines) + "\n")
        (settings / "pr-skills.env").write_text(f'AOS_DIR="{state}"\n')
        (settings / "config.local.json").write_text('{"private": 1}')
        (skills / "pr-mine").mkdir()
        (skills / "pr-mine/SKILL.md").write_text("mine")
        (self.repo / ".gitignore").write_text(".aos/\n.aos-pr-skills/state/\n*.local.*\n__pycache__/\n")
        self.git("add", "-A")
        self.git("commit", "-qm", "0.8")
        self.fleet = Path(os.path.expanduser(state.replace("~", str(self.home))))
        self.fleet = self.fleet if self.fleet.is_absolute() else self.repo / self.fleet
        self.fleet.mkdir(parents=True)
        (self.fleet / "fleet.json").write_text('{"repository": "example/app"}')
        self.hook = self.home / ".codex/hooks.json"
        self.hook.parent.mkdir()
        self.hook.write_text('{"old": "aos-seat-hook.py"}')

    def files(self):
        return {str(p.relative_to(self.repo)): p.read_bytes() for p in self.repo.rglob("*")
                if p.is_file() and not {".git", "__pycache__"} & set(p.parts)}

    def upgrade(self):
        self.sh(block("2.", "cutover backup"))
        self.sh(block("3.", "cutover check"))
        self.sh(block("3.", "test -s"))
        self.sh(block("3.", "test ! -e .aos-pr-skills"))
        (self.repo / ".gitignore").write_text("/.aos/*\n!/.aos/config/\n/.aos/config/runtime.local.jsonc\n")
        self.sh(block("5.", "cutover new-id"))
        release = self.base / "release"
        self.git("clone", "-q", "--no-local", ROOT, release)
        self.git("tag", "-f", "v0.10.0", cwd=release)
        subprocess.run([release / "scripts/install.sh", self.repo, "v0.10.0", "--exact"], env=self.env, check=True,
                       capture_output=True)
        self.sh(".aos/aos project init --id acme --name Acme --alias studio")
        self.hook.write_text("{}")

    def rollback(self, before):
        output = self.sh(block("Rollback", 'cutover restore "$backup"'))
        self.assertEqual(self.files(), before)
        self.assertFalse(self.git("status", "--porcelain"))
        self.assertIn(f"Differs: diff {self.backup}/files/", output)
        self.assertIn("Project acme is still in", output)
        home = self.home / "aos"
        self.assertEqual(json.loads((home / "projects.json").read_text()), {"acme": "Acme"})
        self.assertTrue((home / "projects/acme/state/state.sqlite").exists())

    def test_uncommitted_rollback(self):
        self.old()
        before = self.files()
        self.upgrade()
        self.assertTrue((self.repo / ".agents/skills/pr-security-reviewer/SKILL.md").exists())
        self.sh(block("Rollback", "cutover clear"))
        self.rollback(before)
        self.assertFalse((self.repo / ".claude/skills").is_symlink())

    def test_committed_rollback_with_state_in_aos(self):
        self.old(".aos")
        before = self.files()
        self.upgrade()
        self.git("add", "-A")
        self.git("commit", "-qm", "0.10")
        self.assertIn("committed", self.sh('cutover clear "$backup"', 1))
        self.git("revert", "--no-edit", "HEAD")
        self.rollback(before)

    def test_backup_finds_the_real_state(self):
        self.old("~/fleet")
        command = block("2.", "cutover backup")
        other = self.base / "other"
        other.mkdir()
        (other / "fleet.json").write_text('{"repository": "example/other"}')
        self.env["AOS_DIR"] = str(other)
        self.assertIn("belongs to example/other", self.sh(command, 1))
        del self.env["AOS_DIR"]
        settings = self.base / "elsewhere.env"
        settings.write_text(f'AOS_DIR="{self.base / "none"}"\n')
        self.env["AOS_PR_SKILLS_ENV"] = str(settings)
        self.assertIn("No fleet in", self.sh(command, 1))
        self.assertFalse((self.backup / "backup.json").exists())
        settings.write_text('AOS_DIR="~/fleet"\n')
        self.assertIn("Backup complete", self.sh(command))
        self.assertFalse(self.fleet.exists())
        self.assertTrue((self.backup / "aos-state/fleet.json").exists())
        saved = [path for path, _ in json.loads((self.backup / "backup.json").read_text())["files"]]
        self.assertIn(str(settings), saved)
        self.assertIn(str(self.hook), saved)

    def test_state_under_a_linked_parent_is_saved_once(self):
        self.old()
        alias = self.base / "alias"
        alias.symlink_to(self.base, target_is_directory=True)
        self.env["AOS_DIR"] = str(alias / self.fleet.relative_to(self.base))
        before = self.files()
        self.sh(block("2.", "cutover backup"))
        self.assertFalse((self.backup / "aos-pr-skills/state").exists())
        self.sh('cutover restore "$backup"')
        self.assertEqual(self.files(), before)

    def test_failed_backup_keeps_state(self):
        self.old()
        before = self.files()
        (self.repo / ".aos-pr-skills/config/pr-skills.lock").unlink()
        self.sh(block("2.", "cutover backup"), 1)
        before.pop(".aos-pr-skills/config/pr-skills.lock")
        self.assertEqual(self.files(), before)
        self.assertIn("No finished backup", self.sh(block("3.", "cutover check"), 1))

    def test_check_finds_committed_edits(self):
        self.old()
        path = ".agents/skills/pr-owner/SKILL.md"
        (self.repo / path).write_text("custom")
        self.git("commit", "-qam", "Edit a managed file")
        self.sh(block("2.", "cutover backup"))
        output = self.sh(block("3.", "cutover check"), 1)
        self.assertIn(f"edited {path}", output)
        self.assertIn("keep .agents/skills/pr-mine/SKILL.md", output)
        self.assertFalse((self.backup / "installed-files").exists())
        self.sh('cutover check "$backup" --accept-edits')
        listed = (self.backup / "installed-files").read_text().splitlines()
        self.assertIn(path, listed)
        self.assertNotIn(".agents/skills/pr-mine/SKILL.md", listed)

    def test_existing_id_is_refused(self):
        self.old()
        home = self.home / "aos"
        (home / "projects/acme").mkdir(parents=True)
        (home / "projects.json").write_text('{"acme": "Acme"}')
        self.sh(block("2.", "cutover backup"))
        self.assertIn("in use", self.sh(block("5.", "cutover new-id"), 1))

    def refuse(self, command, reason, *also):
        """The command must stop for this reason and change neither checkout, backup nor AOS home."""
        def look():
            roots = (self.repo, self.backup, self.home, *also)
            return {str(p): os.readlink(p) if p.is_symlink() else p.read_bytes() for root in roots
                    for p in root.rglob("*") if ".git" not in p.parts and "__pycache__" not in p.parts
                    and (p.is_symlink() or p.is_file())}

        before = look()
        self.assertIn(reason, self.sh(command, 1))
        self.assertEqual(look(), before)

    def test_restore_leaves_the_project_of_another_checkout(self):
        self.old()
        self.sh(block("2.", "cutover backup"))
        self.sh(block("5.", "cutover new-id"))
        other = self.base / "unrelated"
        self.git("init", "-q", other, cwd=self.base)
        subprocess.run([ROOT / ".aos/aos", "project", "init", "--id", "acme", "--name", "Other", "--alias", "studio"],
                       cwd=other, env=self.env, check=True, capture_output=True)
        home = self.home / "aos"
        (home / "checkout-pins.json").write_text(json.dumps({"roots": [str(other)]}))
        (home / "checkout-pins.json").chmod(0o600)
        store = {p: p.read_bytes() for p in home.rglob("*") if p.is_file()}
        self.assertIn(f"Checkouts that use it: {other}", self.sh('cutover restore "$backup"'))
        self.assertEqual({p: p.read_bytes() for p in home.rglob("*") if p.is_file()}, store)

    def test_linked_skill_is_refused(self):
        self.old()
        skill = self.repo / ".agents/skills/pr-owner"
        outside = self.base / "outside"
        skill.rename(outside)
        (outside / "SKILL.md").write_text("external edit")
        skill.symlink_to("../../../outside")
        self.refuse(block("2.", "cutover backup"), "is a link or passes through one", outside)
        self.assertFalse(any(self.backup.iterdir()))
        skill.unlink()
        outside.rename(skill)
        self.sh(block("2.", "cutover backup"))
        skill.rename(outside)
        skill.symlink_to("../../../outside")
        self.refuse('cutover check "$backup" --accept-edits', "is a link or passes through one", outside)

    def test_other_checkout_is_refused(self):
        self.old()
        self.sh(block("2.", "cutover backup"))
        tree = self.base / "linked"
        self.git("worktree", "add", "-q", tree)
        (tree / ".aos").mkdir()
        (tree / ".aos/keep").write_text("keep")
        for command in ("check", "clear", "restore"):
            self.refuse(f'cd "{tree}"; cutover {command} "$backup"', "belongs to " + str(self.repo), tree)
        self.refuse(f'cd "{tree}"; cutover new-id "$backup" acme', "belongs to", tree)

    def test_second_restore_is_refused(self):
        self.old(".aos")
        self.sh(block("2.", "cutover backup"))
        self.sh('cutover restore "$backup"')
        (self.fleet / "newer").write_text("newer")
        for command in ("restore", "clear"):
            self.refuse(f'cutover {command} "$backup"', "already restored")
        self.assertEqual((self.fleet / "newer").read_text(), "newer")

    def test_restore_checks_before_it_moves(self):
        self.old()
        self.sh(block("2.", "cutover backup"))
        (self.repo / ".aos").mkdir()
        (self.repo / ".aos/aos").write_text("launcher")
        path = self.repo / ".agents/skills/pr-owner/SKILL.md"
        text = path.read_bytes()
        path.write_text("other")
        self.refuse('cutover restore "$backup"', "differ from the backup")
        path.write_bytes(text)
        self.fleet.mkdir()
        self.refuse('cutover restore "$backup"', "exists. Move it aside")

    def test_clear_checks_before_it_moves(self):
        self.old()
        self.sh(block("2.", "cutover backup"))
        (self.repo / ".aos").mkdir()
        (self.repo / ".aos/fleet.json").write_text("{}")
        self.refuse('cutover clear "$backup"', "holds 0.8 state")
        (self.repo / ".aos/fleet.json").unlink()
        manifest = self.repo / ".agents/skills/.aos-skills"
        manifest.write_text('{"files": {"pr-owner/../../../../outside": ""}}')
        (self.base / "outside").write_text("keep")
        self.refuse('cutover clear "$backup"', "is a link or passes through one")

    def test_backup_refuses_doubtful_state(self):
        self.old()
        self.env["AOS_DIR"] = str(self.repo / ".aos-pr-skills")
        (self.repo / ".aos-pr-skills/fleet.json").write_text('{"repository": "example/app"}')
        self.refuse(block("2.", "cutover backup"), "overlaps")
        (self.repo / ".aos-pr-skills/fleet.json").unlink()
        documents = self.base / "documents"
        documents.mkdir()
        (documents / "mine").write_text("mine")
        self.env["AOS_DIR"] = str(documents)
        self.sh('cutover backup "$backup" --no-fleet')
        self.assertEqual((documents / "mine").read_text(), "mine")

    def test_check_finds_changes_after_the_backup(self):
        self.old()
        self.sh(block("2.", "cutover backup"))
        (self.repo / ".agents/skills/pr-owner/SKILL.md").write_text("late edit")
        self.refuse('cutover check "$backup" --accept-edits', "changed after the backup")


class ReleaseNotes(unittest.TestCase):
    def test_stable_release_skips_candidates(self):
        with tempfile.TemporaryDirectory() as folder:
            env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")

            def git(*args):
                subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
                               cwd=folder, env=env, check=True, capture_output=True)

            git("init", "-q")
            for tag in ("v0.8.5", "v0.9.0-rc.1", "v0.10.0-rc.1", "v0.10.0", "v0.10.1"):
                Path(folder, "CHANGELOG.md").write_text(f"# Changelog\n\n## {tag} — 2026-01-01\n\nNotes for {tag}\n")
                git("add", "-A")
                git("commit", "-qm", "work before " + tag)
                git("tag", "-a", tag, "-m", tag)
            for tag, previous in (("v0.10.0", "v0.8.5"), ("v0.10.1", "v0.10.0"), ("v0.10.0-rc.1", "v0.9.0-rc.1")):
                notes = subprocess.run([NOTES, tag, "example/app"], cwd=folder, env=env, check=True,
                                       capture_output=True, text=True).stdout
                self.assertEqual(notes, f"Notes for {tag}\n\n**Full diff:** "
                                        f"https://github.com/example/app/compare/{previous}...{tag}\n")


if __name__ == "__main__":
    unittest.main()
