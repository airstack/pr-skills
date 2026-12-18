"""Load the example plugin through the scoped command catalog."""

import json
import shutil
import subprocess
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from click.testing import CliRunner

from aos.cli import InstalledRoutes
from aos.core.extensions import activate, check
from aos.forge import Collection, GitHub
from aos.forge.facts import Outcome
from aos.plugins.scoped import workflow
from aos.plugins.scoped.runtime import compose
from tests.unit.test_scoped_issues import PR


class VersionIntents(unittest.TestCase):
    def setUp(self):
        checkout = Path(self.enterContext(tempfile.TemporaryDirectory()))
        subprocess.run(["git", "init", "-q", checkout], check=True)
        root = checkout / ".aos-pr-skills"
        source = Path(__file__).resolve().parents[2] / "examples/version-intents"
        plugin = "plugins/example/version-intents"
        shutil.copytree(source, root / plugin)
        (root / "config").mkdir()
        (root / "config/pr-skills.json").write_text(
            json.dumps({"schema": 1, "aos": {"path": "runtime"}, "plugins": [plugin]})
        )
        catalog = dict(InstalledRoutes().leaves())
        activate(checkout, catalog, check(checkout, catalog)["digest"], operator=True)
        self.cmd = compose(checkout, workflow.ACTIONS)
        self.api = Mock(spec=GitHub)
        self.api.client = Mock(
            host=PR.repository.host, repo=PR.repository.name, root=checkout
        )
        self.api.repository = PR.repository
        self.api.closing_links.return_value = Collection((), True)
        self.enterContext(patch.object(workflow, "forge", return_value=self.api))
        state = {
            "state": "open",
            "review_coverage": "complete",
            "signoff": True,
            "test_state": "passed",
            "warnings": [],
        }
        self.enterContext(patch.object(workflow, "brief", return_value=state))

    def merge(self, *args):
        reply = CliRunner().invoke(
            self.cmd,
            ["pr", "merge", str(PR.number), "--json", *args],
            catch_exceptions=False,
        )
        self.assertEqual(reply.exit_code, 0, reply.output)
        return json.loads(reply.stdout)

    def test_guidance_repeats_without_merging_twice(self):
        commit = "c" * 40
        pr = replace(PR, draft=False)
        merged = replace(pr, merged_at="now", merge_commit=commit)
        self.api.pull.side_effect = [pr, pr, merged, merged]
        self.api.merge.return_value = Outcome("observed", "inspect", commit)
        for _ in range(2):
            result = self.merge()
            self.assertEqual(result["data"]["merged"], commit)
            self.assertIn(
                "aos release version pending --commit " + commit,
                result["guidance"][0]["text"],
            )
        self.api.merge.assert_called_once_with(pr, method="squash")

    def test_no_guidance_without_observed_commit(self):
        self.assertEqual(self.merge("--dry-run")["guidance"], [])
        self.api.pull.return_value = replace(PR, merged_at="now", merge_commit=None)
        self.assertEqual(self.merge()["guidance"], [])
        self.api.merge.assert_not_called()
        self.api.pull.return_value = replace(PR, draft=False)
        self.api.merge.return_value = Outcome("uncertain", "inspect")
        result = self.merge()
        self.assertEqual(result["data"]["submitted"], "uncertain")
        self.assertEqual(result["guidance"], [])
