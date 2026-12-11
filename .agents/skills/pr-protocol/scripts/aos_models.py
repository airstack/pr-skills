"""aos_models.py — repo model policy, machine capabilities, and the route each role gets (#90).

Two files, both under `.aos-pr-skills/config/`, both read from the primary checkout only:
  config.json        committed, by `/pr-setup` in a PR: the models, `need`, effort, `via` and `differFrom` per role;
                     the `compaction` section (compact points per role, #115); the `tools` section (#117)
  config.local.json  gitignored, by `/pr-setup-machine`: this machine's T3 instances, harness models, options,
                     unusable routes, catalog entries and approvals
And two state files under `<state>/models/` (`aos_env.aos_dir`), each entry with an expiry:
  working.json       `approve --until`, `avoid`, `mark-failed`
  filled.json        the route `pick --pr N` gave each role on each PR (for `differFrom`)

`aos-models.py` (pick, explain, approve, avoid, mark-failed, catalog, lint, save-machine) and `aos-setup.py check`
are the commands; the loader calls `check` in-process. Writers lock `<file>.lock`, write a temp file, and rename.

The role kinds, the driver table and the shipped catalog are fixed here, not in config.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import aos_env
import aos_runtime

HERE = Path(__file__).resolve().parent
CONFIG_REL = f"{aos_env.HOME}/config/config.json"
LOCAL_REL = f"{aos_env.HOME}/config/config.local.json"
SCHEMA = 1  # tools read this schema and the one before it; a newer one is broken

# Role key -> (kind, skill). The kind is fixed in code: a seat needs its own thread and outlives its starter; a read
# answers once.
ROLES: dict[str, tuple[str, str]] = {
    "coordinator": ("seat", "pr-coordinator"),
    "designer": ("seat", "pr-designer"),
    "implementer": ("seat", "pr-implementer"),
    "review-owner": ("seat", "pr-review-owner"),
    "review-reader": ("read", "pr-review-subagent"),
    "security-lead": ("seat", "pr-security-review"),
    "security-slice": ("read", ""),
    "council": ("read", ""),
    "reader": ("read", ""),
    "merger": ("seat", "pr-merger"),
    "director": ("seat", "pr-director"),
    "work-on-issue": ("seat", "pr-work-on-issue"),
    # A security review read (per-PR security reads, the arc security round, #113). It runs pr-review-subagent, but
    # the hook maps that skill to review-reader: no skill here.
    "security-reader": ("read", ""),
    "ruler": ("seat", "pr-ruler"),  # a seat that rules on asks from other seats (#119)
}
SKILL_ROLES = {skill: role for role, (_, skill) in ROLES.items() if skill}  # a role skill -> its role key
BUILTIN_ENTRY = {"models": ["@top"], "need": "first", "effort": "medium"}
# Roles whose built-in entry differs from "*": the design council and the security slices read on every top-tier model
# the harness can run, so their independent reads get more than one model by default (#91). Effort medium, as for
# every role (#114): a repo raises a role to high in config.json.
BUILTIN_ROLES = {
    "council": {"models": ["@top"], "need": "all", "effort": "medium"},
    "security-slice": {"models": ["@top"], "need": "all", "effort": "medium"},
}
BUILTIN = {"schema": SCHEMA, "allowProxy": False, "roles": {"*": BUILTIN_ENTRY, **BUILTIN_ROLES}}
# Required reads (#145): what `aos-read-protocol.py <role skill>` prints, in order. An entry is a path from the repo
# root (the whole file), `<path>#<heading>` (one Markdown section), or `@runbook` (the role's runbook). The built-in
# list of a role: the pr-protocol SKILL.md sections its skill cites (or the whole file), the references it needs, then
# the runbook. A repo sets `requiredReads` in a role entry (or "*") of config.json; the list replaces the built-in
# one whole, and `@builtin` in it stands for the built-in list (`required_reads`). Never the agent instructions file:
# the harness loads it in every session.
_PROTOCOL_REL = ".agents/skills/pr-protocol"
_SKILL = f"{_PROTOCOL_REL}/SKILL.md"


def _refs(*names: str) -> list[str]:
    return [f"{_PROTOCOL_REL}/references/{n}" for n in names]


BUILTIN_READS: dict[str, list[str]] = {
    "*": [_SKILL, "@runbook"],
    "director": [_SKILL, *_refs("active-board.md", "models.md"), "@runbook"],
    "designer": [_SKILL, *_refs("active-board.md"), "@runbook"],
    "coordinator": [_SKILL, *_refs("lifecycle.md", "tags.md", "active-board.md", "models.md"), "@runbook"],
    # The implementer posts only `hold`, `finding-ack` and `hold-clear`, through aos-tag.sh: no tags.md (#145).
    "implementer": [f"{_SKILL}#{h}" for h in ("Operations", "Script lines", "Signatures", "Posting a tag",
                                              "The PR plan", "Compaction", "Deviation", "Formatting")] + ["@runbook"],
    "review-owner": [_SKILL, *_refs("lifecycle.md", "tags.md", "models.md"), "@runbook"],
    "security-lead": [_SKILL, *_refs("models.md"), "@runbook"],
    "ruler": [_SKILL, *_refs("tags.md"), "@runbook"],
    "work-on-issue": [_SKILL, *_refs("lifecycle.md", "tags.md", "active-board.md", "models.md"), "@runbook"],
    # Not role keys (no route): the setup skills, by skill name.
    "pr-setup": [_SKILL, *_refs("models.md"), "@runbook"],
    "pr-setup-machine": [_SKILL, *_refs("models.md"), "@runbook"],
}  # fmt: skip
READ_KEYS = ("compaction", "requiredReads")  # the per-role settings a role entry may hold beside its route (#145)
AGENT_FILES = ("AGENTS.md", "CLAUDE.md")  # loaded by the harness in every session: never a required read
# Compaction (#115): a top-level `compaction` section of config.json, keyed by role key with "*" as the fallback. Not
# in the role entries (a role entry is taken whole) and not in role_hash(): it changes no route. It merges key by key:
# built-in "*", built-in role, the repo's "*", the repo's role. No config.local.json layer.
#   compactAt    the seat hook's notice, at the end of a turn past it
#   compactMax   past it the notice comes at every stop, and autoCompact acts; default COMPACT_MAX_FACTOR x compactAt
#   autoCompact  true: the hook queues `/compact` past compactMax; false: notice only
BUILTIN_COMPACTION = {
    "*": {"compactAt": "150k", "autoCompact": False},
    "review-owner": {"compactAt": "250k"},
    "review-reader": {"compactAt": "150k"},
}  # No ruler entry: it takes the "*" point, near its measured best (#119).
COMPACT_KEYS = ("compactAt", "compactMax", "autoCompact")
# Tools (#117): a top-level `tools` section of config.json, {name: {"run": <command>, "use": <one line>}}. The runbook's
# TOOLS lines list them (aos-read-protocol.py). A repo entry replaces the built-in one whole; `null` turns one off.
# `run` is a command from the repo root: its first word is a path that `check` looks for.
BUILTIN_TOOLS = {
    "read-files": {"run": ".agents/skills/pr-protocol/tools/read-files.py",
                   "use": "Read several files or line ranges in one call, with line numbers"},
}  # fmt: skip
TOOL_KEYS = ("run", "use")
# Nudges (#148): a top-level `nudges` section of config.json. `read-batch`: after `after` single read-only batches in a
# row, the seat hook adds `text` once, at most once per `gapMinutes`. `reads.kinds` are the neutral call kinds that
# count (an adapter maps its tools: read, search, shell, edit, other); `reads.shell` is a regex on a shell command.
# A repo entry replaces the built-in one key by key; `null` or `"off": true` turns it off.
BUILTIN_NUDGES = {
    "read-batch": {
        "off": False,
        "after": 3,
        "gapMinutes": 20,
        "reads": {
            "kinds": ["read", "search"],
            "shell": r"^\s*(cat|sed -n|head|tail|grep|rg|ls|wc|git (show|diff|log|blame)|type|findstr|Get-Content"
            r"|Select-String)\b",
        },
        "text": "Batch independent reads in one call: `read-files a.ts:10-80 b.ts`, or parallel tool calls.",
    }
}
NUDGE_KEYS = ("off", "after", "gapMinutes", "reads", "text")
CALL_KINDS = ("read", "search", "shell", "edit", "other")
COMPACT_MAX_FACTOR = 1.2
NEEDS = ("first", "all")
EFFORTS = ("minimal", "low", "medium", "high", "xhigh", "max")
TIERS = ("top", "mid", "fast")
ROLE_KEYS = ("models", "need", "effort", "via", "differFrom")
CLASSES = ("quota", "not-in-plan", "bad-id", "disabled")

# The shipped catalog: model id -> vendor, tier, aliases. Kept short and sure; `config.json` and `config.local.json`
# add entries in the same form (`catalog`), so a new model never waits for a release.
CATALOG: dict[str, dict[str, Any]] = {
    "claude-fable-5-2": {"vendor": "anthropic", "tier": "top", "aliases": ["fable"]},
    "claude-opus-5-5": {"vendor": "anthropic", "tier": "top", "aliases": ["opus"]},
    "claude-sonnet-5-5": {"vendor": "anthropic", "tier": "mid", "aliases": ["sonnet"]},
    "claude-haiku-5-5": {"vendor": "anthropic", "tier": "fast", "aliases": ["haiku"]},
}


@dataclass(frozen=True)
class Driver:
    alias: str  # the harness name a config may use for it ("" = none)
    vendor: str  # its home vendor ("" = unknown)
    multi: bool  # in the built-in table of multi-vendor harnesses: it bills other vendors' models on its own plan


# T3 `driverKind` -> what the harness is. An unlisted driver serves only its own models natively: another vendor's
# model on it is a proxy route. A driver alias names its harness in `via`, `avoid` and `harnessModels`.
DRIVERS: dict[str, Driver] = {
    "claudeAgent": Driver("claude", "anthropic", False),
    "codex": Driver("codex", "openai", False),
    "cursor": Driver("", "", True),
    "grok": Driver("grok", "xai", True),
    "antigravity": Driver("antigravity", "google", True),
}
# A harness without T3 (aos_runtime.harness()) -> its home vendor and whether it is multi-vendor.
HARNESS_DRIVERS: dict[str, Driver] = {
    "claude": DRIVERS["claudeAgent"],
    "codex": DRIVERS["codex"],
    "grok": DRIVERS["grok"],
    "antigravity": DRIVERS["antigravity"],
}
DRIVER_ALIASES = ("claude", "codex", "grok", "antigravity", "pi", "opencode")


# --- time -------------------------------------------------------------------------------------------------------


def now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def fmt(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(s: Any) -> datetime | None:
    if not isinstance(s, str) or not s:
        return None
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return t if t.tzinfo else t.astimezone()  # a time with no zone is local
    except (ValueError, OverflowError, OSError):
        return None


DURATION = re.compile(r"^(\d+)([mhd])$")


def parse_until(s: str, start: datetime | None = None) -> datetime | None:
    """`24h`, `90m`, `2d`, or an ISO time. None when it is neither."""
    start = start or now()
    if m := DURATION.match(s.strip()):
        n, unit = int(m.group(1)), m.group(2)
        try:
            return start + timedelta(**{{"m": "minutes", "h": "hours", "d": "days"}[unit]: n})
        except (OverflowError, ValueError):
            return None
    return parse_time(s.strip())


def active(entry: Any, at: datetime | None = None) -> bool:
    """An entry with an `until` in the future, or with no `until` at all (no expiry)."""
    if not isinstance(entry, dict):
        return False
    if "until" not in entry or entry.get("until") in (None, ""):
        return True
    until = parse_time(entry.get("until"))
    return until is not None and until > (at or now())


# --- files ------------------------------------------------------------------------------------------------------


def here() -> Path:
    """The checkout the caller sits in; the scripts' own checkout when the caller sits in none."""
    cwd = Path.cwd()
    return cwd if aos_env.checkout_root(cwd) is not None else HERE


