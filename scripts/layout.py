"""Print a checkout path from the tag's root manifest. Run from any directory."""

import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", choices=["skills", "migrations"])
    args = parser.parse_args()
    try:
        layout = json.loads((ROOT / "pr-skills.json").read_text())
        if type(layout["schema"]) is not int or layout["schema"] != 1:
            raise ValueError
        paths = {}
        for name in ("skills", "migrations"):
            rel = layout[name]
            if not all(re.fullmatch(r"[a-zA-Z0-9_][a-zA-Z0-9_.-]*", part) for part in rel.split("/")):
                raise ValueError
            path = ROOT / rel
            if path.resolve() != path or not path.is_dir():
                raise ValueError
            paths[name] = path
        a, b = paths.values()
        if a == b or a in b.parents or b in a.parents:
            raise ValueError
    except (OSError, KeyError, ValueError, AttributeError, TypeError):
        parser.error("invalid pr-skills.json or missing directory")
    print(paths[args.directory])


if __name__ == "__main__":
    main()
