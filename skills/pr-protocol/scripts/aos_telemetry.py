"""aos_telemetry.py — pr-skills' only caller of pr-telemetry (#165, #197).

  aos_telemetry.py register [--if-enabled]
                                 record this repository with pr-telemetry (best effort; lines go to stderr).
                                 --if-enabled prints nothing when telemetry is off.
  aos_telemetry.py QUERY ARGS…   run an API 1 query: health, capabilities, seat, execution, usage, coverage,
                                 activity, lineage

Settings (aos_env.setting: environment, then pr-skills.local.env, then pr-skills.env):
  AOS_TELEMETRY       "shadow" turns telemetry on. Empty or "off" is off; any other value is off and warns.
  AOS_TELEMETRY_BIN   the pr-telemetry command: a name on PATH or an absolute path (default: pr-telemetry).
The repository config pr-telemetry reads is .aos-pr-skills/config/pr-telemetry.json in the primary checkout.
pr-skills passes its path. It reads only the fleet_adapter key, to explain an adapter_path_invalid refusal (#212).
Spec: pr-telemetry docs/specs/2026-12-15-fleet-registration.md.

Queries: exit 0 with the JSON result on stdout; 1 telemetry disabled; 2 unavailable.
register: after TELEMETRY|warn|register|adapter_path_invalid it adds TELEMETRY|detail|adapter_path_invalid|REASON|PATH:
REASON is owner or mode and PATH is repo-relative, or REASON is unknown and PATH is empty.
register: exit 0 registered (active or pending) or telemetry off; 1 refused or a warning; 2 pr-telemetry
unavailable. Nothing here is on a write path, and nothing here can block pr-skills.
"""

import json
import os
from pathlib import Path, PurePosixPath
import selectors
import shutil
import stat
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aos_env  # noqa: E402

COMMANDS = {"health", "capabilities", "seat", "execution", "usage", "coverage", "activity", "lineage"}
CONFIG_REL = ".aos-pr-skills/config/pr-telemetry.json"
LOCAL_CONFIG = "pr-telemetry.local.json"  # pr-telemetry's per-machine override, read only for diagnostics
ADAPTER = Path(__file__).resolve().with_name("pr-telemetry-fleet.py")
# Settings collection reads from the files only: pr-telemetry runs the adapter without any AOS_* variable.
FILE_ONLY = ("AOS_TELEMETRY", "AOS_DIR", "AOS_MACHINE_ALIAS", "AOS_FLEET_ID", "AOS_REPOSITORY")
REPORT_STATUS = {"fresh", "partial", "available"}


class Unavailable(Exception):
    pass


def binary(here):
    raw = aos_env.setting(here, "AOS_TELEMETRY_BIN", "pr-telemetry")
    if "/" in raw:
        if not Path(raw).is_absolute():
            raise Unavailable("AOS_TELEMETRY_BIN must be a command name or an absolute path")
        return raw
    found = shutil.which(raw)
    if not found:
        raise Unavailable(f"{raw} not found on PATH")
    return found


def config_path(here):
    primary = aos_env.primary_root(here)
    if primary is None:
        raise Unavailable("not inside a git checkout")
    return primary / CONFIG_REL