def setting(key: str, default: str, base: Path | None = None) -> str:
    return os.environ.get(key) or aos_env.config(base or here()).get(key) or default


def config_path(base: Path | None = None) -> Path | None:
    return aos_env.primary_file(base or here(), CONFIG_REL)


def local_path(base: Path | None = None) -> Path | None:
    return aos_env.primary_file(base or here(), LOCAL_REL)


def state_path(name: str, base: Path | None = None) -> Path:
    return aos_env.aos_dir(base or here()) / "models" / name


class Bad(Exception):
    """A file that does not parse, or whose schema this tool cannot read."""


def read_json(path: Path | None) -> dict | None:
    """The parsed file; None when it does not exist. Raises Bad when it does not parse or its schema is not read."""
    if path is None or not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        raise Bad(f"{path.name} does not parse: {type(e).__name__}") from None
    if not isinstance(data, dict):
        raise Bad(f"{path.name} is not a JSON object")
    s = data.get("schema")
    if not isinstance(s, int) or isinstance(s, bool):
        raise Bad(f"{path.name} has no schema number")
    if s > SCHEMA:
        raise Bad(f"{path.name} schema {s} is newer than this tool ({SCHEMA}): update pr-skills")
    if s < SCHEMA - 1:
        raise Bad(f"{path.name} schema {s} is too old for this tool ({SCHEMA})")
    return data


def read_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}


def locked_update(path: Path, change: Callable[[dict], dict | None], read: Callable[[Path], dict] = read_state) -> dict:
    """Under `<path>.lock`: read the file, apply `change`, write a temp file and rename it over the file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = read(path)
        new = change(data)
        data = data if new is None else new
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, sort_keys=False)
                fh.write("\n")
            os.replace(tmp, path)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise
    return data


def prune(working: dict, at: datetime | None = None) -> dict:
    """Drop expired entries from working.json."""
    for key in ("avoid", "approvals", "failed"):
        entries = working.get(key)
        entries = entries if isinstance(entries, list) else []
        working[key] = [e for e in entries if active(e, at) and e.get("until")]
    return working


# --- the catalog ------------------------------------------------------------------------------------------------


def merged_catalog(policy: dict | None, machine: dict | None) -> dict[str, dict[str, Any]]:
    """Shipped, then `config.json` `catalog`, then `config.local.json` `catalog`; a later layer wins per id."""
    out = {k: {**v, "layer": "shipped"} for k, v in CATALOG.items()}
    for layer, data in (("repo", policy), ("machine", machine)):
        cat = (data or {}).get("catalog")
        if isinstance(cat, dict):
            for k, v in cat.items():
                if isinstance(v, dict):
                    out[k] = {**out.get(k, {}), **v, "layer": layer}
    return out


def canonical(model: str, catalog: dict[str, dict[str, Any]]) -> str:
    if model in catalog:
        return model
    for k, v in catalog.items():
        if model in (v.get("aliases") or []):
            return k
    return model


def vendor(model: str, catalog: dict[str, dict[str, Any]]) -> str:
    return str(catalog.get(canonical(model, catalog), {}).get("vendor") or "")


def tier(model: str, catalog: dict[str, dict[str, Any]]) -> str:
    return str(catalog.get(canonical(model, catalog), {}).get("tier") or "")


# --- policy -----------------------------------------------------------------------------------------------------


def _roles(policy: dict | None) -> dict:
    roles = (policy or {}).get("roles")
    return roles if isinstance(roles, dict) else {}


def role_entry(policy: dict | None, role: str) -> dict:
    """A role's route: the route keys of the first entry with `models` (#145): the repo's role, (security-reader
    only) the repo's review-reader, the repo's "*", the built-in role, the built-in "*". An entry with only
    `compaction` or `requiredReads` is no entry for the route."""
    roles = _roles(policy)
    # A security read is a review read: with no entry of its own it takes review-reader's (models, differFrom), so a
    # repo that set its review readers apart keeps that for security reads (#113, decided on #122).
    chain = [roles.get(role), roles.get("review-reader") if role == "security-reader" else None, roles.get("*"),
             BUILTIN_ROLES.get(role), BUILTIN_ENTRY]  # fmt: skip
    entry = next(e for e in chain if isinstance(e, dict) and "models" in e)
    return {k: entry[k] for k in ROLE_KEYS if k in entry}


def reads_key(skill: str) -> str:
    """The key of a role skill's required reads: its role key, else the skill name (the setup skills)."""
    name = skill.split(":")[-1].strip().lstrip("/")
    return "review-reader" if name == "pr-review-subagent" else SKILL_ROLES.get(name, name)


