"""Read repo data only from the primary checkout. No imports from candidates."""

lazy import json
import math
import re
lazy import shlex
lazy import subprocess
from pathlib import Path, PurePosixPath

from .catalog import CATALOG, RUNTIME_SECTIONS
from aos.core.sync import Policy
lazy from aos.core import labels
lazy from aos.core.store import Failure
from aos import VERSION
lazy from .pin import PinError, compatibility, home, load, project_pin, release

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
DOCS = {"pr": ".agents/skills/pr-protocol", "docs": "docs"}
PROJECT = {
    "docs": {},
    "docAliases": {},
    "board": "main",
    "boards": {},
    "labels": {},
    "routing": {"board": "director", "lane": "coordinator", "assignment": "owner"},
    "visibility": {
        "board": "local",
        "lane": "local",
        "pr": "public",
        "issue": "public",
    },
    "review": {"required": 1, "independent": True},
    "limits": {},
    "adapters": {},
    "account": "",
    "bots": [],
    "subject_limit": 100,
    "body_limit": 4096,
    "file_limit": 1048576,
    "read_budget": 65536,
}
LOG_LEVELS = ("off", "error", "warn", "info", "debug", "trace")
RUNTIME = {
    "memory": {"enabled": False, "retention_days": 30},
    "test_broker": {"backfill": False},
    "telemetry": {"enabled": False, "tag": ""},
    "log": {"level": "off"},
    "traits": {},
    "model_groups": {},
    "roles": {},
    "hooks": True,
    "urgent_status": True,
    "no_wait_status": True,
    "wake": "auto",
    "wake_verify_seconds": 5.0,
}
RUNTIME.update({k: default for k, (default, _) in RUNTIME_SECTIONS.items()})
MACHINE = dict(
    counter_ms=250,
    history_bytes=512 << 20,
    open_days=30,
    acked_days=30,
    obligation_days=30,
    closed_days=30,
    attachment_days=30,
    event_days=30,
    log_days=1,
    log_bytes=32 << 20,
    sync_days=30,
    attempt_days=30,
    observation_days=30,
    fence_days=30,
    inactive_days=30,
    sweep_seconds=300,
    backup_copies=3,
    backup_bytes=2 << 30,
    listener_grace=120,
    poll_seconds=60,
    checkpoint_seconds=300,
    backup_days=1,
    **vars(Policy()),
)


def merge(target, updates, source, origins, prefix):
    for key, value in updates.items():
        path = prefix + "." + key
        if isinstance(value, dict) and not re.fullmatch(r"runtime\.roles\.[^.]+\.(?:references|startup\.(?:instructions|inject))", path):
            if not isinstance(target.get(key), dict):
                target[key] = {}
            origins.pop(path, None)
            merge(target[key], value, source, origins, path)
        else:
            target[key] = value
            origins[path] = str(source)


def label(text, path=None):
    if not isinstance(text, str) or not NAME.fullmatch(text):
        raise ValueError(f"{path}: Expected a single identifier" if path else "Expected a single identifier")
    return text


