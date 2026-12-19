"""Move consumer settings after a paused v0.8.5 distribution transition."""

import argparse
import base64
import fcntl
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aos.core import catalog, jsonc
from aos.core.api import Refused
from aos.core.layout import directory
from aos.core.local_config import primary
from aos.core.location import location
from aos.distribution.packaging import require
from aos.distribution.publication import _sync
from aos.distribution.release import digest, file_at, release
from aos.plugins.scoped import policy

OLD = ".aos-pr-skills"
LOCAL = ("config.local.json", "pr-skills.local.env", "config.local.jsonc")
JOURNAL = "config-transition"


def image(path):
    if path.is_symlink():
        raise ValueError(f"linked config path: {path}")
    if not path.exists():
        return None
    require(
        path.is_file() and not path.stat().st_mode & 0o7000,
        f"expected regular file without special bits: {path}",
    )
    return [
        stat.S_IMODE(path.stat().st_mode),
        base64.b64encode(path.read_bytes()).decode(),
    ]


def save(path, body, mode=0o600):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(body)
            tmp.flush()
            os.fchmod(tmp.fileno(), mode & 0o777)
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    _sync(path.parent)


def git(root, *args):
    return subprocess.run(["git", "-C", root, *args], capture_output=True, check=False)


def check_local(root, target):
    paths = [f"{base}/config/{name}" for base in {OLD, target} for name in LOCAL]
    result = git(root, "ls-files", "--", *paths)
    require(
        not result.returncode and not result.stdout,
        "untrack all local configuration files before migrating",
    )


def parse(path):
    try:
        data = jsonc.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise ValueError(f"invalid document: {path.name}") from None
    require(isinstance(data, dict), f"expected object: {path.name}")
    return data


def assign(data, path, value):
    *parents, name = path.split(".")
    for key in parents:
        data = data.setdefault(key, {})
        require(isinstance(data, dict), f"conflict: {path}")
    require(name not in data, f"conflict: {path}")
    data[name] = value


# Only documented legacy inputs with no current reader. Never copy commands to
# the process environment or infer retirements from a prefix.
RETIRED_SHARED = {
    "AOS_SKILLS_LOCK": "use the paired distribution lock",
    "AOS_SKILLS_LOCAL_EDITS": "verify the paired distribution",
    "AOS_SKILLS_PREVIEW_CMD": "review updater jobs",
    "AOS_SKILLS_UPDATE_CMD": "review updater jobs",
    "AOS_SKILLS_VERIFY_CMD": "review updater jobs",
    "AOS_SKILL_NAME_CHECK": "review repository checks",
    "AOS_SKILL_NAME_ALLOW": "review repository checks",
    "AOS_WORKTREE_HOOK": "configure worktree preparation in the harness",
    "AOS_PRIMARY_LINK_CHECK": "review dependency checks before deleting worktrees",
    "AOS_SETTLE_GUARD": "review thread settlement",
    "AOS_DONE_SETTLE": "review thread settlement",
    "AOS_DONE_PREFIX": "review thread naming",
    "AOS_PRUNE_WORKTREES_CMD": "review worktree cleanup",
    "AOS_DONE_PRUNE": "review worktree cleanup",
    "AOS_MERGE_REAP": "review post-merge cleanup",
    "AOS_WORKTREES_WARN_DIR": "review disk monitoring",
    "AOS_WORKTREES_WARN_GIB": "review disk monitoring",
    "AOS_PRUNE_DAYS": "review archive retention",
    "AOS_TEST_USAGE_CMD": "review reporting jobs and invoke the usage adapter directly",
    "AOS_EXPECT_CACHE_TTL": "review session reporting",
    "AOS_DIGEST_STANDING_RULE": "review session reporting",
    "AOS_APPROVAL_UNTIL": "review model approvals",
    "AOS_QUOTA_RETRY": "review model routing",
}
RETIRED_LOCAL = {"AOS_TELEMETRY_BIN": "review companion registration"}


def retire_machine_metadata(data, mapping):
    if "skills" in data:
        tag = data.pop("skills")
        require(isinstance(tag, str) and tag, "invalid local skills tag")
        mapping["config.local.json.skills"] = (
            "retired version stamp (check machine setup)"
        )
    if "seatHook" in data:
        hook = data.pop("seatHook")
        require(
            isinstance(hook, dict)
            and set(hook) <= {"run"}
            and isinstance(hook.get("run", ""), str),
            "invalid local seatHook",
        )
        mapping["config.local.json.seatHook"] = (
            "retired seat hook (review harness hooks)"
        )


