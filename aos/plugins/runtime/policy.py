"""Load only the policy and local machine data used by the requested role."""

import re
from datetime import UTC, datetime
from decimal import Decimal
from hashlib import sha256
from typing import get_args

import msgspec

from aos.core import jsonc, layout
from aos.core.api import Name, Refused, encode
from aos.core.local_config import primary
from aos.core.registry import digest

from .contracts import Limits, Policy, Role

READS = {"review-reader", "security-reader", "reader", "security-slice", "council"}
ALIASES = {
    "owner": "review-owner",
    "reviewer": "review-reader",
    "security-review": "security-lead",
    "security-reviewer": "security-reader",
}
CATALOG = {
    f"claude-{model}": {
        "vendor": "anthropic",
        "tier": tier,
        "aliases": [model.split("-")[0]],
    }
    for model, tier in (
        ("fable-5-2", "top"),
        ("opus-5-5", "top"),
        ("sonnet-5-5", "mid"),
        ("haiku-5-5", "fast"),
    )
}
VENDORS = {"claudeAgent": "anthropic", "claude": "anthropic", "codex": "openai"}
MULTI = {"cursor", "grok", "antigravity"}
ROUTE_KEYS = ("models", "need", "effort", "via", "differFrom")


def role_key(name):
    if name == "pr-reviewer":
        raise Refused("runtime.ambiguous_reader")
    name = name.removeprefix("pr-")
    key = ALIASES.get(name, name)
    if key not in get_args(Role):
        raise Refused("runtime.invalid_role")
    return key


def read(root, name):
    try:
        home = root.parent
        directory = (
            primary(home) / layout.directory(primary(home)) / "config"
            if home.name == ".git"
            or (root.name == "aos" and (home / "pr-skills-primary").exists())
            else root / "config"
        )
        file = directory / name
        if file.is_symlink() or not file.is_file():
            raise ValueError
        with file.open("rb") as source:
            raw = source.read(1_048_577)
        if len(raw) <= 1_048_576:
            data = jsonc.loads(raw)
            if (
                isinstance(data, dict)
                and type(data.get("schema", 1)) is int
                and data.get("schema", 1) == 1
            ):
                return data
    except (ValueError, OSError):
        pass
    raise Refused(
        "runtime.invalid_policy"
        if name == "config.jsonc"
        else "runtime.invalid_machine"
    )


def tokens(value):
    if type(value) is int and 0 < value < 2**63:
        return value
    match = re.fullmatch(r"\s*(\d{1,10}(?:\.\d{1,6})?)\s*([kKmM]?)\s*", str(value))
    if match:
        count = Decimal(match[1]) * {"": 1, "k": 1000, "m": 1000000}[match[2].lower()]
        if count > 0 and count == int(count):
            return int(count)
    raise Refused("runtime.invalid_compaction")


