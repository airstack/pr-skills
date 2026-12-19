"""Review requirements and carry decisions from trusted policy (design §4, §6).

Policy comes from the trusted target configuration only, never from the PR
checkout. Repository hooks run from the approved snapshot under a deadline.
Missing inputs leave coverage uncertain. Nothing here writes or dispatches.
"""

import json
import os
import re
import subprocess
from hashlib import sha256
from weakref import WeakKeyDictionary

from aos.core import catalog
from aos.forge import ForgeError
from aos.native import accounts
from aos.native.accounts import trusted
from aos.observe import trace

SHA = re.compile("[0-9a-f]{40}(?:[0-9a-f]{24})?")
KIND = re.compile(r"[a-z][a-z0-9-]{0,31}")
TEXT = 500
COLD = frozenset({"security", "cold"})
ORDER = {"carry": 0, "unknown": 1, "delta": 2, "full": 3}
FINAL = {"security": {"effort": "high", "phase": "cold", "scope": "full"}}
DEFAULT = {
    "requireSignoff": False,
    "require": {"regular": 1},
    "rules": [
        {
            "labels": ["security"],
            "require": {"security": 1},
            "reason": "security label",
        }
    ],
    "final": FINAL,
    "boundaries": {},
    "cold_sensitive": [],
    "hook_timeout": 10,
}

_memo = WeakKeyDictionary()


class PolicyError(ValueError):
    pass


def _account_warning(shared):
    """Probe local gh logins once each. Never echo a login, token or error text."""
    mapping = catalog.get(shared, "forge.accounts") or {}
    mapping = mapping.get("github", mapping)
    logins = set(mapping.get("roles", {}).values())
    if "default" in mapping:
        logins.add(mapping["default"])
    missing = 0
    for login in sorted(logins):
        try:
            accounts.github_environment({"forge": {"accounts": {"default": login}}})
        except accounts.AccountError:
            missing += 1
    if missing:
        return (
            f"Unavailable GitHub logins in forge.accounts: {missing}. "
            "Check gh auth status for github.com and configure the missing logins "
            "before publishing."
        )
    return None


def trusted_warning(root, directory):
    """Diagnose the same local snapshot used by scoped commands before publication."""
    snapshot = trusted(root, with_directory=True)
    if snapshot is None:
        # Distinguish an unresolved default branch from an unreadable config.
        try:
            subprocess.run(
                [
                    "git",
                    "--no-replace-objects",
                    "rev-parse",
                    "--verify",
                    "refs/remotes/origin/HEAD^{commit}",
                ],
                cwd=root,
                check=True,
                timeout=2,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
            )
        except (OSError, subprocess.SubprocessError):
            return (
                "Trusted policy unavailable because origin/HEAD cannot be resolved. "
                "Run git fetch origin and git remote set-head origin --auto, then repeat setup doctor."
            )
    else:
        location, shared = snapshot
        if location != directory:
            return (
                "Trusted installation path differs from this checkout. "
                "Check AOS_DIR and .aos.env against origin/HEAD, then repeat setup doctor."
            )
        try:
            catalog.effective(shared, {}, {})
            settings(shared)
        except (ValueError, TypeError):
            pass
        else:
            return _account_warning(shared)
    return (
        "Trusted policy at origin/HEAD is missing or invalid. Check .aos.env and "
        f"{directory}/config/config.jsonc, validate with aos config validate, "
        "publish the shared files on the default branch and run git fetch origin."
    )


# Configuration


def _counts(value, where):
    if not isinstance(value, dict):
        raise PolicyError(f"{where} must map requirement to count")
    for kind, count in value.items():
        if not KIND.fullmatch(kind) or type(count) is not int or not 0 <= count <= 9:
            raise PolicyError(f"{where}: invalid {kind!r}")
    return dict(value)


def _strings(value, where):
    if not isinstance(value, list) or not all(
        isinstance(v, str) and 0 < len(v) <= 200 for v in value
    ):
        raise PolicyError(f"{where} must be a list of strings")
    return list(value)


def _text(value, where):
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > TEXT:
        raise PolicyError(f"{where} must be short text")
    return value


