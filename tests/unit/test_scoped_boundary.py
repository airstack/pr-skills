import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Managed authority, seat and delivery code. Scoped work runs without them.
MANAGED = (
    "aos.cli",
    "aos.core.delivery",
    "aos.core.engine",
    "aos.core.enrollment",
    "aos.core.history",
    "aos.core.state",
    "aos.core.store",
    "aos.core.tracing",
    "aos.core.watcher",
    "aos.plugins.board",
    "aos.plugins.controls",
    "aos.plugins.effects",
    "aos.plugins.inbox",
    "aos.plugins.rounds",
    "aos.plugins.scheduler",
    "aos.plugins.seats",
    "aos.plugins.tags",
)


def loaded(checkout, *args):
    code = (
        "import json, sys\n"
        f"sys.path.insert(0, {str(ROOT)!r})\n"
        "from aos.entry import main\n"
        f"sys.argv[1:] = {list(args)!r}\n"
        "try:\n"
        f"    main({str(checkout)!r})\n"
        "except SystemExit:\n"
        "    pass\n"
        "print(json.dumps(sorted(m for m in sys.modules if m.startswith('aos'))),"
        " file=sys.stderr)\n"
    )
    env = {**os.environ, "HOME": str(checkout), "AOS_LOG_LEVEL": "off"}
    for name in ("AOS_SEAT", "AOS_EXECUTION"):
        env.pop(name, None)
    result = subprocess.run(
        [sys.executable, "-I", "-c", code],
        cwd=checkout,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    result.check_returncode()
    return json.loads(result.stderr.strip().splitlines()[-1])


class ScopedBoundary(unittest.TestCase):
    def test_scoped_commands_load_no_managed_modules(self):
        with tempfile.TemporaryDirectory() as tmp:
            checkout = Path(tmp)
            subprocess.run(["git", "init", "-q", tmp], check=True)
            for args in (
                ("protocol", "owner", "--json"),
                ("events", "trace", "abcdefgh", "--json"),
                ("pr", "--help"),
            ):
                with self.subTest(args=args):
                    modules = loaded(checkout, *args)
                    self.assertIn("aos.plugins.scoped.commands", modules)
                    self.assertEqual([m for m in modules if m.startswith(MANAGED)], [])


if __name__ == "__main__":
    unittest.main()