def builtin_reads(key: str) -> list[str]:
    return list(BUILTIN_READS.get(key) or BUILTIN_READS["*"])


def required_reads(policy: dict | None, skill: str) -> list[tuple[str, str]]:
    """[(entry, source)] for a role skill (#145). The whole list of the repo's role entry, else the repo's "*",
    else the built-in role, else the built-in "*". `@builtin` stands for the built-in list at its place. A repeated
    entry is kept once, at its first place."""
    key = reads_key(skill)
    roles = _roles(policy)
    found: list[tuple[str, str]] = [(e, "built-in") for e in builtin_reads(key)]
    for k in (key, "*"):
        entry = roles.get(k)
        reads = entry.get("requiredReads") if isinstance(entry, dict) else None
        if isinstance(reads, list):
            found = []
            for r in reads:
                if r == "@builtin":
                    found += [(e, "built-in") for e in builtin_reads(key)]
                elif isinstance(r, str) and r:
                    found.append((r, f"config.json {k}"))
            break
    seen: set[str] = set()
    return [(e, src) for e, src in found if not (e in seen or seen.add(e))]


def role_hash(policy: dict | None, role: str) -> str:
    text = json.dumps(role_entry(policy, role), sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def tokens(value: Any) -> int | None:
    """`200000`, `200k`, `1M` or `1.5M` (or a whole number) as tokens; None when it is not one."""
    if isinstance(value, int) and not isinstance(value, bool):
        return value if value > 0 else None
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kKmM]?)\s*", value if isinstance(value, str) else "")
    if not m:
        return None
    n = int(float(m.group(1)) * {"": 1, "k": 1_000, "m": 1_000_000}[m.group(2).lower()])
    return n or None


def ktok(n: int) -> str:
    """Tokens as written in config.json: `150k`, `1M`, else the number."""
    return f"{n // 1_000_000}M" if n % 1_000_000 == 0 else f"{n // 1000}k" if n % 1000 == 0 else str(n)


def compaction(policy: dict | None, role: str, auto_default: bool | None = None) -> dict:
    """A role's merged compaction values (#115): {"compactAt": int, "compactMax": int, "autoCompact": bool}.

    Key by key: built-in "*", built-in role, the top-level `compaction` "*", `roles."*".compaction`, the top-level
    role, the role entry's `compaction` (#145). `auto_default` (the old `AOS_AUTO_COMPACT`, kept one release) takes
    the place of the built-in "*" autoCompact. A value that does not parse is skipped (`lint` reports it). A
    compactMax at or under compactAt is ignored: COMPACT_MAX_FACTOR x compactAt."""
    repo = (policy or {}).get("compaction")
    repo = repo if isinstance(repo, dict) else {}
    roles = _roles(policy)

    def entry_part(key: str):
        e = roles.get(key)
        return e.get("compaction") if isinstance(e, dict) else None

    builtin_star = dict(BUILTIN_COMPACTION["*"])
    if auto_default is not None:
        builtin_star["autoCompact"] = auto_default
    at = mx = None
    auto = False
    own = (repo.get(role), entry_part(role)) if role != "*" else (None, None)
    for layer in (builtin_star, BUILTIN_COMPACTION.get(role), repo.get("*"), entry_part("*"), *own):
        if not isinstance(layer, dict):
            continue
        at = tokens(layer["compactAt"]) or at if "compactAt" in layer else at
        mx = tokens(layer["compactMax"]) or mx if "compactMax" in layer else mx
        if isinstance(layer.get("autoCompact"), bool):
            auto = layer["autoCompact"]
    at = at or tokens(BUILTIN_COMPACTION["*"]["compactAt"])
    return {"compactAt": at, "compactMax": mx if mx and mx > at else int(at * COMPACT_MAX_FACTOR), "autoCompact": auto}


def _compaction_entry_errors(role: str, e: Any) -> list[str]:
    if not isinstance(e, dict):
        return [f"{role}: compaction entry is not an object"]
    errs = []
    for k, v in e.items():
        if k not in COMPACT_KEYS:
            errs.append(f"{role}: unknown compaction key {k} (known: {', '.join(COMPACT_KEYS)})")
        elif k == "autoCompact" and not isinstance(v, bool):
            errs.append(f"{role}: autoCompact must be true or false")
        elif k != "autoCompact" and tokens(v) is None:
            errs.append(f"{role}: {k} must be tokens: 150000, 150k or 1M")
    at, mx = tokens(e.get("compactAt")), tokens(e.get("compactMax"))
    if at and mx and mx <= at:
        errs.append(f"{role}: compactMax must be above compactAt")
    return errs


def compaction_errors(policy: dict) -> list[str]:
    """The compaction values' errors, top-level section and role entries, `<role>: <what>` each (`lint` refuses
    each)."""
    errs = []
    for role, e in _roles(policy).items():
        if isinstance(e, dict) and "compaction" in e:
            errs += _compaction_entry_errors(role, e["compaction"])
    sec = policy.get("compaction")
    if sec is None:
        return errs
    if not isinstance(sec, dict):
        return errs + ["compaction: not an object"]
    for role, e in sec.items():
        if role != "*" and role not in ROLES:
            errs.append(f"{role}: unknown role key in compaction (known: {', '.join(ROLES)})")
            continue
        errs += _compaction_entry_errors(role, e)
    return errs


def reads_errors(policy: dict) -> list[str]:
    """`requiredReads` errors in role entries (#145): a list of non-empty strings."""
    errs = []
    for role, e in _roles(policy).items():
        if not isinstance(e, dict) or "requiredReads" not in e:
            continue
        reads = e["requiredReads"]
        if not isinstance(reads, list) or not all(isinstance(r, str) and r.strip() for r in reads):
            errs.append(f"{role}: requiredReads must be a list of paths, `path#heading`, `@runbook` or `@builtin`")
    return errs


def is_agent_file(entry: str) -> bool:
    return entry.split("#", 1)[0].rsplit("/", 1)[-1] in AGENT_FILES


def lint_notes(policy: dict) -> list[str]:
    """Not errors: what a repo may want to change (`lint` prints each as `LINT|note|`)."""
    notes = []
    if isinstance(policy.get("compaction"), dict):
        notes.append("compaction: the top-level section still works; move it into the role entries once every "
                     "worktree runs v0.4.0 or later (#145)")  # fmt: skip
    for role, e in _roles(policy).items():
        reads = e.get("requiredReads") if isinstance(e, dict) else None
        for r in reads if isinstance(reads, list) else []:
            if isinstance(r, str) and is_agent_file(r):
                notes.append(f"{role}: requiredReads names {r}: the harness loads it in every session; leave it "
                             "out, and the files it imports")  # fmt: skip
    return notes


def window_errors(policy: dict | None, machine: dict | None = None) -> list[str]:
    """A compact point at or above the context window of a model the role can run (#115): `<role>: <what>` each.
    A catalog entry's `contextWindow` gives the window; a model with none is not checked."""
    cat = merged_catalog(policy, machine)
    top = [k for k, v in cat.items() if v.get("tier") == "top"]
    errs = []
    for role in ROLES:
        at = compaction(policy, role)["compactAt"]
        models = role_entry(policy, role).get("models") or []
        seen = []
        for m in models:
            if isinstance(m, str):
                seen += top if m == "@top" else [canonical(m, cat)]
        for m in dict.fromkeys(seen):
            window = tokens(cat.get(m, {}).get("contextWindow"))
            if window and at >= window:
                errs.append(f"{role}: compactAt {ktok(at)} is at or above the context window of {m} ({ktok(window)})")
    return errs


def tools(policy: dict | None) -> dict[str, dict[str, str]]:
    """The merged tools (#117): built-in, then the repo's `tools`; a repo `null` drops one. An entry that is not an
    object with a string `run` is skipped (`lint` reports it)."""
    out = {k: dict(v) for k, v in BUILTIN_TOOLS.items()}
    repo = (policy or {}).get("tools")
    for name, e in (repo if isinstance(repo, dict) else {}).items():
        if e is None:
            out.pop(name, None)
        elif isinstance(e, dict) and isinstance(e.get("run"), str) and e["run"].strip():
            out[name] = {"run": e["run"].strip(), "use": str(e.get("use") or "").strip()}
    return out


