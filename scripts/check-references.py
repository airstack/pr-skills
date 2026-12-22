"""Check shipped references against a consumer with custom mappings."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aos.docs.check import Checker
from aos.docs.roots import Roots
from aos.host import config


def main():
    project = config.load(ROOT / "tests/fixtures/docs-consumer/.aos/config/project.jsonc")
    config.validate_docs(project)
    roots = Roots(ROOT, project["docs"], project["docAliases"])
    checker = Checker(roots, ci=True)
    checker.run((path, ROOT) for folder in ("skills", "guides")
                for path in sorted((ROOT / folder).rglob("*.md")))
    for problem in checker.problems:
        print("{source}:{line} · {target} · {reason}".format(**problem))
    return int(bool(checker.problems))


if __name__ == "__main__":
    sys.exit(main())