def convert_env(path, data, mapping, root, *, local):
    retired = RETIRED_LOCAL if local else RETIRED_SHARED
    seen = set()
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        m = re.fullmatch(r'(AOS_[A-Z_]+)="([^"]*)"', line)
        require(m, f"unrecognized assignment: {path.name} line {i}")
        key, value = m.groups()
        require(key not in seen, f"duplicate {key}")
        seen.add(key)
        if key in retired:
            mapping[key] = f"retired ({retired[key]})"
            continue
        if key == "AOS_DIR":
            require(
                value
                in {
                    ".aos",
                    OLD + "/state",
                    str(root / ".aos"),
                    str(root / OLD / "state"),
                },
                "unexpected legacy state path",
            )
            mapping[key] = "retired legacy state path (keep archive)"
            continue
        dest = catalog.LEGACY.get(key)
        if key == "AOS_AUTO_COMPACT":
            value = value.strip().lower()
            require(value in {"on", "off"}, f"invalid {key}")
            dest, value = "compaction.*.autoCompact", value == "on"
            # This legacy fallback was weaker than explicit JSON policy.
            if not local and catalog.get(data, dest) is not None:
                mapping[key] = (
                    "retired fallback (explicit compaction.*.autoCompact wins)"
                )
                continue
        elif key == "AOS_UNIFIED_WATCH":
            require(value in {"yes", "no"}, f"invalid {key}")
            dest, value = "watch.unified", value == "yes"
        elif key == "AOS_WATCH_TIMEOUT":
            require(value.isascii() and value.isdecimal(), f"invalid {key}")
            dest, value = "watch.timeout", int(value)
        elif not dest:
            if key.startswith("AOS_LOG_"):
                dest = "telemetry.components." + key[8:].lower()
            else:
                dest = "managed.environment." + key
        if dest == "signatures.tagFields":
            value = [s.strip() for s in value.split(",")] if value.strip() else []
        elif dest == "signatures.contributors":
            require(value in {"yes", "no"}, f"invalid {key}")
            value = value == "yes"
        assign(data, dest, value)
        mapping[key] = dest


def build(root, target):
    old = file_at(root, OLD)
    require(
        target != OLD and not target.startswith(OLD + "/"),
        "choose a separate destination",
    )
    changes = {}
    mapping = {}

    def generate(name, body, mode):
        name = target + "/config/" + name
        require(image(file_at(root, name)) is None, f"conflict: {name}")
        changes[name] = [None, [mode, base64.b64encode(body).decode()]]

    for folder in ("config", "plugins", "policy", "templates"):
        base = file_at(old, folder)
        if not base.exists():
            continue
        require(base.is_dir(), f"invalid source: {folder}")
        for path in sorted(base.rglob("*")):
            require(not path.is_symlink(), f"linked source: {path}")
            if path.is_dir():
                continue
            src = path.relative_to(root).as_posix()
            rel = path.relative_to(old).as_posix()
            content = image(path)
            changes[src] = [content, None]
            if rel in {
                "config/config.json",
                "config/config.local.json",
                "config/pr-skills.json",
                "config/pr-skills.env",
                "config/pr-skills.local.env",
                "config/.gitignore",
            }:
                continue
            require(
                rel
                not in {
                    "config/pr-skills.lock",
                    "config/config.jsonc",
                    "config/config.local.jsonc",
                },
                f"conflict: {rel}",
            )
            dest = target + "/" + rel
            require(image(file_at(root, dest)) is None, f"conflict: {dest}")
            changes[dest] = [None, content]

    config = old / "config"
    ignore = config / ".gitignore"
    rules = ignore.read_bytes() if ignore.is_file() else b""
    generate(
        ".gitignore",
        rules.rstrip(b"\n") + b"\n/config.local.jsonc\n/pr-telemetry.local.json\n",
        0o644,
    )
    for local in (False, True):
        name = "config.local.json" if local else "config.json"
        env = config / ("pr-skills.local.env" if local else "pr-skills.env")
        if local and not (env.exists() or (config / name).exists()):
            continue
        data = parse(config / name) if (config / name).exists() else {"schema": 1}
        if local:
            retire_machine_metadata(data, mapping)
        if env.exists():
            convert_env(env, data, mapping, root, local=local)
        manifest = config / "pr-skills.json"
        if not local and manifest.exists():
            ext = parse(manifest)
            require(
                type(ext.get("schema")) is int
                and ext.pop("schema") == 1
                and ext.pop("aos", None) == {"path": "runtime"}
                and "plugins" in ext
                and set(ext) <= {"plugins", "replace"},
                "invalid extension manifest",
            )
            assign(data, "extensions", ext)
            mapping["pr-skills.json"] = "extensions (drop fixed runtime path)"
        catalog.validate(data, local=local)
        if not local:
            policy.settings(data)
        if (config / name).exists():
            mapping[name] = name + "c"
        body = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode()
        require(len(body) <= 65536, f"{name}c exceeds 64 KiB")
        generate(name + "c", body, 0o600 if local else 0o644)
    # Preserve ignored consumer artifacts outside the standard local inputs.
    # Parent-directory ignore rules need not move with the installation.
    moved = [
        name
        for name in changes
        if name.startswith(OLD + "/") and target + name[len(OLD) :] in changes
    ]
    private = []
    if moved:
        ignored = subprocess.run(
            ["git", "-C", root, "check-ignore", "-z", "--stdin"],
            check=False,
            input=b"".join(os.fsencode(name) + b"\0" for name in moved),
            capture_output=True,
        )
        require(ignored.returncode in (0, 1), "could not check private inputs")
        private = [
            target + os.fsdecode(name)[len(OLD) :]
            for name in ignored.stdout.split(b"\0")
            if name
        ]
    return {
        "target": target,
        "mapping": mapping,
        "changes": changes,
        "private": private,
    }