def positive(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def validate_log(log, path="log"):
    if (not isinstance(log, dict) or log.keys() - {"level", "show_call"}
            or type(log.get("show_call", True)) is not bool
            or log.get("level", "off") not in LOG_LEVELS):
        raise ValueError(f"Invalid {path}.level")


def docs_fix(key, project):
    return f'add "docs": {json.dumps({key: DOCS[key]})} to {project}'


def validate_docs(data):
    docs = data.get("docs", {})
    if not isinstance(docs, dict) or len(docs) > 32:
        raise ValueError("Invalid docs")
    for key, value in docs.items():
        if key in ("aos", "workspace", "machine"):
            raise ValueError(f"Invalid docs: {key} is reserved")
        if (not isinstance(key, str) or not re.fullmatch("[a-z][a-z0-9_-]{0,31}", key)
                or not isinstance(value, str) or not 1 <= len(value) <= 256
                or value.startswith("/") or "\\" in value or "\0" in value
                or PurePosixPath(value).as_posix() != value
                or any(p.casefold() in ("..", ".git") for p in value.split("/"))):
            raise ValueError(f"Invalid docs.{key}")
    aliases = data.get("docAliases", {})
    if not isinstance(aliases, dict) or len(aliases) > 200:
        raise ValueError("Invalid docAliases")
    for key, value in aliases.items():
        if (not isinstance(key, str) or not NAME.fullmatch(key) or not isinstance(value, str)
                or not 1 <= len(value) <= 1024 or not value.isprintable()):
            raise ValueError(f"Invalid docAliases.{key}")
        if value.startswith("@"):
            raise ValueError(f"Invalid docAliases.{key}: aliases cannot name other aliases")


def validate_reads(path, values):
    from aos.docs.roots import check, Refusal

    if not isinstance(values, list):
        raise ValueError(f"Invalid {path}: expected a list")
    for i, spec in enumerate(values):
        where = f"Invalid {path}[{i}]"
        if i >= 16:
            raise ValueError(f"{where}: at most 16 entries")
        try:
            check(spec)
        except Refusal as exc:
            raise ValueError(f"{where}: {exc.detail}") from None
        if not spec or re.fullmatch(r"[a-z][a-z0-9_-]{0,31}:", spec) or spec.endswith("/"):
            reason = "regex selectors" if ":/" in spec else "empty selectors and listings"
            raise ValueError(f"{where}: {reason} are not allowed")
        if spec in values[:i]:
            raise ValueError(f"{where}: duplicate selector")


def validate(layer, data):
    defaults = {"project": PROJECT, "runtime": RUNTIME, "machine": MACHINE}[layer]
    for name, value in data.items():
        if layer == "project" and name == "id":
            label(value, "id")
            continue
        if layer == "project" and name == "aos":
            project_pin(value)
            continue
        if name not in defaults:
            raise ValueError(f"Unknown {layer} key: {name}")
        default = defaults[name]
        if type(default) in (int, float):
            if not positive(value) or (type(default) == int and type(value) != int):
                raise ValueError(f"Invalid {name}")
        elif not isinstance(value, type(default)):
            raise ValueError(f"Invalid {name}")
    if layer == "runtime":
        memory = data.get("memory", {})
        days = memory.get("retention_days", 30)
        if (memory.keys() - {"enabled", "retention_days"}
                or type(memory.get("enabled", False)) is not bool or type(days) is not int
                or not 1 <= days <= 3650):
            raise ValueError("Invalid memory settings")
        if data.get("traits") or data.get("model_groups"):
            from aos.docs.when import validate as validate_when
            validate_when(data)
        validate_log(data.get("log", {}))
        broker = data.get("test_broker", {})
        if broker.keys() - {"backfill"} or type(broker.get("backfill", False)) is not bool:
            raise ValueError("Invalid test_broker settings")
        options = data.get("telemetry", {})
        tag = options.get("tag", "")
        if (options.keys() - {"enabled", "tag"}
                or type(options.get("enabled", False)) is not bool
                or not isinstance(tag, str) or (tag and not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", tag))):
            raise ValueError("Invalid telemetry settings")
        for section, (_, validator) in RUNTIME_SECTIONS.items():
            if section in data:
                validator(data[section])
        if data.get("wake", "auto") not in ("auto", "off"):
            raise ValueError("Invalid wake")
        if data.get("wake_verify_seconds", 5) > 30:
            raise ValueError("Invalid wake_verify_seconds")
    if layer == "machine" and data.get("fence_days", 30) < 30:
        raise ValueError("fence_days: Minimum fence retention is 30 days")
    if layer == "project":
        validate_docs(data)
        label(data.get("id"), "id")
        label(data.get("board", "main"), "board")
        for name, board in data.get("boards", {}).items():
            label(name, "boards")
            if not isinstance(board, dict) or set(board) - {
                "repo",
                "repo_id",
                "lanes",
                "public",
            }:
                raise ValueError(f"boards.{name}: Invalid board")
            if "repo_id" in board and (
                type(board["repo_id"]) != int or board["repo_id"] <= 0
            ):
                raise ValueError(f"boards.{name}.repo_id: Invalid repository ID")
            if not isinstance(board.get("lanes", []), list):
                raise ValueError(f"boards.{name}.lanes: Invalid lanes")
            for lane in board.get("lanes", []):
                label(lane, f"boards.{name}.lanes")
            if "repo" in board and (
                not isinstance(board["repo"], str)
                or not re.fullmatch(r"[\w.-]+/[\w.-]+", board["repo"])
            ):
                raise ValueError(f"boards.{name}.repo: Invalid repo")
            if "public" in board and (
                not isinstance(board["public"], str)
                or not re.fullmatch(
                    r"(pr|issue):(?:[\w.-]+/[\w.-]+#)?[1-9]\d*", board["public"]
                )
            ):
                raise ValueError(f"boards.{name}.public: Invalid public destination")
        for key, addr in data.get("labels", {}).items():
            if (
                not key
                or not isinstance(addr, str)
                or not list(
                    labels.lanes(
                        dict(
                            board=data.get("board", "main"),
                            labels={},
                            boards=data.get("boards", {}),
                        ),
                        [addr],
                    )
                )
            ):
                raise ValueError(f"labels.{key}: Unknown lane label")
        for key, role in data.get("routing", {}).items():
            if key not in PROJECT["routing"]:
                raise ValueError(f"routing.{key}: Invalid routing")
            label(role, f"routing.{key}")
        for key, mode in data.get("visibility", {}).items():
            if key not in PROJECT["visibility"] or mode not in ("local", "public"):
                raise ValueError(f"visibility.{key}: Invalid visibility")
        for backing, limits in data.get("limits", {}).items():
            if (
                backing not in ("local", "pr", "issue")
                or not isinstance(limits, dict)
                or any(
                    k not in ("subject_limit", "body_limit", "file_limit")
                    or type(v) != int
                    or v <= 0
                    for k, v in limits.items()
                )
            ):
                raise ValueError(f"limits.{backing}: Invalid message limits")
        policy = data.get("review", {})
        required = policy.get("required", 1)
        if (
            set(policy) - {"required", "independent"}
            or type(required) != int
            or required < 0
            or type(policy.get("independent", True)) != bool
        ):
            raise ValueError("Invalid review policy")
        for bot in data.get("bots", []):
            if not isinstance(bot, str):
                raise ValueError("bots: Invalid bot login")
        for slot, provider in data.get("adapters", {}).items():
            label(slot, "adapters")
            label(provider, f"adapters.{slot}")
            if provider not in CATALOG.get(slot, {}) or provider in {"fake-github", "fake"}:
                raise ValueError(f"adapters.{slot}: Unknown adapter {provider}")
            if provider in {"gitlab", "slack"}:
                raise ValueError(f"adapters.{slot}: {provider} adapter is not shipped in 0.10")
    for role, settings in data.get("roles", {}).items():
        if role != "*":
            label(role, "roles")
        if isinstance(settings, dict) and (role == "*" or settings.keys() & {"startup", "format", "references"}):
            from aos.docs.steering import KEYS, validate as validate_steering
            if role == "*" and settings.keys() - KEYS:
                raise ValueError("roles.* accepts steering only")
            validate_steering(settings, role)
        if not isinstance(settings, dict) or set(settings) - {
            "account",
            "model",
            "effort",
            "options",
            "models",
            "timeout",
            "batch_window",
            "urgent_status",
            "no_wait_status",
            "log",
            "reads", "startup", "format", "references",
            "min_timeout",
            "min_batch",
            "max_timeout",
            "max_batch",
        }:
            raise ValueError(f"roles.{role}: Invalid role")
        for key, value in settings.items():
            path = f"roles.{role}.{key}"
            if key in ("startup", "format", "references"):
                continue
            if key == "reads":
                validate_reads(path, value)
            elif key == "account":
                if not isinstance(value, str) or not re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9_-]{0,99}", value
                ):
                    raise ValueError(f"{path}: Invalid role account")
            elif key in ("model", "effort"):
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"{path}: Invalid {key}")
            elif key == "log":
                validate_log(value, path)
            elif key in ("urgent_status", "no_wait_status"):
                if not isinstance(value, bool):
                    raise ValueError(f"{path}: Invalid {key}")
            elif key == "options":
                if not isinstance(value, dict):
                    raise ValueError(f"{path}: Invalid provider options")
            elif key == "models":
                if not isinstance(value, list):
                    raise ValueError(f"{path}: Invalid models")
                for model in value:
                    if not isinstance(model, str) or not model.strip():
                        raise ValueError(f"{path}: Invalid model")
            elif (
                key in ("min_batch", "batch_window")
                and type(value) in (int, float)
                and value == 0
            ):
                continue
            elif not positive(value):
                raise ValueError(f"{path}: Invalid wait setting")
        for key, cap in [
            ("timeout", "max_timeout"),
            ("batch_window", "max_batch"),
            ("min_timeout", "max_timeout"),
            ("min_batch", "max_batch"),
        ]:
            if settings.get(key, 0) > settings.get(cap, float("inf")):
                raise ValueError(f"roles.{role}.{key}: {role} exceeds {cap}")