def nudges(policy: dict | None) -> dict[str, dict | None]:
    """The merged nudges (#148): {name: settings, or None when off}. A repo entry replaces the built-in one key by
    key (`reads` too); `null` or `"off": true` turns it off. A value of the wrong type is skipped (`lint` says so)."""
    repo = (policy or {}).get("nudges")
    repo = repo if isinstance(repo, dict) else {}
    out: dict[str, dict | None] = {}
    for name, base in BUILTIN_NUDGES.items():
        if name in repo and repo[name] is None:
            out[name] = None
            continue
        e = json.loads(json.dumps(base))
        mine = repo.get(name) if isinstance(repo.get(name), dict) else {}
        for k, v in mine.items():
            if k == "reads" and isinstance(v, dict):
                e["reads"].update({kk: vv for kk, vv in v.items() if kk in ("kinds", "shell")})
            elif k in NUDGE_KEYS and k != "reads" and not nudge_value_errors(name, k, v):
                e[k] = v
        out[name] = None if e.get("off") is True else e
    return out


def nudge_value_errors(name: str, k: str, v: Any) -> list[str]:
    if k == "off" and not isinstance(v, bool):
        return [f"nudges.{name}: off must be true or false"]
    if k in ("after", "gapMinutes") and (isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0):
        return [f"nudges.{name}: {k} must be a number, 0 or more"]
    if k == "text" and (not isinstance(v, str) or not v.strip()):
        return [f"nudges.{name}: text must be text"]
    return []


def nudges_errors(policy: dict) -> list[str]:
    sec = policy.get("nudges")
    if sec is None:
        return []
    if not isinstance(sec, dict):
        return ["nudges: not an object"]
    errs = []
    for name, e in sec.items():
        if name not in BUILTIN_NUDGES:
            errs.append(f"nudges: unknown nudge {name} (known: {', '.join(BUILTIN_NUDGES)})")
            continue
        if e is None:
            continue
        if not isinstance(e, dict):
            errs.append(f"nudges.{name}: not an object or null")
            continue
        for k, v in e.items():
            if k not in NUDGE_KEYS:
                errs.append(f"nudges.{name}: unknown key {k} (known: {', '.join(NUDGE_KEYS)})")
            elif k == "reads":
                if not isinstance(v, dict):
                    errs.append(f"nudges.{name}: reads must be an object")
                    continue
                kinds = v.get("kinds", [])
                if not isinstance(kinds, list) or not all(x in CALL_KINDS for x in kinds):
                    errs.append(f"nudges.{name}: reads.kinds must name kinds from {', '.join(CALL_KINDS)}")
                if "shell" in v:
                    try:
                        re.compile(v["shell"])
                    except (re.error, TypeError) as exc:
                        errs.append(f"nudges.{name}: reads.shell is not a regex: {exc}")
            else:
                errs += nudge_value_errors(name, k, v)
    return errs


def tools_errors(policy: dict) -> list[str]:
    """The `tools` section's errors, `<tool>: <what>` each (`lint` refuses each)."""
    sec = policy.get("tools")
    if sec is None:
        return []
    if not isinstance(sec, dict):
        return ["tools: not an object"]
    errs = []
    for name, e in sec.items():
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", str(name)):
            errs.append(f"{name}: a tool name is lower case letters, digits and dashes")
        if e is None:
            continue
        if not isinstance(e, dict):
            errs.append(f"{name}: a tool is an object, or null to turn a built-in one off")
            continue
        errs += [f"{name}: unknown tool key {k} (known: {', '.join(TOOL_KEYS)})" for k in e if k not in TOOL_KEYS]
        if not isinstance(e.get("run"), str) or not e["run"].strip():
            errs.append(f"{name}: run must be a command")
        if not isinstance(e.get("use"), str) or not e["use"].strip() or "|" in e.get("use", "") or "\n" in e["use"]:
            errs.append(f"{name}: use must be one line with no `|`")
    return errs


def missing_tools(policy: dict | None, base: Path) -> list[str]:
    """The repo's tools whose `run` names a file that does not exist in the checkout `base` (`check`, #117). The
    built-in ones ship beside this script."""
    root = aos_env.checkout_root(base) or base
    repo = (policy or {}).get("tools")
    mine = set(repo) if isinstance(repo, dict) else set()
    out = []
    for name, e in tools(policy).items():
        if name not in mine:
            continue
        first = e["run"].split()[0]
        if not (root / first).exists():
            out.append(f"{name}: no file {first}")
    return out


def shape_errors(policy: dict) -> list[str]:
    """The errors that make a `config.json` broken: a shape no tool can read. A new optional field, an unknown role
    key, or `need: all` on a seat is not one: `pick` notes those (and `lint` refuses them)."""
    errs = []
    roles = policy.get("roles", {})
    if not isinstance(roles, dict):
        return ["roles: not an object"]
    for role, e in roles.items():
        models = e.get("models") if isinstance(e, dict) else None
        if not isinstance(models, list) or not all(isinstance(m, str) for m in models):
            errs.append(f"{role}: models must be a list of model ids")
    return errs


# `seatHook` (#149): which copy of the seat hook runs; aos-seat-hook.py reads it, /pr-setup-machine keeps it.
MACHINE_KEYS = ("schema", "discoveredAt", "roleHashes", "instances", "options", "harnessModels", "catalog",
                "approvals", "skills", "seatHook")  # fmt: skip


def machine_shape_errors(machine: dict) -> list[str]:
    """The errors that make a `config.local.json` broken: a shape `pick` cannot read. `pick` then gives
    `PICK|self`, and `check` says `broken`."""
    errs = []
    for key, kind in (("instances", dict), ("options", dict), ("harnessModels", dict), ("catalog", dict),
                      ("roleHashes", dict), ("approvals", list)):  # fmt: skip
        if key in machine and not isinstance(machine[key], kind):
            errs.append(f"{key}: not a JSON {'object' if kind is dict else 'array'}")
    for i, inst in (machine.get("instances") if isinstance(machine.get("instances"), dict) else {}).items():
        if not isinstance(inst, dict):
            errs.append(f"instances.{i}: not an object")
            continue
        models = inst.get("models", [])
        if not isinstance(models, list) or not all(isinstance(m, str) for m in models):
            errs.append(f"instances.{i}.models: not a list of model ids")
        if not isinstance(inst.get("unusable", {}), dict):
            errs.append(f"instances.{i}.unusable: not an object")
    for k, v in (machine.get("options") if isinstance(machine.get("options"), dict) else {}).items():
        if not isinstance(v, dict):
            errs.append(f"options.{k}: not an object")
    for h, entries in (machine.get("harnessModels") if isinstance(machine.get("harnessModels"), dict) else {}).items():
        if not isinstance(entries, list) or not all(isinstance(e, dict) and isinstance(e.get("model"), str)
                                                    for e in entries):  # fmt: skip
            errs.append(f"harnessModels.{h}: not a list of entries with a model")
    return errs


def unusable_errors(machine: dict) -> list[str]:
    """`unusable` entries with a class outside CLASSES."""
    errs = []
    for i, inst in (machine.get("instances") or {}).items():
        for m, u in (inst.get("unusable") or {}).items():
            if not isinstance(u, dict) or u.get("class") not in CLASSES:
                errs.append(f"instances.{i}.unusable.{m}: class must be one of {', '.join(CLASSES)}")
    for h, entries in (machine.get("harnessModels") or {}).items():
        for e in entries:
            u = e.get("unusable")
            if u is not None and (not isinstance(u, dict) or u.get("class") not in CLASSES):
                errs.append(f"harnessModels.{h}.{e.get('model')}.unusable: class must be one of {', '.join(CLASSES)}")
    return errs


