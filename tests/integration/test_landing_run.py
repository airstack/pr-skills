"""One CLI grant through the real planners and a simulated forge."""

import json
from unittest.mock import patch

from click.testing import CliRunner

from aos.cli import cli
from tests.integration.test_review_landing import PublicationFixture


class LandingRun(PublicationFixture):
    def invoke(self, *options, code=0, generation="1"):
        with (
            patch("aos.cli.lookup", return_value="node"),
            patch("aos.plugins.landing.commands.merge.GitHub", return_value=self.forge),
        ):
            args = [
                "--repo-root",
                str(self.operator.store.directory.parent),
                "--as",
                "m",
                "e-m",
                "--trace",
                "pr",
                "landing",
                "run",
                "--generation",
                generation,
                *options,
            ]
            reply = CliRunner(env={"AOS_RAW_JSON": "1"}).invoke(
                cli, args, catch_exceptions=False
            )
        self.assertEqual(reply.exit_code, code, reply.output)
        return json.loads(reply.output)

    def test_preview_then_publish_then_resume(self):
        self.claim()
        before = self.operator.state.describe()
        preview = self.invoke()
        self.assertEqual(preview["execution"], "planned")
        self.assertEqual(self.forge.put_count, 0)
        self.assertEqual(self.operator.state.describe(), before)
        self.assertEqual(
            self.invoke("--publish", generation="2", code=1)["code"],
            "landing.wrong_receiver",
        )
        result = self.invoke("--publish")
        self.assertEqual(result["code"], "merged_pending_reconciliation")
        self.assertEqual(result["next"]["actor"], "d")
        self.assertIn("pr.landing.merge", [s["route"] for s in result["steps"]])
        replay = self.invoke("--publish")
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["data"]["merge_sha"], result["data"]["merge_sha"])
        self.assertEqual(self.forge.put_count, 1)

    def test_example_release_hook_replays_guidance_without_merging_twice(self):
        import shutil
        from pathlib import Path

        from aos.core.extensions import activate, check
        from aos.core.invocation.mount import bundled

        self.claim()
        checkout = self.operator.store.directory.parent
        root = checkout / ".aos-pr-skills"
        source = Path(__file__).resolve().parents[2] / "examples/version-intents"
        shutil.copytree(source, root / "plugins/example/version-intents")
        (root / "config").mkdir(parents=True)
        (root / "config/pr-skills.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "aos": {"path": "runtime"},
                    "plugins": ["plugins/example/version-intents"],
                }
            )
        )
        catalog = bundled(cli.commands)
        with patch("aos.core.extensions.primary", return_value=checkout):
            activate(
                checkout, catalog, check(checkout, catalog)["digest"], operator=True
            )
        for _ in range(2):
            result = self.invoke("--publish")
            self.assertIn(
                "aos release version pending --commit " + result["data"]["merge_sha"],
                result["guidance"][0]["text"],
            )
        self.assertEqual(self.forge.put_count, 1)

    def test_lost_reply_cannot_retry(self):
        self.claim()
        original = self.forge.api

        def lose(path, *args, **kwargs):
            result = original(path, *args, **kwargs)
            if path.endswith("/merge"):
                raise OSError("lost reply")
            return result

        self.forge.api = lose
        for _ in range(2):
            result = self.invoke("--publish", code=2)
            self.assertEqual(result["retry"], "after-reconcile")
            self.assertIn("reconcile", result["next"]["cmd"])
        self.assertEqual(self.forge.put_count, 1)

    def test_draft_is_returned_without_a_write(self):
        self.claim()
        self.forge.row["isDraft"] = True
        self.assertEqual(self.invoke("--publish", code=1)["code"], "landing.draft")
        self.assertEqual(self.forge.put_count, 0)

    def test_short_budget_stops_and_names_the_unused_grant(self):
        from time import time_ns

        self.claim()
        with patch("aos.core.engine.time_ns", return_value=time_ns() + 45_000_000_000):
            result = self.invoke("--publish", code=1)
        self.assertEqual(result["code"], "landing.insufficient_lease")
        self.assertIn("landing release 7", result["next"]["cmd"])
        self.assertEqual(self.forge.put_count, 0)

    def test_pending_does_not_create_an_intent(self):
        self.claim()
        rollup = self.forge.row["last"]["nodes"][0]["commit"]["statusCheckRollup"]
        rollup["state"] = "PENDING"
        self.assertEqual(self.invoke("--publish")["code"], "pending")
        self.assertEqual(self.forge.put_count, 0)
        rollup["state"] = "SUCCESS"
        self.assertEqual(
            self.invoke("--publish")["code"], "merged_pending_reconciliation"
        )

    def test_post_merge_failure_and_replay_are_independent_of_publication(self):
        from aos.core.extensions import activate, check
        from aos.core.invocation.mount import bundled

        self.claim()
        checkout = self.operator.store.directory.parent
        root = checkout / ".aos-pr-skills"
        plugin = root / "plugins/release"
        (root / "config").mkdir(parents=True)
        (plugin / "hooks").mkdir(parents=True)
        (root / "config/pr-skills.json").write_text(
            json.dumps(
                {
                    "schema": 1,
                    "aos": {"path": "runtime"},
                    "plugins": ["plugins/release"],
                }
            )
        )
        (plugin / "plugin.json").write_text(
            json.dumps(
                {
                    "name": "release",
                    "api": 1,
                    "version": "1.0.0",
                    "hooks": [
                        {
                            "command": "pr.landing.run",
                            "before": "hooks/run.py",
                            "after": "hooks/run.py",
                        },
                        {"command": "pr.landing.merge", "after": "hooks/report.py"},
                    ],
                }
            )
        )
        (plugin / "hooks/run.py").write_text("""
from aos.sdk import before_hook, after_hook

@before_hook(write=True)
def before(ctx):
    ctx.note("release preparation")

@after_hook(write=True)
def after(ctx, result):
    if result.code=="merged_pending_reconciliation":
        raise TimeoutError("release receipt lost")
""")
        (plugin / "hooks/report.py").write_text("""
from aos.sdk import after_hook
@after_hook(write=False)
def after(ctx, result):
    ctx.note("granular step")
""")
        catalog = bundled(cli.commands)
        with patch("aos.core.extensions.primary", return_value=checkout):
            activate(
                checkout, catalog, check(checkout, catalog)["digest"], operator=True
            )
        self.assertEqual(self.invoke()["execution"], "deferred")
        self.assertEqual(self.forge.put_count, 0)
        result = self.invoke("--publish", code=2)
        self.assertEqual(result["code"], "merged_pending_reconciliation")
        self.assertEqual(result["retry"], "after-reconcile")
        self.assertEqual(
            [n["text"] for n in result["guidance"]],
            ["release preparation", "granular step"],
        )
        replay = self.invoke("--publish")
        self.assertTrue(replay["replayed"])
        self.assertEqual(replay["guidance"], [])
        self.assertEqual(self.forge.put_count, 1)
