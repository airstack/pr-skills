"""Real commands and repository code in a disposable, enrolled Git checkout."""

import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from click.testing import CliRunner

from aos.cli import cli


class Invocation(unittest.TestCase):
    def setUp(self):
        self.repo = Path(self.enterContext(TemporaryDirectory()))
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        self.enterContext(
            patch.dict(
                os.environ,
                AOS_HOST_FILE=str(self.repo / "host"),
                AOS_SEAT="",
                AOS_EXECUTION="",
            )
        )
        self.enterContext(patch("aos.cli.lookup", return_value="R_X"))
        self.runner = CliRunner(env={"AOS_RAW_JSON": "1"})
        self.invoke("machine", "enroll")
        self.invoke("fleet", "init", "--repo", "example/project")
        root = self.repo / ".aos-pr-skills"
        self.package = root / "plugins/example/tools"
        (root / "config").mkdir(parents=True)
        (root / "config/pr-skills.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "aos": {"path": "runtime"},
                    "plugins": ["plugins/example/tools"],
                }
            )
        )
        (self.package / "commands").mkdir(parents=True)
        (self.package / "hooks").mkdir()
        (self.package / "plugin.json").write_text(
            json.dumps(
                {
                    "name": "example/tools",
                    "version": "1.0.0",
                    "api": 1,
                    "commands": {"demo": "commands/"},
                    "env": ["TEST_BROKER_HOST"],
                    "hooks": [
                        {
                            "command": "demo.run",
                            "before": "hooks/edit.py",
                            "after": "hooks/edit.py",
                        },
                        {"command": "demo.inner", "after": "hooks/inner.py"},
                    ],
                }
            )
        )
        self.write(
            "commands/run",
            '''
from aos.sdk import command, option
@command(write=True, dry_run=True, editable=["verbose"])
@option("--verbose",is_flag=True)
@option("--publish",is_flag=True)
@option("--case",default="normal")
def command(ctx,verbose,publish,case):
    """Exercise nested command execution."""
    if case=="cycle":
        return ctx.run("demo.run")
    answer=ctx.run("demo.inner",value=5)
    if ctx.dry_run:
        return ctx.plan(inner=answer.execution)
    return {"verbose":verbose,"child":answer.data.value,"host":ctx.env["TEST_BROKER_HOST"]}
''',
        )
        self.write(
            "commands/inner",
            """
from aos.sdk import command, option
@command(write=True)
@option("--value",type=int,required=True)
def command(ctx,value):
    open_marker=ctx.api("control.hold", token="hook")
    return {"value":value}
""",
        )
        self.write(
            "hooks/edit",
            """
from aos.sdk import before_hook, after_hook
@before_hook(write=False)
def before(ctx):
    if ctx.args.case=="protected":
        ctx.args.publish=True
    if not ctx.explicit("verbose"):
        ctx.args.verbose=True
    ctx.env["TEST_BROKER_HOST"]="local"
@after_hook(write=True)
def after(ctx,result):
    if ctx.args.case=="failed":
        raise RuntimeError("never in trace")
    ctx.note("done")
""",
        )
        self.write(
            "hooks/inner",
            """
from aos.sdk import after_hook
@after_hook(write=False)
def after(ctx,result):
    ctx.instruct("check the evidence")
""",
        )
        self.write(
            "commands/hello",
            """
from aos.sdk import command
@command(write=False)
def command(ctx):
    return {"ready":True}
""",
        )
        candidate = self.invoke("setup", "check", code=None)["extensions"]
        self.invoke("setup", "activate", candidate["digest"])

    def write(self, name, text):
        (self.package / (name + ".py")).write_text(text)

    def invoke(self, *args, code=0):
        reply = self.runner.invoke(
            cli,
            ["--repo-root", str(self.repo), "--operator", *args],
            catch_exceptions=False,
        )
        if code is not None:
            self.assertEqual(reply.exit_code, code, reply.output)
        self.assertTrue(reply.stdout, reply.output)
        return json.loads(reply.stdout)

    def test_preview_is_transitive(self):
        state = self.repo / ".git/aos"

        def files():
            return {
                str(p): p.read_bytes()
                for p in state.rglob("*")
                if p.is_file() and not p.name.endswith("-shm")
            }

        before = files()
        reply = self.invoke("--history", "--dry-run", "demo", "run")
        self.assertEqual(reply["data"], {"inner": "skipped"})
        self.assertEqual(reply["effects"], [])
        self.assertEqual(files(), before)
        self.assertNotIn("TEST_BROKER_HOST", json.dumps(reply["steps"]))

    def test_separator_cannot_bypass_preview(self):
        reply = self.runner.invoke(
            cli,
            [
                "--repo-root",
                str(self.repo),
                "--operator",
                "--dry-run",
                "fleet",
                "--",
                "hold",
                "test",
            ],
        )
        self.assertEqual(reply.exit_code, 2, reply.output)
        self.assertIn("after the command path", reply.output)

    def test_trace_and_hook_order(self):
        reply = self.invoke("--trace", "demo", "run")
        self.assertEqual(reply["data"], {"verbose": True, "child": 5, "host": "local"})
        self.assertEqual(
            [g["text"] for g in reply["guidance"]], ["check the evidence", "done"]
        )
        self.assertNotIn("TEST_BROKER_HOST", os.environ)
        self.assertIn("edited", [s["action"] for s in reply["steps"]])
        self.assertEqual(
            self.invoke("demo", "inner", "--value", "5")["guidance"],
            reply["guidance"][:1],
        )

    def test_failures_do_not_erase_primary_result(self):
        for case, code in (
            ("cycle", "command_cycle_or_depth"),
            ("protected", "protected_option"),
        ):
            self.assertEqual(
                self.invoke("demo", "run", "--case", case, code=1)["code"], code
            )
        result = self.invoke("demo", "run", "--case", "failed", code=2)
        self.assertEqual(result["data"]["child"], 5)
        self.assertEqual(result["retry"], "after-reconcile")
        self.assertEqual(result["followups"][0]["code"], "hook_write_unknown")
        self.assertNotIn("never in trace", json.dumps(result))

    def test_help_and_emergency_controls_survive_bad_pointer(self):
        pointer = self.repo / ".git/aos-extensions/active"
        pointer.chmod(0o600)
        pointer.write_bytes(b"damaged")
        for path in ([], ["fleet", "hold"]):
            reply = self.runner.invoke(
                cli, ["--repo-root", str(self.repo), *path, "--help"]
            )
            self.assertEqual(reply.exit_code, 0, reply.output)
            self.assertIn("Usage:", reply.stdout)
        self.assertEqual(
            self.invoke("fleet", "hold", "maintenance")["code"], "committed"
        )
        self.assertEqual(self.invoke("setup", "explain", code=2)["active"], "damaged")
        self.assertEqual(
            self.invoke("fleet", "release", "maintenance")["code"], "committed"
        )
        candidate = self.invoke("setup", "check", code=None)["extensions"]
        self.invoke("setup", "activate", candidate["digest"])

    def test_standalone_does_not_create_a_fleet(self):
        state = self.repo / ".git/aos"
        state.rename(self.repo / "backup")
        for flags in ([], ["--dry-run"]):
            self.assertTrue(self.invoke(*flags, "demo", "hello")["data"]["ready"])
        self.assertEqual(
            self.invoke("demo", "inner", "--value", "2", code=1)["code"],
            "fleet.unenrolled",
        )
        self.assertFalse(state.exists())
        reply = self.runner.invoke(cli, ["--repo-root", str(self.repo), "--help"])
        self.assertIn("Repository", reply.stdout)
        self.assertIn("demo", reply.stdout)
