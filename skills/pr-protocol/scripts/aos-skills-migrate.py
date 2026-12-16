#!/usr/bin/env python3
"""One-release validation bridge invoked by the v0.4.0 updater after merge writes the new lock."""

import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aos_env  # noqa: E402


def main():
    root = Path.cwd()
    lock = aos_env.lock_file(root)
    if not lock.resolve().is_relative_to(root):
        print("REFUSED|source lock must be committed inside the repo")
        return 1
    for rel in (lock.resolve().relative_to(root).as_posix(), ".aos-pr-skills.lock"):
        result = subprocess.run(["git", "show", "HEAD:" + rel], capture_output=True, text=True)
        if result.returncode == 0:
            break
    if "tag v0.4.0" not in result.stdout.splitlines():
        print("REFUSED|restore managed files and lock from HEAD, upgrade to v0.4.0 first")
        return 1
    p = aos_env.aos_dir(root) / "fleet.json"
    if p.exists():
        data = json.loads(p.read_text())
        if data.get("pending") == dict(source="v0.4.0", target="v0.5.0", phase="prepared") and data["schema"] == 1:
            print("MIGRATE|pending|v0.5.0|fleet|verify")
            return 0
    print("REFUSED|prepare fleet with migrations/v0.5.0/README.md from the upstream tag")
    return 1


if __name__ == "__main__":
    with aos_env.invocation("skills migrate"):
        try:
            sys.exit(main())
        except (OSError, KeyError, ValueError) as exc:
            print(f"INSTRUMENT|{exc}")
            sys.exit(2)
