"""The installer runs against local packages and never creates or opens a fleet."""

import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from click.testing import CliRunner

from aos.cli import cli
from aos.distribution import publication
from aos.distribution.packaging import HOME, manifest, sha
from aos.distribution.release import LOCK, PIN, release
from scripts import package


class Setup(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.repo = base / "consumer"
        self.cache = base / "cache"
        self.candidate = base / "candidate"
        self.enterContext(
            patch.dict(
                os.environ,
                AOS_RUNTIME_CACHE=str(self.cache),
                AOS_SEAT="",
                AOS_EXECUTION="",
            )
        )
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        self.pin = package.build(self.candidate)
        self.config = self.repo / HOME / "config/config.jsonc"
        self.launcher = self.repo / HOME / "aos"
        self.skill = ".agents/skills/pr-merger/SKILL.md"

    def invoke(self, *args):
        result = CliRunner(env={"AOS_RAW_JSON": "1"}).invoke(
            cli,
            ["--repo-root", str(self.repo), "--operator", *map(str, args)],
            catch_exceptions=False,
        )
        self.assertEqual(result.exit_code, 0, result.output)
        return json.loads(result.stdout)

    def installed(self, *args):
        return json.loads(
            subprocess.check_output(
                [self.launcher, "--raw-json", "--operator", "setup", *args],
                cwd=self.repo,
                text=True,
            )
        )

    def pair(self, tag):
        page = self.candidate / self.skill
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text(f"role for {tag}\n")
        blob = subprocess.check_output(["git", "hash-object", page], text=True).strip()
        lock = self.candidate / LOCK
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(f"tag {tag}\nfile {blob} {self.skill}\n")

    def change_build(self):
        root = self.candidate / HOME
        script = root / "runtime/aos/__init__.py"
        script.write_text(script.read_text() + "\n# changed build\n")
        lock = root / "runtime.lock"
        files = json.loads(lock.read_bytes())["files"]
        lock.write_bytes(manifest({k: (root / k).read_bytes() for k in files}))
        (self.candidate / PIN).write_text(sha(lock.read_bytes()) + "\n")

    def test_installed_update_rollback_and_cache_reuse(self):
        self.pair("v0.9.0")
        paired = self.candidate.parent / "paired"
        package.build(paired, self.candidate)
        self.assertEqual(release(self.candidate).summary, release(paired).summary)
        args = ("setup", "init", "--from", paired)
        plan = self.invoke(*args)
        self.assertEqual(
            self.invoke("--dry-run", *args, "--apply", plan["digest"])["data"], plan
        )
        self.assertFalse(self.cache.exists())
        self.assertFalse((self.repo / ".git/aos-install").exists())
        self.invoke(*args, "--apply", plan["digest"])
        doctor = self.installed("doctor")
        self.assertTrue(doctor["ready"])
        self.assertIn("git remote set-head origin --auto", doctor["policy_warning"])
        self.config.write_text('{"schema":1} // local\n')
        self.assertEqual(self.installed("version")["installed"]["runtime"], self.pin)
        self.assertFalse((self.repo / ".git/aos").exists())
        override = self.repo / ".aos" / "templates/board/decision.md"
        override.parent.mkdir(parents=True)
        override.write_text("{{aos.decision.action}}")
        broken = self.repo / ".git/aos/state.sqlite"
        broken.parent.mkdir()
        broken.write_bytes(b"unavailable")
        self.pair("v0.9.1")
        self.change_build()
        args = ("update", "--from", self.candidate)
        approval = self.installed(*args)["digest"]
        self.installed(*args, "--apply", approval)
        self.assertEqual((self.repo / self.skill).read_text(), "role for v0.9.1\n")
        self.assertNotEqual(self.installed("version")["installed"]["runtime"], self.pin)
        self.assertEqual(override.read_text(), "{{aos.decision.action}}")
        rollback = self.installed("update", "--rollback")
        self.installed("update", "--rollback", "--apply", rollback["digest"])
        self.assertEqual(release(self.repo).runtime, self.pin)
        self.assertEqual((self.repo / self.skill).read_text(), "role for v0.9.0\n")
        self.assertEqual(self.config.read_text(), '{"schema":1} // local\n')
        self.assertEqual(override.read_text(), "{{aos.decision.action}}")
        self.assertEqual(broken.read_bytes(), b"unavailable")
        self.assertEqual(len(list(self.cache.iterdir())), 2)

    def test_interrupted_rollback_resumes_in_the_same_direction(self):
        self.interrupt(rollback=True)

    def test_interrupted_switch_can_recover_without_candidate(self):
        self.interrupt(rollback=False)

    def interrupt(self, rollback):
        # The test above exercises real preparation. Here inject a power loss
        # after some tracked files changed but before publishing the selector.
        self.pair("v0.9.0")

        def apply(*args):
            digest = self.invoke("setup", *args)["digest"]
            self.invoke("setup", *args, "--apply", digest)

        self.enterContext(patch.object(publication, "check_routes"))
        self.enterContext(
            patch.object(
                publication,
                "prepare",
                side_effect=lambda path, **kwargs: (path / PIN).read_text().strip(),
            )
        )
        apply("init", "--from", self.candidate)
        self.pair("v0.9.1")
        self.change_build()
        if rollback:
            apply("update", "--from", self.candidate)
        save = publication._write

        def fail(temp, target, file):
            if target == self.repo / PIN:
                raise OSError("interrupted")
            save(temp, target, file)

        with (
            patch.object(publication, "_write", side_effect=fail),
            self.assertRaisesRegex(OSError, "interrupted"),
        ):
            if rollback:
                apply("update", "--rollback")
            else:
                apply("update", "--from", self.candidate)
        if not rollback:
            self.assertEqual((self.repo / PIN).read_text().strip(), self.pin)
        shutil.rmtree(self.candidate)
        apply("update", "--rollback")
        self.assertEqual(release(self.repo).tag, "v0.9.0")
        self.assertFalse((self.repo / ".git/aos-install/pending").exists())

    def test_reject_changed_approval_and_unowned_files(self):
        args = ("setup", "init", "--from", self.candidate)
        approval = self.invoke(*args)["digest"]
        self.pair("v0.9.1")
        with self.assertRaisesRegex(ValueError, "stale"):
            self.invoke(*args, "--apply", approval)
        page = self.repo / self.skill
        page.parent.mkdir(parents=True)
        page.write_text("not managed\n")
        with self.assertRaisesRegex(ValueError, "unmanaged"):
            self.invoke(*args)
        self.assertFalse(self.launcher.exists())
        self.assertEqual(page.read_text(), "not managed\n")
        (self.candidate / self.skill).write_text("tampered")
        with self.assertRaisesRegex(ValueError, "skill file mismatch"):
            self.invoke(*args)

    def test_new_policy_omits_managed_review_restriction(self):
        self.pair("v0.9.0")
        args = ("setup", "init", "--from", self.candidate)
        plan = self.invoke(*args)
        self.invoke(*args, "--apply", plan["digest"])
        self.assertNotIn("AOS_REVIEW_FINDINGS_ONLY", self.config.read_text())

    def test_claude_discovery_and_repair(self):
        self.enterContext(
            patch.dict(
                os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1"
            )
        )
        self.pair("v0.9.0")
        link = self.repo / ".claude/skills"
        args = ("setup", "init", "--from", self.candidate)
        plan = self.invoke(*args)
        self.assertEqual(plan["claude_skills"]["state"], "missing")
        self.assertFalse(link.parent.exists())
        self.invoke(*args, "--apply", plan["digest"])
        self.assertEqual(os.readlink(link), "../.agents/skills")
        inode = link.lstat().st_ino
        self.assertEqual(self.installed("repair-skills", "--apply")["state"], "ok")
        self.assertEqual(inode, link.lstat().st_ino)
        link.unlink()
        check = subprocess.run(
            [self.launcher, "--operator", "setup", "check"],
            check=False,
            cwd=self.repo,
            capture_output=True,
            text=True,
        )
        self.assertIn("aos --operator setup repair-skills", check.stdout)
        self.assertEqual(self.installed("repair-skills")["state"], "missing")
        self.invoke("--dry-run", "setup", "repair-skills", "--apply")
        self.assertFalse(link.is_symlink())
        self.installed("repair-skills", "--apply")

        def git(*args):
            subprocess.run(["git", "-C", self.repo, *args], check=True)

        git("add", ".agents/skills", ".claude/skills")
        git(
            "-c",
            "user.name=fixture",
            "-c",
            "user.email=test@example.org",
            "commit",
            "-qm",
            "skills",
        )
        other = self.repo.parent / "other"
        git("worktree", "add", "--detach", "-q", other)
        self.assertTrue((other / ".claude/skills").samefile(other / ".agents/skills"))
        self.assertFalse((other / ".claude/skills").samefile(link))

    def test_claude_discovery_preserves_conflicts(self):
        from aos.distribution.discovery import create

        (self.repo / ".agents/skills").mkdir(parents=True)
        link = self.repo / ".claude/skills"
        outside = self.repo.parent / "outside"
        outside.mkdir()
        link.parent.symlink_to(outside)
        self.assertEqual(create(self.repo)["state"], "conflict")
        self.assertEqual(list(outside.iterdir()), [])
        link.parent.unlink()
        link.parent.mkdir()
        for target, state in ((outside, "conflict"), ("missing", "broken")):
            link.symlink_to(target)
            self.assertEqual(create(self.repo)["state"], state)
            self.assertEqual(os.readlink(link), str(target))
            link.unlink()
        link.write_text("keep")
        self.assertEqual(create(self.repo)["state"], "conflict")
        self.assertEqual(link.read_text(), "keep")
        link.unlink()
        link.mkdir()
        self.assertEqual(create(self.repo)["state"], "conflict")
        self.assertFalse(link.is_symlink())

    def test_refuse_unowned_directory(self):
        self.config.parent.mkdir(parents=True)
        self.config.write_text("unrelated")
        with self.assertRaisesRegex(ValueError, "AOS_DIR"):
            publication.install(self.repo, self.repo / ".git", self.candidate, "init")
        self.assertEqual(self.config.read_text(), "unrelated")

    def test_custom_directory_and_nested_launcher(self):
        from scripts.candidate import candidate

        source = self.repo.parent / "paired"
        candidate(source)
        original = release(source)
        for kind in ("file", "environment"):
            with self.subTest(kind=kind), patch.dict(os.environ):
                repo = self.repo.parent / kind
                subprocess.run(["git", "init", "-q", repo], check=True)
                custom = "tools/aos"
                (repo / ".env").mkdir()
                if kind == "file":
                    (repo / ".aos.env").write_text(f"AOS_DIR={custom}\n")
                else:
                    os.environ["AOS_DIR"] = custom
                args = (repo, repo / ".git", source, "init")
                preview = publication.install(*args)
                publication.install(*args, apply=preview["digest"])
                self.assertFalse((repo / ".aos").exists())
                self.assertEqual(release(repo).runtime, original.runtime)
                self.assertNotEqual(release(repo).skills, original.skills)
                self.assertIn("`tools/aos/aos`", (repo / self.skill).read_text())
                self.assertTrue((repo / custom / "config/config.jsonc").is_file())
                launcher = repo / custom / "aos"
                doctor = subprocess.check_output(
                    [launcher, "--operator", "--raw-json", "setup", "doctor"], cwd=repo
                )
                self.assertTrue(json.loads(doctor)["ready"])
                check = publication.install(repo, repo / ".git", source, "update")
                self.assertEqual(check["changed"], 0)
                nested = repo / "other"
                nested.mkdir()
                self.assertIn(
                    b"Commands",
                    subprocess.check_output([launcher, "--help"], cwd=nested),
                )
                self.assertEqual(
                    subprocess.check_output(
                        [launcher, "git", "rev-parse", "--show-toplevel"],
                        cwd=nested,
                        text=True,
                    ).strip(),
                    str(repo),
                )
                os.environ["AOS_DIR"] = "elsewhere"
                result = subprocess.run(
                    [launcher, "--help"], check=False, cwd=repo, capture_output=True
                )
                self.assertEqual(result.returncode, 2)
                self.assertIn(b"disagrees", result.stderr)
        self.assertEqual(release(source).id, original.id)