def lint_policy(policy: dict) -> list[str]:
    """Every error in a `config.json` draft (`/pr-setup` refuses each): `<role>: <what>` each."""
    errs = []
    if not isinstance(policy.get("allowProxy", False), bool):
        errs.append("allowProxy: not true or false")
    roles = policy.get("roles", {})
    if not isinstance(roles, dict):
        return errs + ["roles: not an object"]
    for role, e in roles.items():
        if role != "*" and role not in ROLES:
            errs.append(f"{role}: unknown role key (known: {', '.join(ROLES)})")
            continue
        if not isinstance(e, dict):
            errs.append(f"{role}: not an object")
            continue
        for k in e:
            if k not in ROLE_KEYS + READ_KEYS:
                errs.append(f"{role}: unknown key {k}")
        if not any(k in e for k in ROLE_KEYS):
            continue  # only `compaction` or `requiredReads`: the route comes from the next entry (#145)
        models = e.get("models")
        if not isinstance(models, list) or not models or not all(isinstance(m, str) and m for m in models):
            errs.append(f"{role}: models must be a list of model ids")
        if e.get("need", "first") not in NEEDS:
            errs.append(f"{role}: need must be first or all")
        if e.get("need") == "all" and ROLES.get(role, ("seat",))[0] == "seat":
            errs.append(f"{role}: need all is for read roles only; this role is a seat")
        if e.get("effort", "medium") not in EFFORTS:
            errs.append(f"{role}: effort must be one of {', '.join(EFFORTS)}")
        via = e.get("via", [])
        if not isinstance(via, list) or not all(isinstance(v, str) for v in via):
            errs.append(f"{role}: via must be a list of names")
        diff = e.get("differFrom")
        if diff is not None and diff not in ROLES:
            errs.append(f"{role}: differFrom names no role key")
    errs += compaction_errors(policy) + reads_errors(policy) + tools_errors(policy) + nudges_errors(policy)
    if not any(e.startswith("compaction:") for e in errs):
        errs += window_errors(policy)
    return errs


# --- the context: what pick reads -------------------------------------------------------------------------------


@dataclass
class Ctx:
    harness: str
    t3: bool
    policy: dict | None  # config.json, parsed; None when missing or broken
    policy_problem: str  # "" or why the built-in policy is used
    machine: dict | None
    machine_problem: str
    working: dict
    filled: dict
    self_model: str = ""
    at: datetime = field(default_factory=now)
    base: Path = field(default_factory=here)

    @property
    def catalog(self) -> dict[str, dict[str, Any]]:
        return merged_catalog(self.policy, self.machine)

    @property
    def allow_proxy(self) -> bool:
        return (self.policy or {}).get("allowProxy") is True


def self_model_from_env() -> str:
    """The caller's own model, from its signature `<id>[<role>|<model>:<effort>]@<machine>` in `AOS_AGENT`.

    `pick` is a read: under T3, with neither `AOS_AGENT` nor `AOS_SKILL` set, it comes from this session's
    identity record (aos_seats.fill_identity, #103)."""
    import aos_seats  # here, not at the top: only `pick` needs it

    env = dict(os.environ)
    aos_seats.fill_identity(env)
    agent = env.get("AOS_AGENT", "")
    m = re.search(r"\[[^|\]]+\|([^:\]]+)(?::[^\]]*)?\]", agent)
    return m.group(1) if m else ""


def load(base: Path | None = None) -> Ctx:
    base = base or here()
    policy = machine = None
    pp = mp = ""
    try:
        policy = read_json(config_path(base))
        if policy is not None and (errs := shape_errors(policy)):
            policy, pp = None, f"config.json: {errs[0]}"
    except Bad as e:
        pp = str(e)
    try:
        machine = read_json(local_path(base))
        if machine is not None and (errs := machine_shape_errors(machine)):
            machine, mp = None, f"config.local.json: {errs[0]}"
    except Bad as e:
        mp = str(e)
    working = prune(read_state(state_path("working.json", base)))
    filled = read_state(state_path("filled.json", base))
    return Ctx(
        harness=aos_runtime.harness(),
        t3=aos_runtime.t3_on(),
        policy=policy,
        policy_problem=pp,
        machine=machine,
        machine_problem=mp,
        working=working,
        filled=filled,
        self_model=self_model_from_env(),
        base=base,
    )


# --- routes -----------------------------------------------------------------------------------------------------


@dataclass
class Route:
    kind: str  # "t3" or "harness"
    where: str  # T3 instance id, or harness name
    model: str
    tag: str  # native or proxy
    driver: Driver | None
    entry: dict = field(default_factory=dict)  # the harnessModels entry, for a harness route


def _instances(ctx: Ctx) -> dict[str, dict]:
    inst = (ctx.machine or {}).get("instances")
    return {k: v for k, v in inst.items() if isinstance(v, dict)} if isinstance(inst, dict) else {}


def _harness_models(ctx: Ctx, harness: str) -> list[dict]:
    hm = (ctx.machine or {}).get("harnessModels")
    entries = hm.get(harness) if isinstance(hm, dict) else None
    return (
        [e for e in entries if isinstance(e, dict) and isinstance(e.get("model"), str)]
        if isinstance(entries, list)
        else []
    )


def has_harness(ctx: Ctx, harness: str) -> bool:
    hm = (ctx.machine or {}).get("harnessModels")
    return isinstance(hm, dict) and isinstance(hm.get(harness), list)


def driver_of(inst: dict) -> Driver | None:
    return DRIVERS.get(str(inst.get("driver") or ""))


def names_instance(name: str, inst_id: str, inst: dict) -> bool:
    """A name in config matches an instance id first, then a driver alias."""
    d = driver_of(inst)
    return name == inst_id or (d is not None and d.alias == name) or name == inst.get("driver")


def route_tag(model: str, driver: Driver | None, marked: str, catalog: dict) -> str:
    """native: the driver's home vendor sells the model, or it is a multi-vendor harness. proxy: marked so, or an
    unlisted driver, or another vendor's model on a single-vendor driver. A model with no known vendor is native."""
    if marked == "proxy":
        return "proxy"
    v = vendor(model, catalog)
    if driver is None:
        return "native" if not v else "proxy"
    if driver.multi or not v or v == driver.vendor:
        return "native"
    return "proxy"


def own_instance(ctx: Ctx) -> str:
    """The caller's own T3 instance: the first whose id or driver alias is the harness."""
    return next((i for i, inst in _instances(ctx).items() if names_instance(ctx.harness, i, inst)), "")


def avoided(ctx: Ctx, where: str, inst: dict | None) -> dict | None:
    for a in ctx.working.get("avoid") or []:
        h = str(a.get("harness") or "")
        if active(a, ctx.at) and (h == where or (inst is not None and names_instance(h, where, inst))):
            return a
    return None


def failed(ctx: Ctx, where: str, model: str) -> dict | None:
    cat = ctx.catalog
    for f in ctx.working.get("failed") or []:
        if active(f, ctx.at) and f.get("instance") == where and canonical(str(f.get("model")), cat) == model:
            return f
    return None


def unusable_of(ctx: Ctx, mapping: Any, model: str) -> dict | None:
    if not isinstance(mapping, dict):
        return None
    cat = ctx.catalog
    for k, v in mapping.items():
        if canonical(k, cat) == model and active(v, ctx.at):
            return v
    return None


def routes(ctx: Ctx, model: str, via: list[str], trace: list[str] | None = None) -> list[Route]:
    """Every usable route to `model` here, in order: `via` first, then the caller's own instance, then the rest."""
    cat = ctx.catalog
    model = canonical(model, cat)
    found: list[Route] = []

    def drop(where: str, why: str) -> None:
        if trace is not None:
            trace.append(f"EXPLAIN|dropped|{model}|{where}|{why}")

    if ctx.t3:
        for inst_id, inst in _instances(ctx).items():
            models = [canonical(m, cat) for m in inst.get("models") or [] if isinstance(m, str)]
            if model not in models:
                continue
            d = driver_of(inst)
            tag = route_tag(model, d, str(inst.get("tag") or ""), cat)
            if inst.get("enabled") is False:
                drop(inst_id, "instance disabled")
            elif tag == "proxy" and not ctx.allow_proxy:
                drop(inst_id, "proxy route; allowProxy is false")
            elif a := avoided(ctx, inst_id, inst):
                drop(inst_id, f"avoided until {a.get('until')}")
            elif u := unusable_of(ctx, inst.get("unusable"), model):
                drop(inst_id, f"unusable {u.get('class', '?')} until {u.get('until') or 'never'}")
            elif f := failed(ctx, inst_id, model):
                drop(inst_id, f"failed {f.get('class', '?')} until {f.get('until')}")
            else:
                found.append(Route("t3", inst_id, model, tag, d))
        own = own_instance(ctx)
        insts = _instances(ctx)

        def rank(r: Route) -> tuple[int, int]:
            for n, name in enumerate(via):
                if names_instance(name, r.where, insts[r.where]):
                    return (0, n)
            return (1, 0) if r.where == own else (2, 0)

        found.sort(key=rank)  # stable: file order inside a rank
    else:
        h = ctx.harness
        d = HARNESS_DRIVERS.get(h)
        for e in _harness_models(ctx, h):
            if canonical(e["model"], cat) != model:
                continue
            tag = route_tag(model, d, "", cat)
            if tag == "proxy" and not ctx.allow_proxy:
                drop(h, "proxy route; allowProxy is false")
            elif a := avoided(ctx, h, None):
                drop(h, f"avoided until {a.get('until')}")
            elif (u := e.get("unusable")) and active(u, ctx.at):
                drop(h, f"unusable {u.get('class', '?')} until {u.get('until') or 'never'}")
            elif f := failed(ctx, h, model):
                drop(h, f"failed {f.get('class', '?')} until {f.get('until')}")
            else:
                found.append(Route("harness", h, model, tag, d, e))
    return found