def limits(policy, role):
    values = {
        "compactAt": "250k" if role == "review-owner" else "150k",
        "autoCompact": False,
    }
    for key in ("*", role):
        values.update(policy.get("compaction", {}).get(key, {}))
        values.update(policy.get("roles", {}).get(key, {}).get("compaction", {}))
    at = tokens(values["compactAt"])
    maximum = tokens(values.get("compactMax", (at * 6 + 4) // 5))
    if maximum <= at or type(values["autoCompact"]) is not bool:
        raise Refused("runtime.invalid_compaction")
    return Limits(at, maximum, values["autoCompact"])


def _entry(policy, role):
    keys = [role]
    if role == "security-reader":
        keys.append("review-reader")
    keys.append("*")
    for key in keys:
        item = policy.get("roles", {}).get(key, {})
        if "models" in item:
            return {field: item[field] for field in ROUTE_KEYS if field in item}
    return {
        "models": ["@top"],
        "effort": "medium",
        "need": "all" if role in ("council", "security-slice") else "first",
    }


def _catalog(policy, machine):
    catalog = dict(CATALOG)
    for layer in (policy, machine):
        for model, definition in layer.get("catalog", {}).items():
            catalog[model] = {**catalog.get(model, {}), **definition}
    aliases = {}
    for model, definition in catalog.items():
        for alias in definition.get("aliases", ()):
            if alias in catalog or aliases.setdefault(alias, model) != model:
                raise Refused("runtime.ambiguous_alias")
    return catalog, aliases


def _blocked(block):
    until = block.get("until")
    return not until or datetime.fromisoformat(until) > datetime.now(UTC)


def _enabled(instance, model, aliases):
    if instance.get("enabled", True) is not True:
        return False
    for key, block in instance.get("unusable", {}).items():
        if aliases.get(key, key) == model and _blocked(block):
            return False
    return True


def _options(instance, model, aliases, machine):
    options = machine.get("options", {})
    values = options.get(f"{instance}/{model}")
    if values is None:
        values = next(
            (
                value
                for key, value in options.items()
                if key.startswith(instance + "/")
                and aliases.get(key.split("/", 1)[1]) == model
            ),
            {"effort": "{effort}"},
        )
    allowed = {
        "effort",
        "reasoning_effort",
        "reasoningEffort",
        "fastMode",
        "contextWindow",
        "thinking",
        "serviceTier",
        "speed",
    }
    if set(values) - allowed or any(
        isinstance(v, str) and not re.fullmatch(r"[a-zA-Z0-9_.:{}-]{1,64}", v)
        for v in values.values()
    ):
        raise Refused("runtime.unsupported_options")
    return values


def _substitutes(machine, aliases, role, revision):
    approved = {}
    for item in machine.get("approvals", ()):
        if item["role"] != role or item["roleHash"] != revision:
            continue
        if item.get("until") and datetime.fromisoformat(item["until"]) <= datetime.now(
            UTC
        ):
            continue
        wanted = aliases.get(item["wanted"], item["wanted"])
        approved[wanted] = aliases.get(item["use"], item["use"])
    return approved


def _routes(machine, catalog, aliases, proxy, via, harness):
    if harness:
        sources = {
            harness: {
                "driver": harness,
                "models": machine.get("harnessModels", {}).get(harness, []),
            }
        }
    else:
        sources = machine.get("instances", {})
    rows = []
    notes = set()
    for instance, info in sources.items():
        driver = info["driver"]
        names = (instance, driver, "claude" if driver == "claudeAgent" else driver)
        rank = next((i for i, key in enumerate(via) if key in names), len(via))
        for candidate in info["models"]:
            raw = candidate["model"] if harness else candidate
            model = aliases.get(raw, raw)
            vendor = catalog.get(model, {}).get("vendor")
            if not _enabled(info, model, aliases) or (
                harness
                and candidate.get("unusable")
                and _blocked(candidate["unusable"])
            ):
                notes.add("disabled")
                continue
            if proxy is not True and (
                info.get("tag") == "proxy"
                or (vendor and driver not in MULTI and VENDORS.get(driver) != vendor)
            ):
                notes.add("proxy_excluded")
                continue
            if harness:
                options = {"slug": candidate.get("slug", model)}
                efforts = candidate.get("efforts", [])
            else:
                options = _options(instance, model, aliases, machine)
                efforts = []
            rows.append(
                (
                    rank,
                    {
                        "instance": instance,
                        "model": model,
                        "vendor": vendor,
                        "driver": driver,
                        "options": options,
                        "efforts": efforts,
                        "via": "harness" if harness else "t3",
                    },
                )
            )
    return [row for _, row in sorted(rows, key=lambda item: item[0])], notes


def resolve(root, name, harness=None):
    return compile_policy(
        read(root, "config.jsonc"), read(root, "config.local.jsonc"), name, harness
    )


def compile_policy(policy, machine, name, harness=None):
    role = role_key(name)
    try:
        entry = _entry(policy, role)
        if not isinstance(entry["models"], list) or not entry["models"]:
            raise Refused("runtime.no_models")
        via = msgspec.convert(entry.get("via", []), tuple[Name, ...])
        catalog, aliases = _catalog(policy, machine)
        routes, notes = _routes(
            machine, catalog, aliases, policy.get("allowProxy"), via, harness
        )
        roles = policy.get("roles", {})
        if (
            role == "security-reader"
            and "models" not in roles.get(role, {})
            and "models" in roles.get("review-reader", {})
        ):
            notes.add("inherited_review_reader")
        models = []
        for model in entry["models"]:
            if model == "@top":
                models.extend(
                    r["model"]
                    for r in routes
                    if catalog.get(r["model"], {}).get("tier") == "top"
                )
            else:
                models.append(aliases.get(model, model))
        if not models:
            raise Refused("runtime.no_top_route")
        if role not in READS and entry.get("need") == "all":
            raise Refused("runtime.seat_requires_one_route")
        expected = machine.get("roleHashes", {}).get(role)
        revision = "sha256:" + sha256(encode(entry)).hexdigest()[:16]
        if expected and expected != revision:
            notes.add("policy_changed")
        return msgspec.convert(
            {
                "role": role,
                "revision": digest([entry, list(dict.fromkeys(models))]),
                "substitutes": _substitutes(machine, aliases, role, revision),
                "kind": "read" if role in READS else "seat",
                "models": list(dict.fromkeys(models)),
                "effort": entry.get("effort", "medium"),
                "need": entry.get("need", "first"),
                "differ": entry.get("differFrom"),
                "routes": routes,
                "limits": limits(policy, role),
                "notes": sorted(notes),
            },
            Policy,
        )
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise Refused("runtime.invalid_config") from exc
