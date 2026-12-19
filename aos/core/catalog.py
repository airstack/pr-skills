"""Consumer configuration fields, layers and compatibility views.

The native telemetry path uses settings without importing the CLI or managed runtime.
"""

import os

LEGACY = {
    "AOS_EVENT_TAG": "telemetry.eventTag",
    "AOS_LOG_LEVEL": "telemetry.logLevel",
    "AOS_TELEMETRY": "telemetry.mode",
    "AOS_MACHINE_ALIAS": "machine.alias",
    "AOS_FLEET_ID": "machine.fleetId",
    "AOS_REPOSITORY": "repository",
    "AOS_SIGNATURE": "signatures.footer",
    "AOS_TAG_MODEL_FIELDS": "signatures.tagFields",
    "AOS_TAG_CONTRIBUTORS": "signatures.contributors",
}
LOCAL_MANAGED = frozenset(
    [
        "AOS_HISTORY",
        "AOS_REPORTS_DIR",
        "AOS_SESSION_REPORTS",
        "AOS_MACHINE_STALE_DAYS",
        "AOS_WORKTREE_ROOT",
    ]
)
MANAGED = LOCAL_MANAGED | frozenset(
    [
        "AOS_BASE_BRANCH",
        "AOS_CI_CHECKS_DEFAULT",
        "AOS_GATE_RUNNER",
        "AOS_GENERATED_CI",
        "AOS_GENERATED_EXCEPT",
        "AOS_GENERATED_INPUTS",
        "AOS_GENERATED_MATCH",
        "AOS_GENERATED_PATHS",
        "AOS_HEAVY_RECIPES",
        "AOS_KINDS",
        "AOS_MERGE_ASIS_CI",
        "AOS_MERGE_CI_JOBS",
        "AOS_MERGE_CI_START",
        "AOS_MERGE_CI_WORKFLOW",
        "AOS_MERGE_NOCI_PATHS",
        "AOS_MERGE_RISK_PATHS",
        "AOS_NOT_AREA",
        "AOS_PARKED",
        "AOS_PRIORITIES",
        "AOS_PROJECT",
        "AOS_REPORT_PUBLIC_NAME",
        "AOS_REVIEW_FINDINGS_ONLY",
        "AOS_SKILLS_UPSTREAM",
        "AOS_SUITE_STEP_PREFIX",
        "AOS_THREAD_TITLES",
        "AOS_UNSCHEDULED",
        "AOS_VERIFY_CMD",
    ]
)

# Type, default (None means absent), allowed layers, reader. S = shared,
# L = local, E = explicitly overridable, P = private even in local diagnostics.
FIELDS = {
    "schema": (int, 1, "SL", "setup"),
    "extensions.plugins": (list, [], "S", "extensions"),
    "extensions.replace": (dict, {}, "S", "extensions"),
    "telemetry.eventTag": (str, "default", "SLE", "observability"),
    "telemetry.mode": (str, "off", "SL", "collector"),
    "telemetry.logLevel": (str, "off", "SLE", "observability"),
    "telemetry.components": (dict, {}, "SL", "observability"),
    "machine.alias": (str, None, "LP", "observability"),
    "machine.fleetId": (str, None, "LP", "collector"),
    "repository": (str, None, "SLP", "observability"),
    "signatures.footer": (
        str,
        "– From {LABEL}",
        "S",
        "attribution",
    ),
    "signatures.reference": (str, "{LABEL}", "S", "public templates"),
    "signatures.contributors": (bool, True, "S", "attribution"),
    "signatures.tagFields": (
        list,
        ["runtime", "harness", "model", "effort"],
        "S",
        "attribution",
    ),
    "forge.accounts.default": (str, None, "SP", "native accounts"),
    # Leave both shapes absent so merging defaults never mixes account maps.
    "forge.accounts.roles": (dict, None, "SP", "native accounts"),
    "forge.accounts.github.default": (str, None, "SP", "GitHub accounts"),
    "forge.accounts.github.roles": (dict, None, "SP", "GitHub accounts"),
    "testBroker.enabled": (bool, False, "S", "test evidence"),
    "review": (dict, None, "S", "scoped policy"),
    "managed.environment": (dict, {}, "SLP", "managed operations"),
    "watch.unified": (bool, False, "SL", "managed watch"),
    "watch.timeout": (int, 1800, "SL", "managed watch"),
    "watch.batch.normal": (int, 10, "SL", "managed watch"),
    "watch.batch.low": (int, 300, "SL", "managed watch"),
    "watch.fallback": (bool, True, "SL", "managed watch"),
    "watch.fallbackAfter": (int, 120, "SL", "managed watch"),
    "roles": (dict, {}, "SL", "protocol and managed models"),
    "compaction": (dict, {}, "S", "managed models"),
    "allowProxy": (bool, False, "S", "managed models"),
    "catalog": (dict, {}, "SLP", "managed models"),
    "instances": (dict, {}, "LP", "managed models"),
    "approvals": (list, [], "LP", "managed models"),
    "options": (dict, {}, "LP", "managed models"),
    "roleHashes": (dict, {}, "LP", "managed models"),
    "discoveredAt": (str, None, "LP", "managed models"),
    "harnessModels": (dict, {}, "LP", "managed models"),
}