def reachable(ctx: Ctx) -> list[str]:
    """Every model with a usable route here (canonical ids, first seen first)."""
    cat = ctx.catalog
    seen: list[str] = []
    if ctx.t3:
        listed = [m for inst in _instances(ctx).values() for m in inst.get("models") or [] if isinstance(m, str)]
    else:
        listed = [e["model"] for e in _harness_models(ctx, ctx.harness)]
    for m in listed:
        c = canonical(m, cat)
        if c not in seen and routes(ctx, c, []):
            seen.append(c)
    return seen


def listed_anywhere(ctx: Ctx, model: str) -> bool:
    """Discovery found the model on an instance or in a harness's models here."""
    cat = ctx.catalog
    model = canonical(model, cat)
    insts = _instances(ctx).values()
    if any(canonical(m, cat) == model for inst in insts for m in inst.get("models") or [] if isinstance(m, str)):
        return True
    hm = (ctx.machine or {}).get("harnessModels")
    for entries in hm.values() if isinstance(hm, dict) else []:
        for e in entries if isinstance(entries, list) else []:
            if isinstance(e, dict) and canonical(str(e.get("model")), cat) == model:
                return True
    return False


# --- pick -------------------------------------------------------------------------------------------------------


def nearest_effort(wanted: str, accepted: list[str]) -> str:
    """The accepted effort nearest the wanted one; a tie goes to the higher."""
    if not accepted or wanted in accepted:
        return wanted
    order = {e: i for i, e in enumerate(EFFORTS)}
    w = order.get(wanted, order["medium"])
    known = [a for a in accepted if a in order] or accepted
    return min(known, key=lambda a: (abs(order.get(a, w) - w), -order.get(a, w)))


def harness_line(role: str, kind: str, model: str, effort: str, entry: dict, notes: list[str]) -> str:
    raw = entry.get("efforts", [])
    if not isinstance(raw, list) or not all(isinstance(e, str) for e in raw):
        notes.append(f"NOTE|{role}: harnessModels {model} efforts is not a list of efforts; ignored")
        raw = []
    used = nearest_effort(effort, raw)
    if used != effort:
        notes.append(f"NOTE|{role}: effort {effort} → {used} on {model}")
    slug = entry.get("slug", model)
    if not isinstance(slug, str) or not slug:
        notes.append(f"NOTE|{role}: harnessModels {model} slug is not text; used the model id")
        slug = model
    slug = slug.replace("{effort}", used)
    return f"PICK|harness|kind={kind}|model={model}|effort={used}|slug={slug}"


def t3_options(ctx: Ctx, r: Route) -> dict:
    """The machine file's T3 options for this route; `{"effort": "{effort}"}` when it sets none."""
    opts = (ctx.machine or {}).get("options")
    opts = opts if isinstance(opts, dict) else {}
    o = opts.get(f"{r.where}/{r.model}")
    if not isinstance(o, dict):
        o = next((v for k, v in opts.items() if k.split("/", 1)[0] == r.where and canonical(k.split("/", 1)[-1],
                  ctx.catalog) == r.model and isinstance(v, dict)), {"effort": "{effort}"})  # fmt: skip
    return o


def t3_line(ctx: Ctx, kind: str, r: Route, effort: str) -> str:
    o = t3_options(ctx, r)

    def val(v: Any) -> str:
        if isinstance(v, bool):
            return "true" if v else "false"
        return str(v).replace("{effort}", effort)

    fields = "".join(f"|opt.{k}={val(v)}" for k, v in o.items())
    return f"PICK|t3|kind={kind}|instance={r.where}|model={r.model}{fields}"


def route_line(ctx: Ctx, role: str, kind: str, r: Route, effort: str, notes: list[str]) -> str:
    """A seat under T3 always gets PICK|t3. A read on the caller's own T3 instance gets PICK|harness when the model
    can run there natively: the caller's own model, or one in `harnessModels` for its harness whose T3 options hold
    only `effort` (#144). The line names where the model runs; the runtime picks the tool."""
    if r.kind == "harness":
        return harness_line(role, kind, r.model, effort, r.entry, notes)
    if kind == "read" and r.where and r.where == own_instance(ctx):
        own = canonical(ctx.self_model, ctx.catalog) if ctx.self_model else ""
        entry = next((e for e in _harness_models(ctx, ctx.harness) if canonical(e["model"], ctx.catalog) == r.model),
                     None)  # fmt: skip
        if (own and r.model == own) or (entry is not None and set(t3_options(ctx, r)) <= {"effort"}):
            return harness_line(role, kind, r.model, effort, entry or {}, notes)
    return t3_line(ctx, kind, r, effort)


def approvals(ctx: Ctx, role: str) -> list[dict]:
    """The owner's approvals for this role that still stand: not expired, and the role's entry unchanged."""
    h = role_hash(ctx.policy, role)
    out = []
    for a in [*((ctx.machine or {}).get("approvals") or []), *(ctx.working.get("approvals") or [])]:
        if isinstance(a, dict) and a.get("role") == role and a.get("roleHash") == h and active(a, ctx.at):
            out.append(a)
    return out


def expand(ctx: Ctx, models: list[str]) -> list[str]:
    """`@top`: the catalog's top-tier models that the seat's own harness can run."""
    cat = ctx.catalog
    out: list[str] = []
    for m in models:
        if m != "@top":
            c = canonical(m, cat)
            out += [] if c in out else [c]
            continue
        if ctx.t3:
            insts = _instances(ctx)
            own = own_instance(ctx)
            pool = insts[own].get("models") or [] if own else [x for i in insts.values() for x in i.get("models") or []]
        else:
            pool = [e["model"] for e in _harness_models(ctx, ctx.harness)]
        for x in pool:
            c = canonical(x, cat) if isinstance(x, str) else ""
            if c and tier(c, cat) == "top" and c not in out:
                out.append(c)
    return out


def candidates(ctx: Ctx, wanted: str, skip: list[str]) -> str:
    cat = ctx.catalog
    want = tier(wanted, cat)
    rank = {t: i for i, t in enumerate(TIERS)}
    pool = [m for m in reachable(ctx) if m not in skip]
    pool.sort(key=lambda m: (tier(m, cat) != want, rank.get(tier(m, cat), 9), m))
    return ",".join(pool[:4]) or "none"


@dataclass
class Picked:
    lines: list[str]
    first: Route | None = None
    self_pick: bool = False
    fallback: bool = False  # need first took a later model, or PICK|self for a reason (#125: not a deviation)
    effort: str = ""
    models: list = field(default_factory=list)  # the models the lines are for, in order (need all: each line's)


def home_top(ctx: Ctx) -> list[str]:
    """With no machine file: the catalog's top-tier models of the detected harness's home vendor, the own model first.
    Empty when the harness is unknown or its vendor has no top-tier model in the catalog."""
    d = HARNESS_DRIVERS.get(ctx.harness)
    if d is None or not d.vendor:
        return []
    out = [m for m, e in ctx.catalog.items() if e.get("vendor") == d.vendor and e.get("tier") == "top"]
    own = canonical(ctx.self_model, ctx.catalog) if ctx.self_model else ""
    return sorted(out, key=lambda m: m != own)


