import unittest
from pathlib import Path

ROOT = Path(__file__).parent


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