def _env(path):
    return "AOS_" + "".join(
        "_" if c == "." else ("_" if c.isupper() else "") + c.upper() for c in path
    )


NAMES = {_env(path): path for path in FIELDS}
if len(NAMES) != len(FIELDS):
    raise ValueError("configuration override collision")
OVERRIDES = {key: path for key, path in NAMES.items() if "E" in FIELDS[path][2]}


def get(data, path):
    for key in path.split("."):
        if not isinstance(data, dict) or key not in data:
            return None
        data = data[key]
    return data


def settings(data):
    """Produce internal string keys. Never pass this map to a child environment."""
    result = dict(get(data, "managed.environment") or {})
    for old, path in LEGACY.items():
        value = get(data, path)
        if value is None:
            continue
        if old == "AOS_TAG_MODEL_FIELDS":
            value = ",".join(value)
        if old == "AOS_TAG_CONTRIBUTORS":
            value = "yes" if value else "no"
        result[old] = value
    for key, value in (get(data, "telemetry.components") or {}).items():
        result["AOS_LOG_" + key.upper()] = value
    return result


def _strings(values):
    return all(isinstance(x, str) and x for x in values)


def _managed(key, local):
    if local:
        return key in LOCAL_MANAGED
    return key in MANAGED or (
        key.startswith("AOS_DOC_")
        and len(key) > 8
        and all(c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ_" for c in key[8:])
    )


def _role(value, local):
    if not isinstance(value, dict):
        return False
    allowed = {"requiredReads"}
    if not local:
        allowed.update(("models", "via", "need", "effort", "differFrom", "compaction"))
    if value.keys() - allowed:
        return False
    for key in ("models", "via", "requiredReads"):
        if key in value and (
            not isinstance(value[key], list) or not _strings(value[key])
        ):
            return False
    if not value.get("models", True) or value.get("need", "first") not in (
        "first",
        "all",
    ):
        return False
    if value.get("effort", "medium") not in (
        "minimal",
        "low",
        "medium",
        "high",
        "xhigh",
        "max",
    ):
        return False
    if "differFrom" in value and not _strings([value["differFrom"]]):
        return False
    limits = value.get("compaction", {})
    return (
        isinstance(limits, dict)
        and not limits.keys() - {"compactAt", "compactMax", "autoCompact"}
        and type(limits.get("autoCompact", False)) is bool
    )


def _models(definitions):
    seen = set(definitions)
    for model, entry in definitions.items():
        if (
            not model
            or not isinstance(entry, dict)
            or entry.keys() - {"aliases", "vendor", "tier"}
        ):
            return False
        if not _strings([entry[key] for key in ("vendor", "tier") if key in entry]):
            return False
        aliases = entry.get("aliases", [])
        if (
            type(aliases) is not list
            or not _strings(aliases)
            or seen.intersection(aliases)
        ):
            return False
        seen.update(aliases)
    return True


def _valid(path, value, local):
    if type(value) is not FIELDS[path][0]:
        return False
    if path == "schema":
        return value == 1
    if path.startswith("telemetry."):
        from aos.observe.settings import _VALID_LEVELS, _component, _tag

        if path == "telemetry.mode":
            return value in ("off", "shadow")
        if path == "telemetry.eventTag":
            return _tag(value)
        if path == "telemetry.logLevel":
            return value in _VALID_LEVELS
        return all(
            _component(k) and k != "level" and type(v) is str and v in _VALID_LEVELS
            for k, v in value.items()
        )
    if path == "managed.environment":
        return all(_managed(k, local) and type(v) is str for k, v in value.items())
    if path == "extensions.plugins":
        return _strings(value) and all(
            not p.startswith("/")
            and "\\" not in p
            and not {"", ".", ".."}.intersection(p.split("/"))
            for p in value
        )
    if path == "extensions.replace":
        return all(type(v) is list and _strings(v) for v in value.values())
    if path == "signatures.tagFields":
        return _strings(value) and set(value) <= {
            "runtime",
            "harness",
            "model",
            "effort",
            "machine",
        }
    if path.startswith("forge.accounts."):
        import re

        logins = [value] if path.endswith(".default") else value.values()
        return all(
            type(v) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]{0,38}", v)
            for v in logins
        )
    if path.startswith("watch.") and type(value) is int:
        return (0 if ".batch." in path else 1) <= value <= 86400
    if path == "roles":
        return all(name and _role(row, local) for name, row in value.items())
    if path == "catalog":
        return _models(value)
    if path in ("signatures.footer", "signatures.reference"):
        import re

        fields = {
            "LABEL",
            "SKILL",
            "RUNTIME",
            "HARNESS",
            "MODEL",
            "EFFORT",
            "AGENT_ID",
            "AGENT_SHORT",
            "LANE",
            "VERSION",
            "MACHINE",
        }
        clean = re.sub(
            r"\{([A-Z_]+)\}", lambda m: "" if m[1] in fields else m[0], value
        )
        return not any(
            token in clean for token in ("{", "}", "\n", "\r", "\0", "<!--", "-->")
        )
    return value != "" or path.startswith("signatures.")


