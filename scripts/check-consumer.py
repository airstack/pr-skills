"""Read review and landing policy from a local Git revision. Never run consumer code."""

import argparse
import base64
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aos.core.api import Refused
from aos.plugins.landing import gates, preflight
from aos.plugins.rounds.github import _config, _policy


class Checkout:
    repo = "offline/consumer"

    def __init__(self, root, ref):
        self.root = root
        self.tip = (
            self.git("rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}")
            .decode()
            .strip()
        )

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", str(self.root), *args],
            capture_output=True,
            check=True,
            timeout=15,
        ).stdout

    def file(self, path, executable=False):
        mode = self.git("ls-tree", self.tip, "--", ":(literal)" + path).split(b" ", 1)[
            0
        ]
        if mode not in ([b"100755"] if executable else [b"100644", b"100755"]):
            raise Refused("missing executable or file: " + path)
        return self.git("show", f"{self.tip}:{path}")

    def bootstrap(self, base):
        from aos.core import layout

        if self.git("ls-tree", base, "--", ".aos.env"):
            raw = self.file(".aos.env")
            if len(raw) > 4096:
                raise ValueError
            return layout.parse(raw.decode())
        return None

    def api(self, path):
        raw = self.file(unquote(path.split("/contents/", 1)[1].split("?", 1)[0]))
        return {
            "size": len(raw),
            "type": "file",
            "encoding": "base64",
            "content": base64.b64encode(raw).decode(),
        }


def check(source):
    cfg = _config(source, source.tip)
    _policy(source, source.tip, cfg)
    print("PASS review policy and referenced pages")
    settings = preflight.policy(source, source.tip)
    evidence = SimpleNamespace(head="0" * 40, repository_id="offline", target="offline")
    view = SimpleNamespace(evidence=evidence, tip=source.tip)
    job = gates.build(source, view, 1, "offline", {}, settings, (), [])
    for command, *args in job.get("steps", []):
        if command == "just" and args[:2] == ["--justfile", "justfile"]:
            source.file("justfile")
        else:
            source.file(command.removeprefix("./"), executable=True)
    print("PASS landing configuration and tracked entry points")
    print(
        "Static check only. Verify recipe dependencies, signoff gate names and actual results separately."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("checkout", type=Path)
    parser.add_argument("--ref", default="HEAD", help="Trusted target revision")
    args = parser.parse_args()
    try:
        check(Checkout(args.checkout, args.ref))
    except Refused as exc:
        sys.exit(f"BLOCKED {exc}")
    except (OSError, subprocess.SubprocessError, ValueError):
        sys.exit("BLOCKED unreadable revision or invalid policy file")
