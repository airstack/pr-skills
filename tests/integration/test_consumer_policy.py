"""Exercise the real local policy reader and executable selection on a Git fixture."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aos.core.api import Refused
from aos.plugins.landing.gates import build, execute
from aos.plugins.rounds.github import _policy
from tests.integration.test_review_cutover import EditForge


class ConsumerPolicy(unittest.TestCase):
    def test_only_the_configured_section_counts(self):
        forge = EditForge()
        cfg = {"AOS_DOC_PR_REVIEW": "rules/pr-review.md#Rules"}
        forge.policy = b"## Rules\nTwo reads\n## Other\nOld"
        first = _policy(forge, forge.tip, cfg)
        forge.policy = forge.policy.replace(b"Old", b"New")
        self.assertEqual(first, _policy(forge, forge.tip, cfg))
        forge.policy += b"\n## Rules\nDuplicate"
        with self.assertRaisesRegex(Refused, "ambiguous_heading"):
            _policy(forge, forge.tip, cfg)

    @patch.dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull)
    def test_pinned_just_recipe_and_runner_allowlist(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "repo"
            config = root / ".aos/config"
            config.mkdir(parents=True)
            policy = config.parent / "policy"
            policy.mkdir()
            for doc in ["pr-review", "docs-only-prs"]:
                (policy / (doc + ".md")).write_text("Local rules")
            (config / "config.jsonc").write_text(
                '{"managed": {"environment": {"AOS_VERIFY_CMD": "just verify-pr", "AOS_GATE_RUNNER": "runner"}}}'
            )
            (root / "justfile").write_text("verify-pr pr head:\n    echo OK\n")
            (root / "runner").write_text("#!/bin/sh\nexit 1\n")
            (root / "runner").chmod(0o755)

            def git(*args):
                return subprocess.check_output(
                    ["git", "-C", root, *args], text=True
                ).strip()

            git("init", "-q")

            def commit():
                git("add", ".")
                git(
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=test@example.org",
                    "commit",
                    "-qm",
                    "policy",
                )

            commit()
            checker = Path(__file__).resolve().parents[2] / "scripts/check-consumer.py"

            def check():
                return subprocess.run(
                    [sys.executable, checker, root],
                    capture_output=True,
                    text=True,
                    check=False,
                )

            self.assertIn("gates.json", check().stderr)
            (config / "gates.json").write_text(
                json.dumps(
                    {"aos": 1, "required": ["unit"], "commands": {"unit": "just test"}}
                )
            )
            commit()
            result = check()
            self.assertEqual(result.returncode, 0, result.stderr)
            head = "a" * 40
            view = SimpleNamespace(
                tip=git("rev-parse", "HEAD"),
                evidence=SimpleNamespace(repository_id="id", target="dev", head=head),
            )

            def job(cmd):
                return build(
                    EditForge(), view, 7, "plan", {}, {"AOS_VERIFY_CMD": cmd}, (), []
                )

            with self.assertRaisesRegex(Refused, "invalid_gate_path"):
                job("just verify-pr --force")
            binary = root.parent / "just"
            binary.write_text(f"""#!/bin/sh
set -eu
test "$#" = 5
test "$1" = --justfile
test "$2" = "$PWD/justfile"
test "$3" = verify-pr
test "$4" = 7
test "$5" = {head}
echo 'RESULT: OK — passed'
""")
            binary.chmod(0o755)
            with patch.dict(
                os.environ, PATH=str(root.parent) + os.pathsep + os.environ["PATH"]
            ):
                execute(root, job("just verify-pr"))
                (root / "justfile").write_text("modified")
                with self.assertRaisesRegex(Refused, "checkout_changed"):
                    execute(root, job("just verify-pr"))