def home_pick(ctx: Ctx, role: str, kind: str, effort: str, models: list[str], notes: list[str], why: str) -> Picked:
    """`@top` on a need-all read with no machine file (#91): the own model is PICK|self, each other one PICK|harness with its plain id as
    the slug. Only reads come here, so a seat under T3 never gets PICK|harness. `pick` cannot tell a delegated child,
    so this holds in one too."""
    if why:
        notes.append(f"NOTE|{role}: {why}; @top from the catalog for {ctx.harness}")
    own = canonical(ctx.self_model, ctx.catalog) if ctx.self_model else ""
    out = [f"PICK|self|kind={kind}|effort={effort}" if m == own else harness_line(role, kind, m, effort, {}, notes)
           for m in models]  # fmt: skip
    return Picked(out + notes, self_pick=bool(own) and models[0] == own)


def pick(ctx: Ctx, role: str, pr: str | None = None, trace: list[str] | None = None) -> Picked:
    notes: list[str] = []
    out: list[str] = []
    t = trace if trace is not None else None
    kind = ROLES.get(role, ("seat", ""))[0]
    if role not in ROLES:
        notes.append(f"NOTE|{role}: unknown role key; built-in policy")
        entry = dict(BUILTIN_ENTRY)
    else:
        entry = role_entry(ctx.policy, role)
    if ctx.policy_problem:
        notes.append(f"NOTE|{role}: {ctx.policy_problem}; built-in policy")
    effort = entry.get("effort", "medium")
    if not isinstance(effort, str) or effort not in EFFORTS:
        notes.append(f"NOTE|{role}: effort {effort!r} is not one of {', '.join(EFFORTS)}; used medium")
        effort = "medium"
    for key in ("via",):
        if key in entry and (not isinstance(entry[key], list) or not all(isinstance(v, str) for v in entry[key])):
            notes.append(f"NOTE|{role}: {key} is not a list of names; ignored")
            entry = {k: v for k, v in entry.items() if k != key}
    if "differFrom" in entry and entry["differFrom"] not in ROLES:
        notes.append(f"NOTE|{role}: differFrom {entry['differFrom']!r} names no role key; ignored")
        entry = {k: v for k, v in entry.items() if k != "differFrom"}
    need = entry.get("need", "first")
    if need not in NEEDS:
        notes.append(f"NOTE|{role}: unknown need {need!r}; used first")
        need = "first"
    if need == "all" and kind == "seat":
        notes.append(f"NOTE|{role}: need all is for reads; used first")
        need = "first"
    if t is not None:
        src = (
            "config.json"
            if ctx.policy is not None and role in ((ctx.policy or {}).get("roles") or {})
            else ("config.json *" if ctx.policy is not None and "*" in (ctx.policy.get("roles") or {}) else "built-in")
        )
        t.append(
            f"EXPLAIN|role={role}|kind={kind}|policy={src}|models={','.join(entry.get('models') or [])}"
            f"|need={need}|effort={effort}|via={','.join(entry.get('via') or []) or '-'}"
            f"|differFrom={entry.get('differFrom') or '-'}|allowProxy={'true' if ctx.allow_proxy else 'false'}"
        )
        t.append(f"EXPLAIN|runtime|harness={ctx.harness}|t3={'yes' if ctx.t3 else 'no'}"
                 f"|own-instance={own_instance(ctx) or '-'}|own-model={ctx.self_model or '-'}")  # fmt: skip
        for a in ctx.working.get("avoid") or []:
            t.append(f"EXPLAIN|avoid|{a.get('harness')}|until={a.get('until')}")

    def self_pick(why: str) -> Picked:
        if why:
            notes.append(f"NOTE|{role}: {why}; PICK|self")
        own = canonical(ctx.self_model, ctx.catalog) if ctx.self_model else ""
        return Picked([f"PICK|self|kind={kind}|effort={effort}", *notes], self_pick=True, fallback=bool(why),
                      effort=effort, models=[own or "self"])  # fmt: skip

    if ctx.machine is None:
        if ctx.machine_problem:
            return self_pick(ctx.machine_problem)
        why = "no config.local.json on this machine (run /pr-setup-machine)" if ctx.policy is not None else ""
        # Only a need-all read fans out over @top. A need-first read keeps the session's own model (cost, cache).
        listed = entry.get("models")
        only_top = isinstance(listed, list) and bool(listed) and all(m == "@top" for m in listed)
        home = home_top(ctx) if kind == "read" and need == "all" and only_top else []
        if not home:
            return self_pick(why)
        got = home_pick(ctx, role, kind, effort, home, notes, why)
        got.effort, got.models = effort, list(home)
        return got
    if not ctx.t3 and not has_harness(ctx, ctx.harness):
        return self_pick(f"config.local.json has no harnessModels for {ctx.harness}")
    if ctx.t3 and not _instances(ctx):
        return self_pick("config.local.json has no T3 instances")
    raw = [m for m in entry.get("models") or [] if isinstance(m, str)]
    models = expand(ctx, raw)
    if not models:
        return self_pick("no top-tier model on this harness in any catalog" if "@top" in raw else "no models")
    via = [v for v in entry.get("via") or [] if isinstance(v, str)]
    found = {m: routes(ctx, m, via, t) for m in models}
    if t is not None:
        for m, rs in found.items():
            for r in rs:
                t.append(f"EXPLAIN|route|{m}|{r.kind}:{r.where}|tag={r.tag}")
    oks = approvals(ctx, role)
    if t is not None:
        for a in oks:
            t.append(
                f"EXPLAIN|approval|wanted={a.get('wanted')}|use={a.get('use')}|until={a.get('until') or 'machine'}"
            )

    def approved(wanted: str) -> tuple[Route, dict] | None:
        for a in oks:
            if canonical(str(a.get("wanted")), ctx.catalog) == wanted:
                rs = routes(ctx, str(a.get("use")), via)
                if rs:
                    return rs[0], a
        return None

    first: Route | None = None
    fallback = False
    used: list[str] = []
    if need == "first":
        with_route = [m for m in models if found[m]]
        diff = entry.get("differFrom")
        if diff and pr and len(with_route) > 1:
            rec = ctx.filled.get(f"{pr}/{diff}") if isinstance(ctx.filled, dict) else None
            rv = rec.get("vendor") if isinstance(rec, dict) else ""
            if rv:
                other = [m for m in with_route if vendor(m, ctx.catalog) and vendor(m, ctx.catalog) != rv]
                if other:
                    with_route = other + [m for m in with_route if m not in other]
                    if t is not None:
                        t.append(f"EXPLAIN|differFrom|{diff} on PR {pr} was {rv}|prefer {other[0]}")
        if with_route:
            first = found[with_route[0]][0]
            out.append(route_line(ctx, role, kind, first, effort, notes))
            fallback = with_route[0] != models[0] and not (diff and pr)
        else:
            for m in models:
                if got := approved(m):
                    first, a = got
                    out.append(route_line(ctx, role, kind, first, effort, notes))
                    fallback = True
                    notes.append(f"NOTE|{role}: {m} → {first.model} (approved {a.get('at')})")
                    break
            else:
                out.append(f"GAP|{role}|wanted={models[0]}|candidates={candidates(ctx, models[0], models)}|ask=owner")
    else:
        for m in models:
            if found[m]:
                r = found[m][0]
            elif got := approved(m):
                r, a = got
                notes.append(f"NOTE|{role}: {m} → {r.model} (approved {a.get('at')})")
            else:
                out.append(f"GAP|{role}|wanted={m}|candidates={candidates(ctx, m, models)}|ask=owner")
                continue
            first = first or r
            used.append(r.model)
            out.append(route_line(ctx, role, kind, r, effort, notes))
    if need == "first" and first is not None:
        used = [first.model]
    return Picked(out + notes, first, fallback=fallback, effort=effort, models=used)


def record_fill(ctx: Ctx, role: str, pr: str, picked: Picked) -> None:
    r = picked.first
    rec = {"route": "self", "model": "", "vendor": "", "at": fmt(ctx.at)}
    if r is not None:
        rec = {"route": f"{r.kind}:{r.where}", "model": r.model, "vendor": vendor(r.model, ctx.catalog),
               "at": fmt(ctx.at)}  # fmt: skip

    def change(d: dict) -> None:
        d[f"{pr}/{role}"] = rec

    locked_update(state_path("filled.json", ctx.base), change)


# --- check ------------------------------------------------------------------------------------------------------

