"""aos_env.py — find and read the fleet config, `.aos-pr-skills/config/pr-skills.env`, and the dirs it names.

All pr-skills files in a repo sit under `.aos-pr-skills/` (#86):
  config/pr-skills.env    the fleet settings, `KEY="value"` lines (committed)
  config/pr-skills.lock   what aos-skills-update.py installed (committed)
  config/*.local.*        this machine's files (ignored)
  state/                  what the fleet writes at run time (ignored); `AOS_DIR` moves it
`.aos-pr-skills/.gitignore` ignores `state/` and `config/*.local.*`.

The env file is the first of:
  1. the file `AOS_PR_SKILLS_ENV` names;
  2. `.aos-pr-skills/config/pr-skills.env` in the checkout the caller sits in;
  3. the same path in the primary checkout, so a file that only the primary has reaches every worktree.
With none present, the path of (2), which reads as empty. The lock is found the same way (`lock_file`), with
`AOS_SKILLS_LOCK` as its override. A gitignored file is read from the primary checkout only (`primary_file`).

`lib/aos-env.sh` is the bash twin. Change both.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

HOME = ".aos-pr-skills"
ENV_REL = f"{HOME}/config/pr-skills.env"
LOCK_REL = f"{HOME}/config/pr-skills.lock"
STATE_REL = f"{HOME}/state"
GITIGNORE_REL = f"{HOME}/.gitignore"
KEY = r"AOS_[A-Z_]+"
LINE = re.compile(rf'^({KEY})="([^"]*)"$', re.M)


def installed_launcher(scripts: Path) -> Path | None:
    """Resolve the seat launcher from the installation, independently of the seat's cwd."""
    scripts = scripts.resolve()
    if scripts.parts[-4:] != (".agents", "skills", "pr-protocol", "scripts"):
        return None
    own = scripts.parents[3]
    primary = primary_root(own, bare_worktree=True) if (own / ".git").is_file() else None
    for root in (primary, own) if primary and primary != own else (own,):
        path = root / HOME / "aos"
        if path.is_file() and os.access(path, os.X_OK):
            return path
    return None


def launcher() -> str:
    """Shell prefix for hints. The upstream source tree has no installed launcher."""
    import shlex

    path = installed_launcher(Path(__file__).parent)
    return shlex.quote(str(path)) if path else f"{HOME}/aos"


def checkout_root(here: Path) -> Path | None:
    """The checkout `here` sits in, without a git spawn."""
    here = Path(here).resolve()
    return next((p for p in (here, *here.parents) if (p / ".git").exists()), None)


def primary_root(here: Path, *, bare_worktree: bool = False) -> Path | None:
    """The primary checkout of the checkout `here` sits in. A linked worktree's `.git` is a file naming its git dir,
    whose `commondir` names the shared one. Bare clones use the shared parent for state, but an
    installed command lives in a worktree."""
    root = checkout_root(here)
    if root is None:
        return None
    dot = root / ".git"
    if dot.is_dir():
        return root
    m = re.match(r"gitdir: (.+)", dot.read_text(encoding="utf-8").strip())
    if not m:
        return root
    gitdir = (root / m.group(1)).resolve()
    common = gitdir / "commondir"
    if not common.is_file():
        return root
    shared = (gitdir / common.read_text(encoding="utf-8").strip()).resolve()
    marker = shared / "pr-skills-primary"
    if not (marker.exists() or marker.is_symlink()):
        bare = (bare_worktree or shared.name != ".git") and _bare(shared)
        if bare and bare_worktree:
            return root
        if bare or shared.name == ".git":
            return shared.parent
    try:
        return _recorded_primary(marker)
    except (OSError, ValueError, RuntimeError) as exc:
        raise ValueError(f"Missing or invalid {marker}. Record the primary checkout per the install guide.") from exc


def _bare(shared: Path) -> bool:
    """Git writes core.bare in a bare clone's own config. The seat hook cannot spawn Git."""
    import configparser

    cfg = configparser.ConfigParser(
        interpolation=None, strict=False, allow_no_value=True, inline_comment_prefixes=("#", ";")
    )
    try:
        cfg.read(shared / "config", encoding="utf-8")
        for section in cfg.sections():
            if section.lower() == "core" and cfg.has_option(section, "bare"):
                value = cfg.get(section, "bare")
                return value is None or value.strip('"').lower() in ("1", "true", "yes", "on")
    except (configparser.Error, ValueError):
        pass
    return False


def _recorded_primary(marker: Path) -> Path:
    """A separate Git directory has no backlink to its main checkout (#202). Verify the operator's record."""
    if marker.is_symlink() or not marker.is_file():
        raise ValueError("expected a regular file")
    raw = marker.read_bytes().decode("utf-8").removesuffix("\n")
    if not Path(raw).is_absolute() or "\n" in raw or "\r" in raw:
        raise ValueError("expected one absolute path")
    primary = Path(raw).resolve()
    dot = primary / ".git"
    if dot.is_symlink() or not dot.is_file():
        raise ValueError("expected the primary gitfile")
    match = re.fullmatch(r"gitdir: (.+)", dot.read_text(encoding="utf-8").rstrip("\r\n"))
    if not match or (primary / match.group(1)).resolve() != marker.parent:
        raise ValueError("gitfile points to another Git directory")
    return primary


