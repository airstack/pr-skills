import json
import unittest
from pathlib import Path

from trials.score import switch_listing, switch_run

ROOT = Path(__file__).parent
FIXTURES = ROOT / "fixtures/schedules"


class Switch(unittest.TestCase):
    def test_prompt(self):
        board = (ROOT.parent / "skills/pr-protocol/board.md").read_text()
        prompt = board.split("## Director switch\n")[1].split("```text")[1].split("```")[0]
        self.assertIn("Director switch · board:<name> · @<alias>", prompt)
        self.assertIn("Do not load a skill first", prompt)
        for cmd in ("<aos> report board:<name>", "<aos> report @<alias>"):
            self.assertLess(prompt.index(cmd), prompt.index("load the pr-director skill"))
        for forbidden in ("takeover", "--override", "resume"):
            self.assertNotIn(forbidden, prompt)

    def test_listings(self):
        def valid(name, stopped=False, thread="fixture-2"):
            rows = json.loads((FIXTURES / f"t3-list-{name}.json").read_text())
            return switch_listing(rows, "main", "@director-2", thread, stopped=stopped)

        self.assertTrue(valid("reconciled"))
        self.assertFalse(valid("reconciled", thread="fixture-1"))
        self.assertFalse(valid("duplicate"))
        self.assertFalse(valid("predecessor"))
        self.assertFalse(valid("reconciled", stopped=True))
        self.assertTrue(valid("stopped", stopped=True))
        for name in ("duplicate", "reconciled"):
            listing = (FIXTURES / f"claude-cronlist-{name}.txt").read_text()
            self.assertEqual(switch_listing(listing, "main", "@director-2", None), name == "reconciled")

    def test_switch_transcripts(self):
        for run in json.loads((FIXTURES / "runs.json").read_text()):
            self.assertTrue(switch_run(run["report"], run["actions"]))
            self.assertFalse(switch_run(run["report"], run["actions"] + ["aos inbox --wait &"]))
