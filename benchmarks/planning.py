"""Offline inputs. Nothing in this module invokes a selected harness."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PRESETS = {"smoke": 1, "development": 3, "release": 5}
DEFAULTS = ["opus", "astra"]
CAPABILITIES = {"reads", "attempts", "protocol", "reply"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def unique(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate JSON key")
    return result


def read(path):
    return json.loads(path.read_text(), object_pairs_hook=unique)


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, allow_nan=False).encode()).hexdigest()


def label(value):
    return isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}", value)


def profiles(config):
    items = {}
    local = HERE / "config.local.json"
    paths = [HERE / "profiles.json"]
    if config or local.exists():
        paths.append(config or local)
    for path in paths:
        doc = read(path)
        require(
            set(doc) == {"schema", "profiles"} and type(doc["schema"]) is int and doc["schema"] == 1, "invalid schema"
        )
        for name, p in doc["profiles"].items():
            fields = {"harness", "provider", "model", "effort", "home"}
            require(label(name) and fields <= set(p) <= fields | {"binary", "native"}, "invalid profile fields")
            require(all(label(p[k]) for k in set(p) - {"home", "binary"}), "invalid profile value")
            require(
                all(Path(p[k]).expanduser().is_absolute() for k in {"home", "binary"} & set(p)), "use absolute paths"
            )
            require(p["harness"] in ("claude", "codex"), "unknown harness")
            if p["harness"] == "claude":
                require(p["provider"] == "anthropic" and "native" not in p, "unsupported Claude route")
            items[name] = p
    return items


def executable_hash(path):
    if path and path.is_file() and os.access(path, os.X_OK):
        h = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1048576), b""):
                h.update(chunk)
        return h.hexdigest()
    return None


def fingerprint(p):
    binary = p.get("binary") or shutil.which(p["harness"])
    sha = executable_hash(Path(binary).expanduser() if binary else None)
    return {k: p[k] for k in ("harness", "provider", "model", "effort")} | {
        "config": digest(p),
        "binary": sha,
        "version": None,
        "routeVerified": False,
    }


def cases():
    data = read(HERE / "cases.json")
    seen = set()
    for c in data:
        require(
            set(c) == {"id", "suite", "skill", "prompt", "fixture", "requires", "ordered", "forbid", "critical"},
            "case keys",
        )
        name = c["id"]
        require(label(name) and re.search(r"\.v[1-9]\d*$", name) and name not in seen, "invalid or duplicate case")
        seen.add(name)
        require(c["suite"] in ("discovery", "compliance", "micro"), "unknown suite")
        require(c["skill"] is None or label(c["skill"]), "invalid skill")
        require(
            isinstance(c["fixture"], dict) and isinstance(c["prompt"], str) and c["prompt"].strip(), "invalid fixture"
        )
        require(type(c["critical"]) is bool and c["ordered"] and c["requires"], "empty rule")
        for field in ("requires", "ordered", "forbid"):
            require(isinstance(c[field], list) and all(isinstance(x, str) and x for x in c[field]), "invalid rules")
        require(set(c["requires"]) <= CAPABILITIES, "unknown capability")
    return data


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True, stderr=subprocess.DEVNULL).strip()


def plan(args):
    config = profiles(args.config)
    names = args.profiles.split(",")
    require(len(names) == len(set(names)) and set(names) <= config.keys(), "unknown or repeated profile")
    selected = [
        c
        for c in cases()
        if (not args.suite or c["suite"] == args.suite) and (not args.skill or c["skill"] == args.skill)
    ]
    smoke = args.codex_smoke
    if smoke:
        require(
            names == ["astra"]
            and args.compare
            and not any((args.config, args.release, args.skill, args.suite, args.preset, args.reps is not None)),
            "fixed smoke scope",
        )
        require(config["astra"] == read(HERE / "profiles.json")["profiles"]["astra"], "stock Astra profile required")
        ids = {"issue.fix.v1", "unrelated.v1", "implementer.wrong-seat.v1", "implementer.valid.v1"}
        selected = [c for c in selected if c["id"] in ids]
        require(len(selected) == 4, "incomplete smoke suite")
    require(selected, "no matching cases")
    if args.release:
        require(label(args.release) and args.compare, "release needs label and --compare")
    require(not git("status", "--porcelain", "--untracked-files=all"), "commit changes before planning")
    commits = [git("rev-parse", "--verify", "--end-of-options", ref + "^{commit}") for ref in args.compare or ["HEAD"]]
    require(len(set(commits)) == len(commits), "identical comparison commits")
    reps = (
        args.reps if args.reps is not None else PRESETS[args.preset or ("release" if args.release else "development")]
    )
    require(1 <= reps <= 100, "reps must be 1 to 100")
    if smoke:
        reps = 1
        require(
            commits[0] == git("rev-parse", "v0.5.1^{commit}")
            and commits[1] == git("rev-parse", "origin/main^{commit}"),
            "expected v0.5.1 and origin/main",
        )
    samples = []
    for name in names:
        for i, c in enumerate(selected):
            for rep in range(reps):
                for variant in commits[::-1] if (i + rep) % 2 else commits:
                    samples.append(dict(profile=name, case=c["id"], rep=rep + 1, variant=variant))
    data = dict(
        schema=1,
        runner=git("rev-parse", "HEAD"),
        release=args.release,
        profiles={n: fingerprint(config[n]) for n in names},
        omitted=sorted(config.keys() - set(names)),
        cases=selected,
        samples=samples,
        variants=commits,
        limits=dict(concurrency=1, seconds=300, turns=20, launches=len(samples)),
        telemetry="API 1 required" if args.release else "optional",
        estimates={"tokens": None, "cost": None},
        executable=smoke,
    )
    if smoke:
        binary = shutil.which("codex")
        require(binary, "Codex required")
        host = executable_hash(Path(binary).resolve().with_name("codex-code-mode-host"))
        require(host, "missing Codex code-mode host")
        data["profiles"]["astra"]["codeModeHost"] = host
        data["expires"] = int(time.time()) + 7200
        data["profiles"]["astra"]["version"] = "0.177.4"
        data["limits"]["turns"] = 1
        data["telemetry"] = "API 1 required"
    return data


def save(data):
    base = Path.home() / ".local/state/pr-skills/benchmarks"
    base.mkdir(mode=0o700, parents=True, exist_ok=True)
    require(
        not base.is_symlink() and base.stat().st_uid == os.getuid() and not base.stat().st_mode & 0o077,
        "private directory required",
    )
    dest = base / digest(data)
    dest.mkdir(mode=0o700, exist_ok=True)
    require(
        not dest.is_symlink() and dest.stat().st_uid == os.getuid() and not dest.stat().st_mode & 0o077,
        "private plan required",
    )
    path = dest / "plan.json"
    try:
        with path.open("x") as out:
            json.dump(data, out, indent=2)
        path.chmod(0o400)
    except FileExistsError:
        require(read(path) == data, "existing plan changed")
    return dest


def load(dest):
    data = read(dest / "plan.json")
    require(digest(data) == dest.name and data["schema"] == 1, "plan digest mismatch")
    return data