def _rule(row, index):
    where = f"review.rules[{index}]"
    if not isinstance(row, dict) or set(row) - {
        "paths",
        "labels",
        "targets",
        "require",
        "reason",
        "guide",
    }:
        raise PolicyError(f"{where} has unknown keys")
    match = {
        k: _strings(row[k], f"{where}.{k}")
        for k in ("paths", "labels", "targets")
        if k in row
    }
    if not match:
        raise PolicyError(f"{where} needs paths, labels or targets")
    return {
        **match,
        "require": _counts(row.get("require"), f"{where}.require"),
        "reason": _text(row.get("reason"), f"{where}.reason") or "matched rule",
        "guide": _text(row.get("guide"), f"{where}.guide"),
    }


def settings(config):
    """Validate the review section. Unknown keys are errors, not silent no-ops."""
    review = (config or {}).get("review", {}) if isinstance(config, dict) else {}
    if not isinstance(review, dict) or set(review) - set(DEFAULT):
        raise PolicyError("review has unknown keys")
    result = json.loads(json.dumps(DEFAULT))
    result["rules"] = [_rule(r, i) for i, r in enumerate(result["rules"])]
    if "requireSignoff" in review:
        if not isinstance(review["requireSignoff"], bool):
            raise PolicyError("review.requireSignoff must be a boolean")
        result["requireSignoff"] = review["requireSignoff"]
    if "require" in review:
        result["require"] = _counts(review["require"], "review.require")
    if "rules" in review:
        if not isinstance(review["rules"], list):
            raise PolicyError("review.rules must be a list")
        result["rules"] = [_rule(r, i) for i, r in enumerate(review["rules"])]
    if "final" in review:
        final = review["final"]
        if not isinstance(final, dict):
            raise PolicyError("review.final must be an object")
        result["final"] = {}
        for kind, row in final.items():
            if not KIND.fullmatch(kind) or not isinstance(row, dict):
                raise PolicyError(f"review.final.{kind} is invalid")
            allowed = {"effort", "phase", "scope"}
            if set(row) - allowed or not all(
                isinstance(v, str) and KIND.fullmatch(v) for v in row.values()
            ):
                raise PolicyError(f"review.final.{kind} is invalid")
            result["final"][kind] = dict(row)
    if "boundaries" in review:
        value = review["boundaries"]
        if not isinstance(value, dict) or not all(
            k == "*" or KIND.fullmatch(k) for k in value
        ):
            raise PolicyError("review.boundaries must map requirement to paths")
        result["boundaries"] = {
            k: _strings(v, f"review.boundaries.{k}") for k, v in value.items()
        }
    if "cold_sensitive" in review:
        result["cold_sensitive"] = _strings(
            review["cold_sensitive"], "review.cold_sensitive"
        )
    if "hook_timeout" in review:
        value = review["hook_timeout"]
        if type(value) not in (int, float) or not 0 < value <= 60:
            raise PolicyError("review.hook_timeout must be 1 to 60 seconds")
        result["hook_timeout"] = value
    return result


def _glob(pattern):
    out, i = [], 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out))


def matches(patterns, paths):
    compiled = [_glob(p) for p in patterns]
    return sorted(p for p in paths if any(c.fullmatch(p) for c in compiled))


# Local Git, read-only and offline