# Roles whose session never stops at a setup state: the setup skills fix it, and a review read is always started by
# a seat (its loader line has no `--launched-by`).
NEVER_STOP = ("pr-setup", "pr-setup-machine", "pr-review-subagent")
STATE_ORDER = ("missing-machine", "broken", "missing-policy", "policy-changed", "stale", "degraded", "unknown-model",
               "compaction", "tools", "reads")  # fmt: skip
STOP_STATES = ("missing-machine", "broken")


def _version(tag: str) -> tuple[int, ...] | None:
    m = re.fullmatch(r"v(\d+)\.(\d+)\.(\d+)", tag or "")
    return tuple(int(x) for x in m.groups()) if m else None


def lock_tag(base: Path) -> str:
    try:
        text = aos_env.lock_file(base).read_text(encoding="utf-8")
    except OSError:
        return ""
    m = re.search(r"^tag (\S+)$", text, re.M)
    return m.group(1) if m else ""


def check(base: Path | None = None, migrate_refused: str = "") -> list[tuple[str, str]]:
    """[(state, detail)], one per true state, stop states first; [("ok", "")] when none is true."""
    base = base or here()
    found: dict[str, str] = {}
    cp, lp = config_path(base), local_path(base)
    policy = machine = None
    broken = []
    try:
        policy = read_json(cp)
        if policy is not None and (errs := shape_errors(policy)):
            broken.append(f"config.json: {errs[0]}")
            policy = None
    except Bad as e:
        broken.append(str(e))
    try:
        machine = read_json(lp)
        if machine is not None and (errs := machine_shape_errors(machine)):
            broken.append(f"config.local.json: {errs[0]}")
            machine = None
    except Bad as e:
        broken.append(str(e))
    if migrate_refused:
        broken.append(f"machine migration refused: {migrate_refused}")
    has_policy = cp is not None and cp.is_file()
    has_machine = lp is not None and lp.is_file()
    if has_policy and not has_machine:
        found["missing-machine"] = "run /pr-setup-machine"
    if broken:
        found["broken"] = "; ".join(broken)
    if not has_policy:
        found["missing-policy"] = "run /pr-setup to set models for this repo"
    if machine is not None:
        hashes = machine.get("roleHashes") if isinstance(machine.get("roleHashes"), dict) else {}
        changed = [r for r in ROLES if r in hashes and hashes[r] != role_hash(policy, r)]
        if has_policy and policy is not None and not hashes:
            changed = list(ROLES)
        if changed and (policy is not None or not has_policy):
            found["policy-changed"] = f"roles={','.join(changed)}: run /pr-setup-machine"
        stale = []
        days = setting("AOS_MACHINE_STALE_DAYS", "14", base)
        at = parse_time(machine.get("discoveredAt"))
        try:
            limit = timedelta(days=float(days))
        except (ValueError, OverflowError):
            limit, days = timedelta(days=14), "14"
        if at is None or now() - at > limit:
            stale.append("discovery older than " + days + " days" if at else "no discoveredAt")
        if machine.get("schema") != SCHEMA:
            stale.append(f"schema {machine.get('schema')}")
        if new := sorted(k for k in machine if k not in MACHINE_KEYS):
            stale.append(f"unknown field {','.join(new)}")
        tag, mine = _version(lock_tag(base)), _version(str(machine.get("skills") or ""))
        if tag and mine and tag > mine:
            stale.append(f"pr-skills {lock_tag(base)} is newer than the file ({machine.get('skills')})")
        if stale:
            found["stale"] = "; ".join(stale) + ": run /pr-setup-machine"
        working = prune(read_state(state_path("working.json", base)))
        bad = [f"{f.get('instance')}/{f.get('model')} {f.get('class')} until {f.get('until')}"
               for f in working.get("failed") or []]  # fmt: skip
        insts = machine.get("instances") if isinstance(machine.get("instances"), dict) else {}
        cat = merged_catalog(policy, machine)
        top = {k for k, v in cat.items() if v.get("tier") == "top"}
        wanted: set[str] = set()
        for r in ROLES:
            for m in role_entry(policy, r).get("models") or []:
                if isinstance(m, str):
                    wanted |= top if m == "@top" else {canonical(m, cat)}
        for i, inst in insts.items():
            models = {canonical(m, cat) for m in inst.get("models") or [] if isinstance(m, str)}
            if inst.get("enabled") is False and models & wanted:
                bad.append(f"{i} disabled")
        if bad:
            found["degraded"] = "; ".join(bad[:3]) + (f" (+{len(bad) - 3})" if len(bad) > 3 else "")
    if policy is not None:
        cat = merged_catalog(policy, machine)
        ctx = Ctx("", False, policy, "", machine, "", {}, {}, base=base)
        unknown = sorted({m for r in (policy.get("roles") or {}).values() if isinstance(r, dict)
                          for m in r.get("models") or [] if isinstance(m, str) and m != "@top"
                          and canonical(m, cat) not in cat and not listed_anywhere(ctx, m)})  # fmt: skip
        if unknown:
            found["unknown-model"] = ",".join(unknown) + ": add it to a catalog layer"
        # #115: a compaction value that does not parse, or a compact point at or above a model's context window.
        if bad := compaction_errors(policy) or window_errors(policy, machine):
            found["compaction"] = (
                "; ".join(bad[:3]) + (f" (+{len(bad) - 3})" if len(bad) > 3 else "") + ": fix config.json"
            )
    # #117: a repo tool whose `run` names no file here.
    if gone := missing_tools(policy, base):
        found["tools"] = (
            "; ".join(gone[:3]) + (f" (+{len(gone) - 3})" if len(gone) > 3 else "") + ": fix config.json tools"
        )
    # #145: a repo's required reads that leave out a cited section, name a missing file, or the agent file.
    if notes := reads_notes(policy, base):
        found["reads"] = "; ".join(notes[:3]) + (f" (+{len(notes) - 3})" if len(notes) > 3 else "")
    return [(s, found[s]) for s in STATE_ORDER if s in found] or [("ok", "")]


def reads_notes(policy: dict | None, base: Path) -> list[str]:
    """For each role skill whose required reads come from config.json: the cited sections they leave out, the
    entries whose file or heading is missing, and the agent instructions file."""
    import aos_protocol

    if not any(isinstance(e, dict) and "requiredReads" in e for e in _roles(policy).values()):
        return []
    root = aos_env.checkout_root(base) or base
    notes: list[str] = []
    for skill in aos_protocol.roles():
        found = required_reads(policy, skill)
        if all(src == "built-in" for _, src in found):
            continue
        entries = [e for e, _ in found]
        notes += [
            f'{skill} cites "{x}"; its requiredReads leave it out' for x in aos_protocol.cite_gaps(skill, entries)
        ]
        for e in entries:
            if e == "@runbook":
                continue
            if is_agent_file(e):
                notes.append(f"{skill}: {e} is loaded by the harness in every session; leave it out")
                continue
            path = aos_protocol.entry_path(e, root)
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
                if "#" in e:
                    aos_protocol.cut(lines, e.split("#", 1)[1])
            except (OSError, LookupError) as err:
                why = str(err) if isinstance(err, LookupError) else "no file"
                notes.append(f"{skill}: {e}: {why}")
    return list(dict.fromkeys(notes))


def setup_lines(
    role: str, launched_by: str | None, base: Path | None = None, migrate_refused: str = ""
) -> tuple[list[str], bool]:
    """The loader's `SETUP|` lines, and whether this session stops. A stop state stops only a session the owner
    started: one with no `--launched-by`, in a role that is not a setup skill."""
    try:
        states = check(base, migrate_refused)
    except Exception as e:  # noqa: BLE001 - a bad file never crashes the loader: it is a broken setup
        states = [("broken", f"setup check failed: {type(e).__name__}: {e}")]
    name = role.split(":")[-1].strip().lstrip("/")
    owner = not launched_by and name not in NEVER_STOP
    lines, stop = [], False
    for state, detail in states:
        if state == "ok":
            lines.append("SETUP|ok")
        elif state in STOP_STATES:
            if owner:
                stop = True
                lines.append(f"SETUP|{state}|stop|{detail}")
            else:
                why = f"launched by {launched_by}" if launched_by else f"{name} goes on"
                lines.append(f"SETUP|{state}|go|{why}")
        else:
            lines.append(f"SETUP|{state}|note|{detail}")
    return lines, stop