def git_layout(cwd):
    args = [
        "git",
        "-C",
        str(cwd),
        "rev-parse",
        "--path-format=absolute",
        "--git-common-dir",
        "--git-dir",
        "--show-toplevel",
    ]
    try:
        paths = subprocess.check_output(
            args, text=True, stderr=subprocess.DEVNULL, timeout=5
        ).splitlines()
    except subprocess.SubprocessError as error:
        raise ValueError("Cannot resolve primary checkout") from error
    if len(paths) != 3 or not all(
        Path(p).is_absolute() and Path(p).is_dir() for p in paths
    ):
        raise ValueError("Cannot resolve primary checkout")
    return tuple(map(Path, paths))


def primary(cwd, *, layout=None):
    common, gitdir, top = layout or git_layout(cwd)
    if common == gitdir:
        root = top
    else:
        from aos.core import location

        mapping = home() / "checkouts.json"
        location.check(mapping, location.mounts())
        try:
            value = load(mapping).get(str(common)) if mapping.exists() else None
            if value is not None and (
                not isinstance(value, str) or not Path(value).is_absolute() or "\x00" in value
            ):
                raise ValueError
        except ValueError:
            raise ValueError(f"Repair {mapping}. Expected an absolute checkout path.") from None
        if not value and common.name == ".git":
            return common.parent / ".aos/config"
        root = Path(value) if value else None
        if not root or not root.is_dir() or git_layout(root) != (common, common, root):
            raise ValueError(
                "Separate Git directory. Run aos project init in the primary checkout first."
            )
    return root / ".aos/config"


