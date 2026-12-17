"""Create consumer-owned policy once, outside the managed runtime and skill locks."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .packaging import HOME, require
from .release import file_at

# The unedited docs-only template is recognized by rounds.github.DEFAULT_DOCS.
# Keep the v0.8.5 text so a new installation cannot enable a reports exemption.
DEFAULTS = {
    "config/.gitignore": "/config.local.json\n/pr-skills.local.env\n",
    "config/pr-skills.json": """{
  "schema": 1,
  "aos": {"path": "runtime"},
  "plugins": []
}
""",
    "config/config.json": """{
  "schema": 1,
  "roles": {
    "review-reader": {"models": ["@top"], "differFrom": "implementer"}
  }
}
""",
    "config/pr-skills.env": """# Shared policy. Put local choices in ignored pr-skills.local.env.
# Leave the branch empty to use the repository's default branch.
AOS_BASE_BRANCH=""
AOS_PRIORITIES="P0 P1 P2"
AOS_SKILLS_UPSTREAM="airstack/pr-skills"
AOS_REPORT_PUBLIC_NAME=""
AOS_REVIEW_FINDINGS_ONLY=""
AOS_MERGE_ASIS_CI="yes"
AOS_MERGE_CI_START="auto"
AOS_MERGE_CI_WORKFLOW=""
AOS_MERGE_CI_JOBS=""
""",
    "policy/pr-review.md": """# Review policy

Use the built-in review minimums. Classify the current head as owner unless a root decision is required. Record any additional required reads on the Review depth line.
Read the entire diff during a cold review. Resolve all blocking findings
and verify the current plan before signing off.
""",
    "policy/docs-only-prs.md": """# Docs-only PRs

This file says which PRs land with no suite, and which sign off with no review rounds. Write the rules below this
paragraph. With none, the skills keep their default.

None: skip this step.
""",
}


def seed(checkout: Path) -> list[str]:
    """Publish complete, missing defaults only. Never own or replace consumer files."""
    root = checkout.resolve(strict=True)
    missing = {}
    for name, body in DEFAULTS.items():
        target = file_at(root, f"{HOME}/{name}")
        if target.exists():
            require(target.is_file(), f"expected a regular file: {name}")
        else:
            missing[target] = body

    created = []
    for target, body in missing.items():
        target.parent.mkdir(parents=True, exist_ok=True)
        # A crash must not leave a partial policy for the next init to preserve.
        # Link without replacement, even if the operator created it during setup.
        with NamedTemporaryFile(dir=target.parent) as draft:
            draft.write(body.encode())
            draft.flush()
            os.fchmod(draft.fileno(), 0o644)
            os.fsync(draft.fileno())
            try:
                os.link(draft.name, target)
            except FileExistsError:
                require(
                    not target.is_symlink() and target.is_file(),
                    f"invalid configuration path: {target}",
                )
            else:
                created.append(target.relative_to(root).as_posix())
    return created
