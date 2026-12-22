"""Compare old settings with the migration tables without displaying values."""

import json
import re
import sys
from pathlib import Path

# The 0.8 loader permits newlines inside a quoted value. Capture only the key.
ENV_SETTING = re.compile(r'^(AOS_[A-Z_]+)="[^"]*"$', re.MULTILINE)


def mapping(section):
    guide = Path(__file__).with_name("README.md").read_text()
    table = guide.split(f"### {section} keys\n", 1)[1].split("\n##", 1)[0]
    return {
        tuple(key.split("."))
        for line in table.splitlines()
        if line.startswith("| `")
        for key in re.findall(r"`([^`]+)`", line.split("|")[1])
    }


def json_keys(data, prefix=()):
    if isinstance(data, dict):
        for key, value in data.items():
            path = (*prefix, key)
            yield path
            yield from json_keys(value, path)
    elif isinstance(data, list):
        for entry in data:
            yield from json_keys(entry, prefix)


def keys(path):
    text = path.read_text()
    if path.suffix == ".json":
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError
        yield from json_keys(data)
    else:
        for line in ENV_SETTING.sub("", text).splitlines():
            if line.strip() and not line.lstrip().startswith("#"):
                raise ValueError
        for match in ENV_SETTING.finditer(text):
            yield (match[1],)


def inventory(directory, extra=()):
    """Read the four standard files, and any settings file kept elsewhere."""
    status = 0
    found = False
    standard = [directory / name for name in (
        "pr-skills.env",
        "pr-skills.local.env",
        "config.json",
        "config.local.json",
    )]
    for path in (*standard, *extra):
        name = path.name
        if path in extra and not path.is_file():
            print(f"unreadable {name}", file=sys.stderr)
            status = 2
            continue
        if not path.exists():
            continue
        found = True
        patterns = mapping("JSON" if path.suffix == ".json" else "Environment")
        try:
            names = sorted(set(keys(path)))
        except (OSError, ValueError, RecursionError):
            print(f"unreadable {name}", file=sys.stderr)
            status = 2
            continue
        for parts in names:
            known = any(
                len(parts) == len(pattern)
                and all(p == "<id>" or p == key for p, key in zip(pattern, parts))
                for pattern in patterns
            )
            label = "listed" if known else "unmapped"
            print(label, name, json.dumps(".".join(parts)))
            if not known:
                status = max(status, 1)
    if not found:
        print("No 0.8 configuration files found", file=sys.stderr)
        return 2
    return status


if __name__ == "__main__":
    sys.exit(inventory(Path(sys.argv[1]), tuple(map(Path, sys.argv[2:]))))