def check_pin(data, warn):
    if "aos" not in data:
        raise PinError("Missing aos pin. Run aos project init.")
    pin = project_pin(data["aos"])
    verdict = compatibility(pin, VERSION)
    status = f"pin {pin} · running {VERSION}"
    repair = "aos setup update" if pin.count(".") == 1 else f"aos setup update {pin}"
    if verdict == "incompatible":
        raise PinError(f"{status} · incompatible · {repair}", next=repair)
    if verdict == "compatible" and release(VERSION) != pin:
        warn(f"{status} · {repair}")


def pin_logging(path, data):
    project = label(data["id"])
    root = home() / "projects" / project
    if not root.is_dir() or root.resolve() != root or project not in load(home() / "projects.json"):
        return
    settings = {"level": "off"}
    for name in ("runtime.jsonc", "runtime.local.jsonc"):
        file = path / name
        if file.exists() and file.resolve() == file:
            log = load(file).get("log", {})
            validate_log(log)
            settings.update(log)
    return dict(directory=str(root), project={"id": project},
                runtime={"log": settings, "roles": {}})


def checkout(cwd, *, warn=None):
    layout = git_layout(cwd)
    return read_checkout(primary(cwd, layout=layout), warn=warn, layout=layout)


def read_checkout(path, *, warn=None, inspecting=None, layout=None, local_dir=None):
    local = (local_dir or path) / "runtime.local.jsonc"
    result = {"sources": {}}
    for layer, defaults in [("project", PROJECT), ("runtime", RUNTIME)]:
        values = result[layer] = {}
        merge(values, defaults, "built-in default", result["sources"], layer)
        files = [path / (layer + ".jsonc")]
        if layer == "runtime" and local.exists():
            files.append(local)
        for file in files:
            if inspecting:
                inspecting(file.name)
            if file.resolve() != file:
                raise ValueError("Linked config")
            data = load(file)
            if layer == "project" and VERSION and warn is not None:
                try:
                    check_pin(data, warn)
                except PinError as error:
                    # Even a future config schema must preserve the pin repair message.
                    try:
                        error.logging = pin_logging(path, data)
                    except (ValueError, OSError, KeyError, TypeError):
                        pass
                    raise
            validate(layer, data)
            merge(values, data, file, result["sources"], layer)
        validate(layer, values)
    if layout and result["runtime"]["telemetry"]["enabled"]:
        result["worktree"] = str(layout[2])
    return result


