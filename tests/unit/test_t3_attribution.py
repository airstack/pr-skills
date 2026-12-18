import json
import os
import subprocess
import unittest
from unittest.mock import patch

from aos.native import attribution, t3


class T3Attribution(unittest.TestCase):
    def setUp(self):
        t3._configured.cache_clear()
        self.addCleanup(t3._configured.cache_clear)
        self.enterContext(patch.dict(os.environ, {"T3CODE_THREAD_ID": "thread-local"}))
        self.run_cli = self.enterContext(patch.object(t3.subprocess, "run"))

    def test_one_lookup_with_public_fields_and_explicit_precedence(self):
        self.run_cli.return_value.stdout = json.dumps(
            {
                "instanceId": "claudeAgent",
                "model": "claude-opus-5-5",
                "options": [{"id": "effort", "value": "medium"}],
            }
        )
        actor = {"skill": "pr-reviewer", "agent": "r"}
        first = t3.public_actor(actor)
        self.assertIn(
            "model=t3:claude:claude-opus-5-5:medium", attribution.tag_fields({}, first)
        )
        self.assertIn("modelSource=thread", attribution.tag_fields({}, first))
        self.assertNotIn(
            "modelSource",
            attribution.tag_fields({"signatures": {"tagFields": ["effort"]}}, first),
        )
        second = t3.public_actor(dict(actor, model="explicit"))
        self.assertNotIn("modelSource", attribution.tag_fields({}, second))
        self.assertIn(
            "model=::explicit:",
            attribution.tag_fields({"signatures": {"tagFields": ["model"]}}, second),
        )
        self.run_cli.assert_called_once()
        self.assertEqual(
            self.run_cli.call_args.args[0],
            ["t3", "thread", "configure", "--json", "thread-local"],
        )

    def test_unavailable_or_invalid_data_leaves_identity_unchanged(self):
        for result in (
            subprocess.TimeoutExpired("t3", 3),
            OSError(),
            subprocess.CompletedProcess([], 0, b"bad"),
        ):
            t3._configured.cache_clear()
            self.run_cli.side_effect = [result]
            self.assertEqual(t3.public_actor({"agent": "r"}), {"agent": "r"})

    def test_native_reads_skip_lookup(self):
        self.assertEqual(attribution.prepare(None, ["status"], {}), ["status"])
        self.run_cli.assert_not_called()
