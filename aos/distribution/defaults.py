"""Create consumer-owned policy once, outside the managed runtime and skill locks."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from aos.core.catalog import starter
from aos.core.layout import directory

from .packaging import require
from .release import file_at

# The unedited docs-only template is recognized by rounds.github.DEFAULT_DOCS.
# Keep the v0.8.5 text so a new installation cannot enable a reports exemption.
DEFAULTS = {
    "config/.gitignore": "/config.local.jsonc\n/pr-telemetry.local.json\n",
    "config/config.jsonc": starter(),
    "policy/pr-review.md": """# Review policy

Use the review requirements shown by aos pr ready. Read the entire diff
during a cold review. Check the current head and outstanding findings
before signing off.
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
    home = directory(root)
    missing = {}
    for name, body in DEFAULTS.items():
        target = file_at(root, f"{home}/{name}")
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