def publish(root, plan, rollback):
    # Publish the new ignore rule before any local file. Retire old files last.
    changes = plan["changes"]

    def order(name):
        value = changes[name][not rollback]
        return (value is None, name.endswith("/.gitignore") == (value is None), name)

    for name in sorted(changes, key=order):
        path = file_at(root, name)
        before, after = changes[name]
        current = image(path)
        require(current in (before, after), f"file changed: {name}")
        wanted = before if rollback else after
        if current == wanted:
            continue
        if wanted is None:
            path.unlink()
            _sync(path.parent)
        else:
            if not rollback and (
                name.endswith("/config.local.jsonc") or name in plan["private"]
            ):
                require(
                    git(root, "check-ignore", "-q", "--", name).returncode == 0,
                    f"private file must stay ignored: {name}",
                )
            save(path, base64.b64decode(wanted[1], validate=True), wanted[0])
        require(image(path) == wanted, f"verification failed: {name}")


def migrate(root, *, rollback=False, apply=None):
    root = root.resolve()
    authority = location(root)
    require(root == primary(authority.parent), "use the primary checkout")
    home = file_at(authority.parent, "aos-install")
    require(
        home.is_dir()
        and home.stat().st_uid == os.getuid()
        and not home.stat().st_mode & 0o077,
        "run the distribution transition first",
    )
    with file_at(home, "lock").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        require(
            not authority.exists() and not authority.is_symlink(), "authority exists"
        )
        require(
            not file_at(home, "pending").exists(),
            "finish distribution transition first",
        )
        record = parse(file_at(home, "legacy-transition"))
        target = directory(root)
        require(
            record.get("action") == "transition"
            and record.get("candidate") == release(root).id,
            "expected verified distribution transition",
        )
        check_local(root, target)
        journal = file_at(home, JOURNAL)
        if journal.exists():
            require(
                journal.is_file() and not journal.stat().st_mode & 0o077,
                "insecure configuration backup",
            )
            try:
                saved = json.loads(journal.read_bytes())
            except ValueError:
                raise ValueError("damaged config backup") from None
            plan = saved.get("plan") if isinstance(saved, dict) else None
            require(
                isinstance(plan, dict)
                and digest(plan) == saved.get("digest")
                and plan["target"] == target
                and plan["transition"] == record,
                "damaged or stale config backup",
            )
        else:
            require(not rollback, "no saved configuration")
            plan = build(root, target) | {"transition": record}
        for name, pair in plan["changes"].items():
            require(
                not Path(name).is_absolute()
                and ".." not in Path(name).parts
                and any(
                    name.startswith(f"{parent}/{sub}/")
                    for parent in (OLD, target)
                    for sub in ("config", "policy", "plugins", "templates")
                ),
                "invalid backup path",
            )
            require(image(file_at(root, name)) in pair, f"file changed: {name}")
        action = "rollback" if rollback else "migrate"
        approval = digest([action, plan])
        refs = git(
            root,
            "grep",
            "-Il",
            "-e",
            OLD,
            "-e",
            "pr-skills.env",
            "-e",
            "pr-skills.local.env",
            "--",
            ".",
            ":(exclude).agents/skills",
            ":(exclude)" + target + "/runtime",
        )
        require(refs.returncode in (0, 1), "cannot inventory consumer references")
        report = {
            "verify_ignored": plan["private"],
            "process_renames": {
                old: new
                for old, path in catalog.LEGACY.items()
                for new, dest in catalog.OVERRIDES.items()
                if path == dest
            },
            "review_references": refs.stdout.decode(errors="replace").splitlines(),
            "action": action,
            "target": target,
            "digest": approval,
            "applied": False,
            "files": sorted(plan["changes"]),
            "mapping": plan["mapping"],
        }
        if apply is not None:
            require(apply == approval, "stale configuration preview")
            if not journal.exists():
                save(
                    journal, json.dumps({"plan": plan, "digest": digest(plan)}).encode()
                )
            complete = file_at(home, "config-complete")
            if rollback:
                complete.unlink(missing_ok=True)
                _sync(home)
            publish(root, plan, rollback)
            if not rollback and record.get("source"):
                # Keep the old writer fenced. Only the private completion record
                # permits a collector to distinguish this from a pending move.
                save(complete, json.dumps(record).encode())
            if rollback:
                journal.rename(file_at(home, JOURNAL + "-" + approval))
                _sync(home)
            report["applied"] = True
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo-root", type=Path, required=True)
    parser.add_argument("--apply")
    parser.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    try:
        print(
            json.dumps(
                migrate(args.repo_root, rollback=args.rollback, apply=args.apply),
                indent=2,
            )
        )
    except (OSError, ValueError, Refused, subprocess.SubprocessError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