def _git(root, *args, text=True):
    try:
        out = subprocess.run(
            ["git", "--no-replace-objects", *args],
            cwd=root,
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1"},
            capture_output=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode:
        return None
    return out.stdout.decode(errors="replace") if text else out.stdout


def _have(root, *shas):
    return all(
        SHA.fullmatch(s or "")
        and _git(root, "cat-file", "-e", s + "^{commit}") is not None
        for s in shas
    )


def _names(root, spec):
    out = _git(
        root, "diff", "--no-ext-diff", "--no-renames", "--name-only", "-z", spec, "--"
    )
    return None if out is None else sorted(p for p in out.split("\0") if p)


def _fork(root, base, head):
    out = _git(root, "merge-base", base, head)
    return out.strip() if out else None


def _patch(root, base, head):
    """Paths, modes and content of the change. Hunk positions and blob ids drop out."""
    fork = _fork(root, base, head)
    if not fork:
        return None
    out = _git(
        root,
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--no-renames",
        "--binary",
        "--full-index",
        "-U0",
        fork,
        head,
        "--",
        text=False,
    )
    if out is None:
        return None
    lines = []
    for line in out.split(b"\n"):
        if line.startswith(b"index "):
            mode = line.split(b" ")[2:]
            line = b"index " + b" ".join(mode)
        elif line.startswith(b"@@ "):
            line = b"@@"
        lines.append(line)
    return b"\n".join(lines)


# Facts


def _root(api):
    return api.client.root


def changed(api, pr):
    """Both sides of renames. Prefer local objects. Fall back to forge paths."""
    root = _root(api)
    if _have(root, pr.base, pr.head):
        names = _names(root, f"{pr.base}...{pr.head}")
        if names is not None:
            return {"paths": names, "complete": True, "source": "git"}
    try:
        rows = api.paths(pr)
        return {
            "paths": sorted(set(rows.items)),
            "complete": rows.complete,
            "source": "forge",
        }
    except Exception:  # noqa: BLE001 - forge outage leaves coverage uncertain
        return {"paths": [], "complete": False, "source": "unavailable"}


def _facts(api, pr, paths):
    return {
        "repository": api.repository.name,
        "pr": pr.number,
        "head": pr.head,
        "base": pr.base,
        "target": pr.target,
        "labels": sorted(pr.labels),
        "paths": paths["paths"],
        "paths_complete": paths["complete"],
    }


def _state(api):
    from . import policy_hooks

    if api not in _memo:
        config = trusted(_root(api))
        warnings = []
        if config is None:
            warnings.append("Trusted policy unavailable. Using built-in review policy.")
        try:
            rules = settings(config)
        except PolicyError as exc:
            warnings.append(
                f"Invalid trusted review policy ({exc}). Using built-in review policy."
            )
            rules = settings({})
        if warnings:
            warnings.append(
                "Could not verify review.requireSignoff. Using advisory defaults."
            )
        revision = sha256(
            json.dumps([rules, policy_hooks.digest()], sort_keys=True).encode()
        ).hexdigest()[:16]
        configured = isinstance(config, dict) and isinstance(config.get("review"), dict)
        _memo[api] = {
            "base": "config"
            if configured and "require" in config["review"] and not warnings
            else "built-in",
            "settings": rules,
            "revision": revision,
            "warnings": warnings,
            "uncertain": bool(warnings),
            "describe": {},
            "issues": {},
            "carry": {},
        }
    return _memo[api]


def review_issues(api, pr):
    """Reuse the linked issue reads from policy evaluation in this invocation."""
    from .issues import _intent

    try:
        _, refs, closes = _intent(getattr(pr, "body", ""))
    except ValueError:
        return {"inspect": f"aos pr issues {pr.number}"}
    issues = _state(api)["issues"]
    rows = []
    for n in sorted(closes) + sorted(refs - closes):
        if len(rows) == 6:
            rows.append(
                {
                    "remaining": len(refs | closes) - 6,
                    "inspect": f"aos pr issues {pr.number}",
                }
            )
            break
        issue = issues.get(n)
        row = {"number": n, "intent": "refs" if n in refs else "closes"}
        if issue:
            row.update(title=issue.title, body=issue.body[:1000])
        if not issue or len(issue.body) > 1000:
            row["inspect"] = f"aos issue view {n}"
        rows.append(row)
    return rows


# Requirements


def _apply(current, change, source, reason, guide, decisions):
    for kind, count in change.items():
        before = current.get(kind, 0)
        if count == before:
            continue
        current[kind] = max(before, count) if source.startswith("rule") else count
        if current[kind] != before:
            decisions.append(
                {
                    "requirement": kind,
                    "from": before,
                    "to": current[kind],
                    "source": source,
                    "reason": reason,
                    **({"guide": guide} if guide else {}),
                }
            )


def _hook_requirements(answer):
    if answer is None:
        return None
    if not isinstance(answer, dict) or set(answer) - {"require", "reason", "guide"}:
        raise PolicyError("invalid hook answer")
    return (
        _counts(answer.get("require", {}), "hook require"),
        _text(answer.get("reason"), "hook reason") or "repository policy",
        _text(answer.get("guide"), "hook guide"),
    )


def describe(api, pr):
    """One decision for ready, status, briefs, report, watch and landing.

    Keys: requirements, decisions, final, warnings, uncertain and details.
    details.carry lists carry decisions already made for the current head.
    """
    state = _state(api)
    key = (
        pr.number,
        pr.head,
        pr.base,
        pr.target,
        tuple(sorted(pr.labels)),
        getattr(pr, "body", ""),
    )
    if key not in state["describe"]:
        state["describe"][key] = _describe(api, pr, state)
    core = state["describe"][key]
    carried = [d for d in state["carry"].values() if d["current"] == pr.head]
    return {**core, "details": {**core["details"], "carry": carried}}


def _describe(api, pr, state):
    from . import policy_hooks

    rules = state["settings"]
    warnings = list(state["warnings"])
    uncertain = state["uncertain"]
    paths = changed(api, pr)
    if not paths["complete"]:
        uncertain = True
        warnings.append(
            "Changed paths incomplete. Path-based requirements are uncertain."
        )
    from .issues import _intent

    labels = set(pr.labels)
    linked = {}
    try:
        _, refs, closes = _intent(getattr(pr, "body", ""))
    except ValueError:
        uncertain = True
        warnings.append("Issue links ambiguous. Check linked review policy.")
    else:
        for number in sorted(refs | closes):
            try:
                issue = api.issue(number)
                state["issues"][number] = issue
                linked[number] = sorted(issue.labels)
                labels.update(linked[number])
            except ForgeError:
                uncertain = True
                warnings.append(f"Labels for #{number} unavailable.")
    current = {}
    decisions = []
    _apply(current, rules["require"], state["base"], "default review", "", decisions)
    for index, rule in enumerate(rules["rules"]):
        hit = []
        if "labels" in rule:
            hit.append(bool(set(rule["labels"]) & labels))
        if "targets" in rule:
            hit.append(pr.target in rule["targets"])
        found = []
        if "paths" in rule:
            found = matches(rule["paths"], paths["paths"])
            hit.append(bool(found))
        if all(hit):
            reason = rule["reason"] + (
                f" ({', '.join(found[:3])}{'…' if len(found) > 3 else ''})"
                if found
                else ""
            )
            _apply(
                current,
                rule["require"],
                f"rule {index}",
                reason,
                rule["guide"],
                decisions,
            )
    facts = {**_facts(api, pr, paths), "linked_issues": linked}
    plugins = []
    for hook in policy_hooks.hooks(policy_hooks.REQUIREMENTS):
        proposal = {"require": dict(current)}
        answer, failure = policy_hooks.run(
            hook,
            policy_hooks.REQUIREMENTS,
            facts,
            proposal,
            api,
            timeout=rules["hook_timeout"],
        )
        try:
            parsed = None if failure else _hook_requirements(answer)
        except PolicyError:
            failure = "invalid"
        plugins.append({"provider": hook.provider, "result": failure or "ok"})
        trace.event(
            "policy.hook.requirements", provider=hook.provider, result=failure or "ok"
        )
        if failure:
            uncertain = True
            warnings.append(
                f"Requirements hook {hook.provider} {failure}. Coverage unknown for its scope. Showing built-in requirements."
            )
        elif parsed:
            _apply(
                current,
                parsed[0],
                f"plugin {hook.provider}",
                parsed[1],
                parsed[2],
                decisions,
            )
    required = {k: v for k, v in current.items() if v > 0}
    trace.event("policy.requirements", count=len(required))
    final = {k: dict(v, final=True) for k, v in rules["final"].items() if k in required}
    result = {
        "requirements": required,
        "requireSignoff": rules["requireSignoff"],
        "decisions": decisions,
        "final": final,
        "warnings": warnings,
        "uncertain": uncertain,
        "details": {
            "policy": state["revision"],
            "extensions": policy_hooks.digest() or None,
            "paths": {k: paths[k] for k in ("complete", "source")}
            | {"count": len(paths["paths"])},
            "plugins": plugins,
        },
    }
    return result


def requirements(api, pr):
    return dict(describe(api, pr)["requirements"])


# Carry


def boundary(kind, settings_, paths):
    declared = settings_["boundaries"].get(kind) or settings_["boundaries"].get("*")
    if declared:
        return declared, "declared"
    inferred = set()
    for path in paths:
        top, sep, _ = path.partition("/")
        inferred.add(top + "/**" if sep else path)
    return sorted(inferred), "inferred"


def _builtin(api, pr, previous, kind, old_base, rules):
    root = _root(api)
    cold = kind in COLD and kind not in rules["cold_sensitive"]
    if not SHA.fullmatch(previous or "") or not SHA.fullmatch(old_base or ""):
        return "unknown", "reviewed revision or base unrecorded"
    if previous == pr.head and old_base == pr.base:
        return "carry", "same revision"
    if not _have(root, previous, old_base, pr.head, pr.base):
        return (
            "unknown",
            "missing local objects; fetch the reviewed and current revisions",
        )
    old, new = _patch(root, old_base, previous), _patch(root, pr.base, pr.head)
    if old is None or new is None:
        return "unknown", "cannot compare the reviewed and current patch"
    if old != new:
        if _git(root, "merge-base", "--is-ancestor", previous, pr.head) is not None:
            return "delta", f"author change {previous[:7]} → {pr.head[:7]}"
        return "delta", "rewritten or conflict-resolved patch; review the resolution"
    if old_base == pr.base:
        return "carry", f"same patch {previous[:7]} → {pr.head[:7]}"
    if _git(root, "merge-base", "--is-ancestor", old_base, pr.base) is None:
        return "unknown", "target history rewritten since review"
    moved = _names(root, f"{old_base}..{pr.base}")
    mine = _names(root, f"{pr.base}...{pr.head}")
    if moved is None or mine is None:
        return "unknown", "cannot list target changes"
    patterns, how = boundary(kind, rules, mine)
    inside = matches(patterns, moved)
    if not inside:
        return (
            "carry",
            f"same patch {previous[:7]} → {pr.head[:7]}; unrelated target movement ({how} boundary)",
        )
    sample = ", ".join(inside[:3]) + ("…" if len(inside) > 3 else "")
    if cold:
        return (
            "carry",
            f"same patch; target moved inside {how} boundary ({sample}); cold approval retained",
        )
    return (
        "delta",
        f"target moved inside {how} boundary ({sample}); review the base delta",
    )


def _hook_carry(answer):
    if answer is None:
        return None
    if (
        not isinstance(answer, dict)
        or set(answer) - {"action", "reason", "scope"}
        or answer.get("action") not in ORDER
    ):
        raise PolicyError("invalid hook answer")
    return (
        answer["action"],
        _text(answer.get("reason"), "hook reason") or "repository policy",
        _text(answer.get("scope"), "hook scope"),
    )


def carry_decision(api, pr, previous_head, kind, old_base=None):
    """Return the full decision for one requirement's earlier evidence."""
    from . import policy_hooks

    state = _state(api)
    rules = state["settings"]
    key = (pr.number, pr.head, pr.base, previous_head, old_base, kind)
    if key in state["carry"]:
        return state["carry"][key]
    action, reason = _builtin(api, pr, previous_head, kind, old_base, rules)
    decision = {
        "requirement": kind,
        "reviewed": previous_head,
        "current": pr.head,
        "action": action,
        "reason": reason,
        "source": "built-in",
    }
    hooks = policy_hooks.hooks(policy_hooks.CARRY)
    if hooks:
        facts = {
            **_facts(api, pr, changed(api, pr)),
            "requirement": kind,
            "reviewed_head": previous_head,
            "reviewed_base": old_base,
        }
        chosen = []
        for hook in hooks:
            answer, failure = policy_hooks.run(
                hook,
                policy_hooks.CARRY,
                facts,
                {"action": action, "reason": reason},
                api,
                timeout=rules["hook_timeout"],
            )
            try:
                parsed = None if failure else _hook_carry(answer)
            except PolicyError:
                failure = "invalid"
            trace.event(
                "policy.hook.carry", provider=hook.provider, result=failure or "ok"
            )
            if failure or (parsed and parsed[0] == "unknown"):
                decision.setdefault("warnings", []).append(
                    f"Carry hook {hook.provider} {failure or 'uncertain'}. Coverage unknown for {kind}. Showing built-in recommendation."
                )
            elif parsed:
                chosen.append((ORDER[parsed[0]], hook.provider, parsed))
        if chosen:
            # Repository hooks supersede defaults. Disagreeing hooks resolve to the more thorough read.
            _, provider, (act, why, scope) = max(chosen)
            if len({c[2][0] for c in chosen}) > 1:
                decision.setdefault("warnings", []).append(
                    "Carry hooks disagree: "
                    + "; ".join(f"{p} {a[0]} ({a[1]})" for _, p, a in chosen)
                )
            decision.update(
                action=act, reason=why, source=f"plugin {provider}", builtin=action
            )
            if scope:
                decision["scope"] = scope
    decision["carry"] = decision["action"] == "carry"
    source = "built-in" if decision["source"] == "built-in" else "plugin"
    trace.event("policy.carry", action=decision["action"], source=source)
    state["carry"][key] = decision
    return decision


def carry(api, pr, previous_head, kind, old_base=None):
    return carry_decision(api, pr, previous_head, kind, old_base)["carry"]
