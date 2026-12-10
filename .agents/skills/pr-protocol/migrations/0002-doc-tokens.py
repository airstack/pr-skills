"""0002-doc-tokens — pin each repo doc the skills cited by a literal path, so the repo keeps its layout (#87).

Before: the skills cite `docs/agents/*.md`, `docs/DEVELOPMENT.md` (and sections of it) and `AGENTS.md` literally.
After:  the skills cite `{{AOS_DOC_<NAME>}}` tokens, and the update tool renders each to its key's value. A key that
        is not set uses `.aos-pr-skills/policy/<name>.md` (aos_tokens.py).

Repo part only. Needed: the env file has no `AOS_DOC_*` line at all, and at least one old literal path from the token
list exists. A repo that later deletes a pin to use a default does not trigger it again.
A key whose old path is its default (`AOS_DOC_AGENTS`) is never pinned and never counts.
Apply: for each key whose old literal path exists, write its `AOS_DOC_*` line with that path. A section key's old path
is `docs/DEVELOPMENT.md#<Section>`: it is pinned when the file exists. A new repo gets the `policy/` defaults.
The env file is `.aos-pr-skills/config/pr-skills.env` of the checkout. When the env file is gitignored, or another
path (`AOS_PR_SKILLS_ENV`, the primary checkout's copy), the update PR cannot carry it: the part refuses and lists the
lines to add by hand on each machine.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import aos_env  # noqa: E402
import aos_migrate  # noqa: E402
import aos_tokens  # noqa: E402

HEADER = "# Pinned by migration 0002-doc-tokens: the skills cite the repo's docs where they are.\n"
HAS_DOC = re.compile(rf"^{aos_tokens.PREFIX}[A-Z_]+=", re.M)


def _pins(root: Path) -> dict[str, str]:
    """{key: old literal path} for each key whose old path exists in `root`. A key whose old path is its default
    (`AOS_DOC_AGENTS`: `AGENTS.md`) needs no pin, and alone it never makes the part needed."""
    return {
        k: old
        for k, (_, old) in aos_tokens.KEYS.items()
        if old != aos_tokens.default(k) and (root / aos_tokens.split(old)[0]).is_file()
    }


def _text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _ignored(root: Path, rel: str) -> bool:
    p = subprocess.run(["git", "check-ignore", "-q", "--", rel], cwd=root, capture_output=True)
    if p.returncode > 1:
        raise aos_migrate.Broken(f"git check-ignore {rel}: {p.stderr.decode(errors='replace').strip()}")
    return p.returncode == 0


def repo_needed(root: Path) -> bool:
    return not HAS_DOC.search(_text(aos_env.env_file(root))) and bool(_pins(root))


def repo_apply(root: Path) -> str:
    pins = _pins(root)
    lines = "".join(f'{k}="{v}"\n' for k, v in pins.items())
    one_line = "; ".join(f'{k}="{v}"' for k, v in pins.items())
    env = aos_env.env_file(root)
    own = root / aos_env.ENV_REL
    if env.resolve() != own.resolve() or _ignored(root, aos_env.ENV_REL):
        # The update PR cannot carry a gitignored file: each machine adds the lines itself.
        raise aos_migrate.Refused(f"{env} is not committed at {aos_env.ENV_REL}: add to it by hand: {one_line}")
    text = _text(own)
    own.parent.mkdir(parents=True, exist_ok=True)
    own.write_text(text + ("" if text.endswith("\n") or not text else "\n") + HEADER + lines, encoding="utf-8")
    return "pinned " + " ".join(f"{k}={v}" for k, v in pins.items())