def run(argv, timeout, cap=262144, env=None, cwd=None):
    """(exit code, stdout bytes). Raises TimeoutError past the deadline and ValueError past the cap."""
    stop = time.monotonic() + timeout
    with (
        subprocess.Popen(
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env, cwd=cwd
        ) as proc,
        selectors.DefaultSelector() as sel,
    ):
        try:
            sel.register(proc.stdout, selectors.EVENT_READ)
            buf = bytearray()
            while sel.select(max(0, stop - time.monotonic())):
                block = os.read(proc.stdout.fileno(), 16384)
                if not block:
                    break
                buf.extend(block)
                if len(buf) > cap:
                    raise ValueError
                if time.monotonic() >= stop:
                    raise TimeoutError
            else:
                raise TimeoutError
            try:
                rc = proc.wait(timeout=max(0, stop - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise TimeoutError from None
        finally:
            if proc.poll() is None:
                proc.kill()
    return rc, bytes(buf)


def query(args, here=None, timeout=3):
    here = Path.cwd() if here is None else here
    if not args or args[0] not in COMMANDS or any(x.startswith("--config") for x in args):
        raise ValueError
    rc, out = run([binary(here), "--config", str(config_path(here)), *args], timeout)
    if rc:
        raise ValueError
    data = json.loads(out)
    if data.get("api_version") != 1:
        raise ValueError
    if data.get("status") == "unavailable":
        raise Unavailable(str(data.get("reason")))
    if data.get("status") not in REPORT_STATUS:
        raise ValueError
    if args[0] == "capabilities" and 1 not in data["api_majors"]:
        raise ValueError
    return data


def adapter_env():
    """The environment pr-telemetry gives the adapter: no AOS_* variable, nothing but these."""
    keep = ("HOME", "PATH", "LANG", "TMPDIR")
    return {k: v for k, v in os.environ.items() if k in keep or k.startswith(("LC_", "XDG_"))}


def warn(*parts):
    print("TELEMETRY|" + "|".join(str(p) for p in parts), file=sys.stderr)


def path_problem(adapter):
    """Return the first rejected path and reason, or None only after a successful check (#212).

    Use the ownership and mode checks from pr-telemetry launcher.check. Local preflight is stricter about symlinks.
    Skip them and report unknown so the repair instructions never point through a link."""
    try:
        target = Path(adapter).resolve(strict=True)
        if target != adapter or not stat.S_ISREG(target.stat().st_mode):
            return None, "unknown"
        for path in (target, target.parent, *sorted(target.parent.glob("*.py"))):
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                return None, "unknown"
            if info.st_uid != os.getuid():
                return path, "owner"
            if info.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
                return path, "mode"
    except (OSError, RuntimeError, ValueError):
        return None, "unknown"
    return None


def configured_adapter(conf):
    """The adapter pr-telemetry would check for this config, or None when it cannot be known safely."""
    value = None
    for path in (conf, conf.with_name(LOCAL_CONFIG)):
        if path.is_symlink() or (path.exists() and not path.is_file()):
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        value = data.get("fleet_adapter", value)
    if not isinstance(value, str) or not value or "\\" in value:
        return None
    rel = PurePosixPath(value)
    if rel.is_absolute() or ".." in rel.parts:
        return None
    return conf.parents[2].resolve() / rel


def explain_adapter(conf):
    """Name the path and reason behind adapter_path_invalid. Never runs or changes the adapter."""
    adapter = configured_adapter(conf)
    found = path_problem(adapter) if adapter else None
    if found and found[0] is not None:
        path, reason = found
        try:
            rel = path.relative_to(conf.parents[2].resolve()).as_posix()
        except ValueError:
            rel = ""
        if rel and rel.isprintable() and "|" not in rel:
            warn("detail", "adapter_path_invalid", reason, rel)
            return
    warn("detail", "adapter_path_invalid", "unknown", "")


def run_adapter(primary):
    try:
        rc, out = run(
            [sys.executable, "-B", "-E", "-s", str(ADAPTER), "status", "--api", "1"],
            10,
            cap=32 << 20,
            env=adapter_env(),
            cwd=primary,
        )
        status = json.loads(out)
        if rc:
            warn("warn", "register", status.get("error") or "adapter failed")
        elif status["fleet"] is None:
            warn("warn", "register", "no_fleet")
        elif status["machine"] is None:
            warn("warn", "register", "alias_unset")
        elif status["machine"] != status["fleet"]["primary"]:
            warn("warn", "register", "not_primary")
    except (OSError, ValueError, TimeoutError, AttributeError, KeyError, TypeError, subprocess.SubprocessError):
        warn("warn", "register", "adapter failed")


def preflight(primary):
    """See what the collector will see: run the adapter as pr-telemetry does, then compare the environment.
    An adapter that fails pr-telemetry's path check is not run (#212). Registration then reports it."""
    if path_problem(ADAPTER) is None:
        run_adapter(primary)
    files = aos_env.config(primary)
    for key in FILE_ONLY:
        if os.environ.get(key) and files.get(key) != os.environ[key]:
            warn("warn", "environment only", key)


def register(here=None, quiet_off=False):
    here = Path.cwd() if here is None else here
    try:
        mode = aos_env.telemetry_mode(here)
    except ValueError:
        warn("warn", "register", "check pr-skills-primary per the install guide")
        return 1
    if mode != "shadow":
        if not quiet_off:
            warn("off")
        return 0
    if os.environ.get("AOS_PR_SKILLS_ENV"):
        warn("warn", "register", "settings file override")
        return 1
    try:
        conf = config_path(here)
    except Unavailable as exc:
        warn("warn", "register", exc)
        return 1
    if not conf.is_file():
        name = aos_env.setting(here, "AOS_TELEMETRY_BIN", "pr-telemetry")
        warn("warn", "missing config", f"run {name} init --repo {conf.parents[2]}")
        return 1
    try:
        bin_ = binary(here)
    except Unavailable as exc:
        warn("warn", "register", exc)
        return 2
    preflight(conf.parents[2])
    try:
        rc, out = run([bin_, "register", "--config", str(conf)], 10)
        data = json.loads(out)
        if not isinstance(data, dict) or data.get("api_version") != 1:
            raise ValueError
    except (OSError, ValueError, TimeoutError, subprocess.SubprocessError):
        warn("warn", "register", "pr-telemetry unavailable")
        return 2
    if rc == 0 and data.get("status") in ("registered", "unchanged"):
        state, reason = data.get("state"), data.get("reason")
        if state in ("active", "pending"):
            warn("registered", state, reason or "")
            return 0
        warn("warn", "register", reason or state)
        if reason == "adapter_path_invalid":
            explain_adapter(conf)
        return 1
    if rc == 1:
        warn("warn", "register", data.get("reason", "refused"))
        if data.get("reason") == "adapter_path_invalid":
            explain_adapter(conf)
        return 1
    warn("warn", "register", "pr-telemetry unavailable")
    return 2


def register_quietly(here=None):
    """For operator commands that end with a registration: never raise, never touch stdout or the exit code."""
    try:
        register(here, quiet_off=True)
    except Exception:
        warn("warn", "register", "failed")


if __name__ == "__main__":
    with aos_env.invocation("telemetry"):
        if sys.argv[1:] in (["register"], ["register", "--if-enabled"]):
            sys.exit(register(quiet_off=len(sys.argv) == 3))
        try:
            if aos_env.telemetry_mode(Path.cwd()) != "shadow":
                print("REFUSED|telemetry disabled")
                sys.exit(1)
            print(json.dumps(query(sys.argv[1:]), separators=(",", ":"), allow_nan=False))
        except (
            Unavailable,
            KeyError,
            AttributeError,
            TypeError,
            ValueError,
            OSError,
            TimeoutError,
            subprocess.SubprocessError,
            RecursionError,
        ):
            print("INSTRUMENT|telemetry unavailable")
            sys.exit(2)
