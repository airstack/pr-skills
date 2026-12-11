"""0003-compaction-config — keep a repo's own compact points when they leave the skill frontmatter (#115).

Before: each role skill carried `aos-compact-at` (and an optional `aos-compact-max`) in its `SKILL.md` frontmatter.
        The shipped values: `200k` for every role skill, `250k` for pr-review-owner; no max (1.5 x).
After:  the `compaction` section of `.aos-pr-skills/config/config.json` holds them, per role key, and the built-in
        values are lower (aos_models.BUILTIN_COMPACTION). A repo that never changed a skill gets the new defaults.

Repo part only. It reads each skill as the repo had it before this update: `git show HEAD:<skills>/<skill>/SKILL.md`.
The update has merged the new skills into the work tree by the time migrations run (and a local edit of the removed
line is a conflict), so the work tree no longer holds the value. HEAD does, until the update is committed.
Needed: a role skill at HEAD has a value other than the shipped one (or a max), and config.json has no `compaction`
entry for that role key with that key yet. Apply: write those values into config.json's `compaction` section. With no
config.json, it refuses and names the entries to add: a config.json with no `roles` would change the setup state.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import aos_migrate  # noqa: E402

# Frozen in time, like every migration: it imports only what the update tool ships beside it.
CONFIG_REL = ".aos-pr-skills/config/config.json"
# The role skills that shipped a compact point (v0.2.0): (role key, the shipped value).
SHIPPED = {
    "pr-coordinator": ("coordinator", "200k"),
    "pr-designer": ("designer", "200k"),
    "pr-director": ("director", "200k"),
    "pr-implementer": ("implementer", "200k"),
    "pr-merger": ("merger", "200k"),
    "pr-review-owner": ("review-owner", "250k"),
    "pr-work-on-issue": ("work-on-issue", "200k"),
}
FRONT_KEYS = {"aos-compact-at": "compactAt", "aos-compact-max": "compactMax"}


def _tokens(value: str) -> int | None:
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kKmM]?)\s*", value or "")
    return int(float(m.group(1)) * {"": 1, "k": 1_000, "m": 1_000_000}[m.group(2).lower()]) if m else None


def _skills_rel(root: Path) -> str:
    here = Path(__file__).resolve().parents[2]
    try:
        return here.relative_to(root.resolve()).as_posix()
    except ValueError:
        return ".agents/skills"


def _head_text(root: Path, rel: str) -> str:
    p = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=root, capture_output=True, text=True)
    return p.stdout if p.returncode == 0 else ""


def _front_values(text: str) -> dict[str, str]:
    """{compactAt, compactMax} from a SKILL.md's frontmatter, as written (`200k`); {} with none."""
    m = re.match(r"---\n(.*?)\n---", text, re.S)
    if not m:
        return {}
    out = {}
    for fk, ck in FRONT_KEYS.items():
        hit = re.search(rf"^\s+{fk}:\s*[\"']?([^\"'#\n]*?)[\"']?\s*(?:#.*)?$", m.group(1), re.M)
        if hit and _tokens(hit.group(1)):
            out[ck] = hit.group(1).strip()
    return out


def _config(root: Path) -> Path:
    return root / CONFIG_REL


def _wanted(root: Path) -> dict[str, dict[str, str]]:
    """{role key: {compactAt, compactMax}} for each role skill whose HEAD values differ from the shipped ones, less
    the keys config.json already sets for that role."""
    try:
        have = json.loads(_config(root).read_text(encoding="utf-8")).get("compaction") or {}
    except FileNotFoundError:
        have = {}
    except (OSError, ValueError) as e:
        raise aos_migrate.Broken(f"config.json does not parse: {type(e).__name__}") from None
    have = have if isinstance(have, dict) else {}
    out = {}
    skills = _skills_rel(root)
    for skill, (role, shipped) in SHIPPED.items():
        vals = _front_values(_head_text(root, f"{skills}/{skill}/SKILL.md"))
        if not vals or (_tokens(vals.get("compactAt", "")) == _tokens(shipped) and len(vals) == 1):
            continue
        mine = have.get(role) if isinstance(have.get(role), dict) else {}
        todo = {k: v for k, v in vals.items() if k not in mine}
        if todo:
            out[role] = todo
    return out


def repo_needed(root: Path) -> bool:
    return bool(_wanted(root))


def repo_apply(root: Path) -> str:
    wanted = _wanted(root)
    one_line = json.dumps(wanted, separators=(", ", ": "))
    path = _config(root)
    if not path.is_file():
        raise aos_migrate.Refused(f"no {CONFIG_REL}: run /pr-setup, then add to its compaction section: "
                                  f"{one_line}")  # fmt: skip
    data = json.loads(path.read_text(encoding="utf-8"))
    sec = data.get("compaction") if isinstance(data.get("compaction"), dict) else {}
    for role, vals in wanted.items():
        sec[role] = {**(sec.get(role) if isinstance(sec.get(role), dict) else {}), **vals}
    data["compaction"] = sec
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return "kept " + " ".join(f"{r}.{k}={v}" for r, vals in wanted.items() for k, v in vals.items())
