import json
import unittest
from pathlib import Path
from types import SimpleNamespace

import click
from click.testing import CliRunner

from aos.core.extensions import Selection
from aos.core.invocation import current
from aos.plugins.scoped.runtime import action, checkout, compose


class Scoped(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.hooks = []

        @action("pr.ready", write=True, editable=("verbose",))
        @click.option("--verbose", is_flag=True)
        def ready(verbose):
            self.calls.append(("ready", verbose))
            return {"path": str(checkout())}

        @action("pr.status", write=False)
        def status():
            return current().run("pr.ready")

        self.actions = [ready, status]

    def call(self, *args, loader=None):
        def select(root, leaves):
            return Selection("digest", {}, {"pr.ready": self.hooks})

        cmd = compose(Path("/consumer"), self.actions, loader=loader or select)
        result = CliRunner().invoke(cmd, [*args, "--json"], catch_exceptions=False)
        self.assertEqual(result.exit_code, 0, result.output)
        return json.loads(result.stdout)

    def hook(self, phase, fn, write=False):
        self.hooks.append(
            SimpleNamespace(
                phase=phase,
                write=write,
                dry_run=False,
                env=(),
                provider="demo",
                load=lambda: fn,
            )
        )

    def test_hook_order(self):
        def edit(ctx):
            ctx.args.verbose = True

        self.hook("before", edit)
        self.hook(
            "after",
            lambda ctx, result: self.calls.append(("after", result["data"]["path"])),
        )
        self.call("pr", "ready")
        self.assertEqual(self.calls, [("ready", True), ("after", "/consumer")])

    def test_preview(self):
        self.hook("before", lambda ctx: self.calls.append("write"), True)
        self.call("pr", "ready", "--dry-run")
        self.assertFalse(self.calls)

    def test_hook_failure_does_not_replace_result(self):
        self.hook("before", lambda ctx: ctx.refuse("bad"))
        self.hook("after", lambda ctx, result: ctx.refuse("bad"), True)
        result = self.call("pr", "ready")
        self.assertEqual(len(result["guidance"]), 2)
        self.assertEqual(self.calls, [("ready", False)])

    def test_damaged_selection(self):
        def broken(*args):
            raise ValueError

        self.call("pr", "ready", loader=broken)
        self.assertEqual(self.calls, [("ready", False)])