def printable(layers):
    def clean(data):
        if isinstance(data, dict):
            return {
                k: (
                    "[redacted]"
                    if re.search(
                        r"password|secret|token|api[_-]?key|authorization", k, re.I
                    )
                    else clean(v)
                )
                for k, v in data.items()
            }
        if isinstance(data, list):
            return [clean(v) for v in data]
        return data

    result = clean(dict(layers)) | {"sources": layers["sources"]}
    if VERSION and "-fork." in VERSION:
        result["running"] = VERSION
        result["sources"] = result["sources"] | {"running": "launcher"}
    return result


def inside(path, prefix):
    return path == prefix or path.startswith(prefix + ".")


def select(layers, prefixes):
    """Keep the settings at or below the given paths, and their sources."""
    if not prefixes:
        return layers
    data = {k: v for k, v in layers.items() if k != "sources"}
    known = {}

    # A key can contain a dot. One written path can name several settings.
    def walk(values, keys=()):
        for key, value in values.items():
            at = (*keys, key)
            known.setdefault(".".join(at), []).append((at, value))
            if isinstance(value, dict):
                walk(value, at)

    walk(data)
    for prefix in prefixes:
        if prefix not in known:
            parent = prefix
            while parent and parent not in known:
                parent = parent.rpartition(".")[0]
            below = known[parent][0][1] if parent else data
            names = ", ".join(below) if isinstance(below, dict) else ""
            raise Failure(
                "USAGE",
                message=f"Unknown setting {prefix}. Nearest: {parent or 'top level'}" + (f" ({names})" if names else ""),
                next="aos config" + (" " + shlex.quote(parent) if parent else ""),
            )

    chosen = [at for prefix in prefixes for at, _ in known[prefix]]
    kept = set()

    def pick(values, keys=(), whole=False):
        result = {}
        for key, value in values.items():
            at = (*keys, key)
            take = whole or at in chosen
            if take or any(c[:len(at)] == at for c in chosen):
                kept.add(".".join(at))
                result[key] = pick(value, at, take) if isinstance(value, dict) else value
        return result

    result = pick(data)
    # A source can belong to an object above the selected path, or to a key inside a redacted object.
    return result | {"sources": {
        k: v for k, v in layers["sources"].items()
        if (k in kept or k not in known) and any(inside(k, p) or inside(p, k) for p in prefixes)
    }}


def text(layers, compact=False):
    """Name each source once, with its settings below it. Compact output counts defaults instead."""
    groups = {}
    hidden = 0

    def add(values, parent="", above=None):
        nonlocal hidden
        for key, value in values.items():
            path = parent + key
            source = layers["sources"].get(path, above)
            if not source and value == "[redacted]":
                # Redaction replaced an object. Its sources belong to the keys inside it.
                source = " + ".join(dict.fromkeys(v for k, v in layers["sources"].items() if inside(k, path)))
            if value and isinstance(value, dict):
                add(value, path + ".", source)
            else:
                # Files have absolute paths. Top-level values identify this machine and checkout.
                # A post can be public by default, so the reader must see that.
                if compact and parent not in ("", "project.visibility.") and not (source or "").startswith("/"):
                    hidden += 1
                    continue
                source = source or (
                    "this checkout" if path == "worktree"
                    else "empty, source not recorded" if value in ({}, "[redacted]") else "adapter default"
                )
                groups.setdefault(source, []).append(f"  {path} = {json.dumps(value, ensure_ascii=False)}")

    add({k: v for k, v in layers.items() if k != "sources"})
    result = [line for source, lines in groups.items() for line in (source, *lines)]
    if hidden:
        result.append(f"{hidden} more settings are defaults or empty. Show them: aos config --verbose")
    return "\n".join(result)
