"""Real Git common directories and disposable repository packages."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import click

from aos.core.extensions import activate, check, load

COMMAND = '''
from aos.sdk import command, option
from ..lib import label

@command(write=False)
@option("--word", default="read")
def command(ctx, word):
    """A local command."""
    return label.value + word
'''

HOOK = """
from aos.sdk import before_hook, after_hook

@before_hook(write=False)
def before(ctx):
    return "before"

@after_hook(write=True, dry_run=True)
def after(ctx, result):
    return result
"""


class Extensions(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.git("init", "-q")
        self.base = self.home / ".aos-pr-skills"
        self.config = self.base / "config/pr-skills.json"
        self.config.parent.mkdir(parents=True)
        self.local = self.plugin("example/tools")
        self.select("example/tools")
        self.bundled = {"pr.status": click.Command("status")}
        self.cache = self.home / ".git/aos-extensions"
        env = patch.dict(os.environ, AOS_SEAT="", AOS_EXECUTION="")
        env.start()
        self.addCleanup(env.stop)

    def git(self, *args):
        subprocess.run(
            ["git", *args],
            cwd=self.home,
            check=True,
            env={**os.environ, "GIT_CONFIG_GLOBAL": os.devnull},
        )

    def select(self, *names, **fields):
        config = {
            "schema": 1,
            "aos": {"path": "runtime"},
            "plugins": [f"plugins/{name}" for name in names],
        }
        self.config.write_text(json.dumps(config | fields))

    def plugin(self, name, **fields):
        package = self.base / "plugins" / name
        manifest = {
            "name": name,
            "api": 1,
            "version": "0.1.0",
            "commands": {"demo": "commands/"},
        }
        for dest, text in {
            "plugin.json": json.dumps(manifest | fields),
            "commands/list_items.py": COMMAND,
            "hooks/task.py": HOOK,
            "lib/label.py": f"value={name!r}",
        }.items():
            path = package / dest
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return package

    def approve(self):
        digest = check(self.home, self.bundled)["digest"]
        activate(self.home, self.bundled, digest, operator=True)
        return load(self.home, self.bundled)

    def test_scoped_hooks_need_only_their_approved_contracts(self):
        self.plugin(
            "example/tools",
            commands={},
            hooks=[{"command": "pr.status", "before": "hooks/task.py"}],
        )
        expected = self.approve()
        from aos.plugins.scoped.runtime import _installed_selection

        with patch("aos.cli.InstalledRoutes", side_effect=AssertionError):
            actual = _installed_selection(self.home, self.bundled)
        self.assertEqual(actual.digest, expected.digest)
        self.assertEqual(actual.hooks["pr.status"][0].load()(None), "before")

    def test_extension_cannot_capture_global_flags(self):
        (self.local / "commands/list_items.py").write_text(
            COMMAND.replace('"--word"', '"--dry-run", "word"')
        )
        with self.assertRaisesRegex(ValueError, "shadows global option --dry-run"):
            self.approve()

    def test_generation_is_shared_by_worktrees_and_survives_changed_sources(self):
        self.plugin("undeclared", api=12)
        self.git("add", ".")
        self.git(
            "-c",
            "user.name=test",
            "-c",
            "user.email=a@example.org",
            "commit",
            "--no-gpg-sign",
            "-qm",
            "fixture",
        )
        other = self.home / "other"
        self.git("worktree", "add", "-q", "--detach", str(other))
        old = self.approve()
        (self.local / "lib/label.py").write_text('value="new"')
        self.assertNotEqual(old.digest, check(self.home, self.bundled)["digest"])
        new = self.approve()
        self.assertEqual(load(other, self.bundled).digest, new.digest)
        self.assertFalse((self.cache.parent / "aos").exists())
        with self.assertRaisesRegex(ValueError, "primary checkout"):
            activate(other, self.bundled, old.digest, operator=True)
        for index, prefix in [(old, "example/tools"), (new, "new")]:
            entry = index.commands["demo.list-items"]
            self.assertFalse(entry.write)
            self.assertEqual(entry.help, "A local command.")
            self.assertEqual(entry.fields, ("word",))
            self.assertIn("aos demo list-items", entry.formatted_help)
            self.assertIn("--word", entry.formatted_help)
            self.assertEqual(
                entry.load().callback.__wrapped__(None, " ok"), prefix + " ok"
            )
        self.select()
        self.assertEqual(self.approve().commands, {})

    def test_hook_order_multiple_mounts_and_lazy_import(self):
        hooks = [
            {
                "command": "pr.status",
                "before": "hooks/task.py",
                "after": "hooks/task.py",
            }
        ]
        self.plugin(
            "example/tools",
            commands={"multi": "commands/", "pr.demo": "commands/list_items.py"},
            hooks=hooks,
        )
        self.plugin("second", commands={}, hooks=hooks, env=["TEST_BROKER_HOST"])
        self.select("second", "example/tools")
        index = self.approve()
        self.assertEqual(set(index.commands), {"multi.list-items", "pr.demo"})
        items = index.hooks["pr.status"]
        self.assertEqual(
            [(i.provider, i.phase) for i in items],
            [
                ("second", "before"),
                ("second", "after"),
                ("example/tools", "before"),
                ("example/tools", "after"),
            ],
        )
        self.assertEqual(items[0].env, ("TEST_BROKER_HOST",))
        self.assertEqual(items[0].load()(None), "before")
        self.assertTrue(items[1].write and items[1].dry_run)

    def test_check_is_static_and_failed_activation_preserves_old_copy(self):
        old = self.approve()
        bad = self.local / "commands/list_items.py"
        bad.write_text("raise RuntimeError('should not import')")
        digest = check(self.home, self.bundled)["digest"]
        with self.assertRaisesRegex(ValueError, "cannot load"):
            activate(self.home, self.bundled, digest, operator=True)
        bad.write_text(COMMAND)
        with self.assertRaisesRegex(ValueError, "stale"):
            activate(self.home, self.bundled, digest, operator=True)
        with self.assertRaisesRegex(ValueError, "operator"):
            activate(self.home, self.bundled, old.digest, operator=False)
        with (
            patch.object(Path, "replace", side_effect=OSError("interrupted")),
            self.assertRaises(OSError),
        ):
            self.approve()
        self.assertEqual(load(self.home, self.bundled).digest, old.digest)

    def test_compatible_collision_review_and_precedence(self):
        other = self.plugin("other")
        self.select("other", "example/tools")
        with self.assertRaisesRegex(ValueError, "collision"):
            check(self.home, self.bundled)
        self.select(
            "other",
            "example/tools",
            replace={"demo.list-items": ["other", "example/tools"]},
        )
        index = self.approve()
        self.assertEqual(index.commands["demo.list-items"].provider, "other")
        (other / "commands/list_items.py").write_text(
            COMMAND.replace("write=False", "write=True")
        )
        with self.assertRaisesRegex(ValueError, "incompatible"):
            self.approve()
        self.select(
            "example/tools",
            "other",
            replace={"demo.list-items": ["other", "example/tools"]},
        )
        with self.assertRaisesRegex(ValueError, "collision"):
            check(self.home, self.bundled)

    def test_invalid_candidates_never_install(self):
        for values in [
            {"api": 2},
            {"commands": {"setup.x": "commands/"}},
            {"commands": {"pr": "commands/list_items.py"}},
            {"commands": {"pr.status": "commands/list_items.py"}},
            {"commands": {"demo": "../commands/"}},
            {"hooks": [{"command": "pr.missing", "after": "hooks/task.py"}]},
            {"env": ["GITHUB_TOKEN"]},
            {"extra": "bad"},
        ]:
            with self.subTest(values), self.assertRaises(ValueError):
                self.plugin("example/tools", **values)
                check(self.home, self.bundled)
        self.plugin("example/tools")
        self.select("example/tools", "example/tools")
        with self.assertRaisesRegex(ValueError, "duplicate"):
            check(self.home, self.bundled)
        self.select("example/tools")
        extra = self.local / "commands/list-items.py"
        extra.write_text(COMMAND)
        with self.assertRaisesRegex(ValueError, "duplicate"):
            check(self.home, self.bundled)
        extra.unlink()
        extra.symlink_to(self.config)
        with self.assertRaises(ValueError):
            check(self.home, self.bundled)
        extra.unlink()
        extra.write_text("import requests")
        with self.assertRaisesRegex(ValueError, "aos.sdk"):
            check(self.home, self.bundled)
        self.assertFalse(self.cache.exists())

    def test_damaged_copy_never_falls_back_to_checkout(self):
        entry = self.approve().commands["demo.list-items"]
        (entry.root / "lib/label.py").chmod(0o600)
        (entry.root / "lib/label.py").write_text("value='tampered'")
        with self.assertRaisesRegex(ValueError, "changed|damaged"):
            load(self.home, self.bundled)

    def test_only_approved_script_bytes_are_executable(self):
        path = self.local / "task.sh"
        path.write_text("#!/bin/sh\nexit 0\n")
        old = check(self.home, self.bundled)
        path.chmod(0o700)
        index = self.approve()
        self.assertNotEqual(old["digest"], index.digest)
        entry = index.commands["demo.list-items"]
        self.assertEqual(entry.script("task.sh").read_text(), path.read_text())
        for name in ["../task.sh", "/bin/sh", "plugin.json"]:
            with self.assertRaises(ValueError):
                entry.script(name)

    def test_approval_requires_callable_contract_and_aliases_stay_reserved(self):
        self.bundled["pr.status"].aos_source = "project.show"
        self.plugin("example/tools", commands={"project": "commands/"})
        with self.assertRaisesRegex(ValueError, "reserved alias"):
            self.approve()
        self.plugin(
            "example/tools", hooks=[{"command": "pr.status", "after": "hooks/task.py"}]
        )
        (self.local / "hooks/task.py").write_text("def after(ctx): pass")
        with self.assertRaisesRegex(ValueError, "signature"):
            self.approve()

    def test_damaged_index_is_detected_and_operator_can_recover(self):
        self.approve()
        pointer = self.cache / "active"
        pointer.chmod(0o600)
        for bad in ("{}", ""):
            pointer.write_text(bad)
            with self.assertRaisesRegex(ValueError, "damaged extension index"):
                load(self.home, self.bundled)
        self.assertEqual(check(self.home, self.bundled)["active"], "damaged")
        self.assertTrue(self.approve().commands)

    def test_replaceable_bundled_leaf_preserves_contract(self):
        original = click.Command(
            "status", params=[click.Option(["--word"], default="read")]
        )
        original.aos_write = False
        original.aos_replaceable = True
        original.aos_provider = "aos/project"
        self.bundled["pr.status"] = original
        self.plugin("example/tools", commands={"pr.status": "commands/list_items.py"})
        self.select(
            "example/tools", replace={"pr.status": ["example/tools", "aos/project"]}
        )
        self.assertEqual(self.approve().commands["pr.status"].provider, "example/tools")
        original.aos_authority = "operator"
        with self.assertRaisesRegex(ValueError, "incompatible"):
            self.approve()
        with self.assertRaisesRegex(ValueError, "approved extension copy changed"):
            load(self.home, self.bundled)

    def test_read_only_handlers_cannot_acquire_writes_from_hooks(self):
        self.plugin(
            "example/tools",
            hooks=[{"command": "demo.list-items", "after": "hooks/task.py"}],
        )
        with self.assertRaisesRegex(ValueError, "write hook on read-only"):
            self.approve()