def committed_file(here: Path, rel: str) -> Path:
    """A committed file: `rel` in the caller's checkout, else in the primary checkout; with neither, the caller's
    path. Outside a checkout: `rel` as it is."""
    root = checkout_root(here)
    if root is None:
        return Path(rel)
    own = root / rel
    if not own.is_file() and (primary := primary_root(here)) is not None and (primary / rel).is_file():
        return primary / rel
    return own


def primary_file(here: Path, rel: str) -> Path | None:
    """A gitignored file: `rel` in the primary checkout only (a worktree has none). None outside a checkout."""
    primary = primary_root(here)
    return None if primary is None else primary / rel


def env_file(here: Path) -> Path:
    if named := os.environ.get("AOS_PR_SKILLS_ENV"):
        return Path(named)
    return committed_file(here, ENV_REL)


def read_env(path: Path) -> dict[str, str]:
    try:
        return dict(LINE.findall(Path(path).read_text(encoding="utf-8")))
    except OSError:
        return {}


def config(here: Path) -> dict[str, str]:
    cfg = read_env(env_file(here))
    local = primary_file(here, HOME + "/config/pr-skills.local.env")
    if local:
        cfg.update(read_env(local))
    return cfg


def setting(here: Path, key: str, default: str = "", cfg: dict[str, str] | None = None) -> str:
    """A setting: a nonempty environment value, else the files (local over shared; a key that is present wins even
    when empty), else `default`. `lib/aos-env.sh` `aos_setting` is the bash twin."""
    if value := os.environ.get(key):
        return value
    cfg = config(here) if cfg is None else cfg
    return cfg[key] if key in cfg else default


TELEMETRY_REMOVED = ("AOS_TELEMETRY_CONFIG", "AOS_TELEMETRY_API")
_warned: set[str] = set()


def _warn_once(line: str) -> None:
    if line not in _warned:
        _warned.add(line)
        print(line, file=sys.stderr)


def telemetry_mode(here: Path, cfg: dict[str, str] | None = None) -> str:
    """`shadow` or `off` (#165). Empty or `off` is off. Any other value is off and warns once per process."""
    cfg = config(here) if cfg is None else cfg
    for key in TELEMETRY_REMOVED:
        if os.environ.get(key) or key in cfg:
            _warn_once(f"TELEMETRY|warn|removed setting|{key}")
    value = setting(here, "AOS_TELEMETRY", cfg=cfg)
    if value in ("", "off", "shadow"):
        return value or "off"
    _warn_once(f"TELEMETRY|warn|unknown mode|{value}")
    return "off"


def lock_file(here: Path, cfg: dict[str, str] | None = None) -> Path:
    """The skills lock: `AOS_SKILLS_LOCK` (environment, then config), relative to the caller's checkout or absolute;
    else `committed_file(here, LOCK_REL)`."""
    cfg = config(here) if cfg is None else cfg
    if raw := os.environ.get("AOS_SKILLS_LOCK") or cfg.get("AOS_SKILLS_LOCK"):
        p = Path(raw).expanduser()
        return p if p.is_absolute() else (checkout_root(here) or Path.cwd()) / p
    return committed_file(here, LOCK_REL)


def doc(here: Path, key: str, cfg: dict[str, str] | None = None) -> str:
    """The repo doc a doc key names (#87): its value in the config, else the default rule of aos_tokens.py. The same
    value the update tool renders into the skills, so a script names the doc the skills name. It may end in
    `#Section`; `aos_tokens.split` parts it. Only the config counts, as for the renderer: no environment override."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import aos_tokens  # here, not at the top: a copy of this file alone still imports (test_pr_config.py)

    cfg = config(here) if cfg is None else cfg
    return cfg.get(key) or aos_tokens.default(key)


def aos_dir(here: Path, cfg: dict[str, str] | None = None) -> Path:
    """The fleet's machine-local state dir: `AOS_DIR` (environment, then config), relative to the primary checkout or
    absolute; default `.aos-pr-skills/state`. Build every path into state from this, never literally."""
    cfg = config(here) if cfg is None else cfg
    raw = os.environ.get("AOS_DIR") or cfg.get("AOS_DIR") or STATE_REL
    if re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]+:", raw):
        raise ValueError("AOS_DIR requires a local filesystem")
    p = Path(raw).expanduser()
    if p.is_absolute():
        return p
    base = primary_root(here) or Path.cwd()
    return base / p


_shadow_channel = None


def shadow():
    """Only an explicit process environment switch can enable the local diagnostic channel."""
    global _shadow_channel
    if not os.environ.get("AOS_CLI_SHADOW"):
        return None
    # observed_lock loads once before acquiring. Do not retry a missing module inside it.
    if _shadow_channel is None:
        try:
            # Workers hash identifiers under locks. Warm the module here so the launcher
            # can skip it when unbound and a worker never needs a cold import under lock.
            import hashlib  # noqa: F401

            import aos_shadow

            _shadow_channel = aos_shadow
        except Exception:
            _shadow_channel = False
    return _shadow_channel


def invocation(route):
    from contextlib import nullcontext

    if channel := shadow():
        return channel.invocation(route)
    return nullcontext()