def _walk(data, local, prefix=""):
    if not isinstance(data, dict):
        raise ValueError("expected a configuration object")  # noqa: TRY004
    for key, value in data.items():
        path = prefix + key
        if "." in key:
            raise ValueError(f"invalid dotted configuration key {path}")
        if path in FIELDS:
            if ("L" if local else "S") not in FIELDS[path][2]:
                raise ValueError(f"{path} disallowed in this layer")
            if not _valid(path, value, local):
                raise ValueError(f"invalid value for {path}")
        elif any(p.startswith(path + ".") for p in FIELDS):
            _walk(value, local, path + ".")
        else:
            raise ValueError(f"unknown setting {path}")


def validate(data, *, local=False):
    _walk(data, local)
    accounts = get(data, "forge.accounts") or {}
    if "github" in accounts and accounts.keys() & {"default", "roles"}:
        raise ValueError("Move both default and roles under forge.accounts.github")


def _put(data, path, value):
    *parents, key = path.split(".")
    for parent in parents:
        data = data.setdefault(parent, {})
    data[key] = value


def _merge(target, layer):
    for key, value in layer.items():
        if isinstance(value, dict):
            _merge(target.setdefault(key, {}), value)
        else:
            target[key] = list(value) if isinstance(value, list) else value


def defaults():
    result = {}
    for path, (_, value, _, _) in FIELDS.items():
        if value is not None:
            _put(
                result, path, value.copy() if isinstance(value, (list, dict)) else value
            )
    return result


def effective(shared, local, environ=None):
    result = defaults()
    for layer, is_local in ((shared, False), (local, True)):
        validate(layer, local=is_local)
        _merge(result, layer)
    if not _models(result["catalog"]):
        raise ValueError("conflicting aliases in merged catalog")
    # Local reading preferences may add to mandatory shared reads only.
    for role, entry in local.get("roles", {}).items():
        if "requiredReads" in entry:
            shared_reads = (
                shared.get("roles", {}).get(role, {}).get("requiredReads", [])
            )
            result["roles"][role]["requiredReads"] = list(
                dict.fromkeys(shared_reads + entry["requiredReads"])
            )
    if environ is None:
        environ = os.environ
    for key, path in OVERRIDES.items():
        if key in environ:
            if not _valid(path, environ[key], False):
                raise ValueError(f"invalid {key} override for {path}")
            _put(result, path, environ[key])
    return result


def starter():
    return """{{
  "schema": 1,
  // Runtime overrides for telemetry.eventTag and telemetry.logLevel
  // {} and {}
  "extensions": {{"plugins": []}},
  "roles": {{
    "review-reader": {{"models": ["@top"], "differFrom": "implementer"}}
  }}
}}
""".format(_env("telemetry.eventTag"), _env("telemetry.logLevel"))
