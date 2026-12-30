"""Allowlisted launch facts. These never select or authorize an execution."""

import json
import re

from . import claims, scrub
from .seats import configured, value


def match(settings, request):
    model = request["model"]
    models = settings.get("models", [])
    result = dict(model="outside" if models or "model" in settings else "unconfigured")
    if model == settings.get("model"):
        result["model"] = "configured"
    elif model in models:
        result.update(model="alternative", index=models.index(model))
    if request.get("effort") is not None:
        result["effort"] = ("unconfigured" if "effort" not in settings else
                            "equal" if settings["effort"] == request["effort"] else "different")
    return result


def observe(tx, row, launch, stamp):
    current = tx.db.execute("""SELECT e.instance,e.dispatch,s.role FROM executions e
        JOIN seats s ON s.execution=e.id WHERE e.id=? AND s.id=?""",
        (row["execution"], row["seat"])).fetchone()
    if not current:
        return
    instance, data, role = current
    if not role:
        return  # seat start records the role's settings first. It skips an execution with facts.
    identity = json.loads(instance)
    if identity[4] or identity[5][1:] != [row["thread"]] or not claims.t3(identity[5][0]):
        return
    facts = json.loads(data) if data else {"role": role}
    selection = dict(model=value(launch["model"]), effort=None, observed_at=stamp)
    first = "requested" not in facts
    if first:
        request = facts["requested"] = selection | {"from": "t3", "provider": value(launch["providerInstanceId"])}
        facts["match"] = match(facts.get("configured", {}), request)
    else:
        request = facts["requested"]
        previous = request.get("latest", request)
        if request["from"] != "t3" or all(previous[k] == selection[k] for k in ("model", "effort")):
            return
        request["latest"] = selection
    tx.db.execute("UPDATE executions SET dispatch=? WHERE id=?", (json.dumps(facts), row["execution"]))
    if first:
        event = tx.event("seat.request_observed", row["seat"], seat=row["seat"],
                         execution=row["execution"], requested=request)
        event["execution"] = row["execution"]


def model_labels(facts):
    settings = facts.get("configured", {})
    requested = facts.get("requested", {})
    result = {}
    sources = {}
    for key in ("model", "effort"):
        if requested.get(key):
            result[key], sources[key] = requested[key], "request"
        elif key in settings:
            result[key], sources[key] = settings[key], "config"
    if sources:
        result["model_from"] = next(iter(sources.values()))
        if len(set(sources.values())) > 1:
            result.update(model_from="mixed", effort_from=sources["effort"])
    if "models" in settings:
        result["models"] = settings["models"]
    return result


def public_request(request):
    if not isinstance(request, dict) or request.get("from") != "t3":
        return {}
    result = {"from": "t3", "provider": value(request.get("provider"))}
    for key in ("first", "latest"):
        part = request if key == "first" else request.get(key)
        if not isinstance(part, dict):
            continue
        selection = dict(model=value(part.get("model")),
                         effort=value(part["effort"]) if part.get("effort") else None)
        if type(part.get("observed_at")) in (int, float):
            selection["observed_at"] = part["observed_at"]
        if key == "first":
            result.update(selection)
        else:
            result[key] = selection
    return result


def public_snapshot(facts):
    if not isinstance(facts, dict) or not isinstance(facts.get("role"), str):
        return {}
    result = {"role": value(facts["role"]), "delegated": facts.get("delegated") is True}
    if isinstance(facts.get("configured"), dict):
        settings = facts["configured"]
        cleaned = result["configured"] = configured(settings)
        sources = settings.get("sources", {})
        if isinstance(sources, dict):
            cleaned["sources"] = {k: sources[k] for k in cleaned if sources.get(k) in ("runtime", "runtime.local")}
    for name, pattern in (("parent", r"@[A-Za-z0-9_.-]{1,80}"), ("agent", r"[A-Za-z0-9_-]{1,64}")):
        label = facts.get(name)
        if isinstance(label, str) and re.fullmatch(pattern, label) and scrub(label) == label:
            result[name] = label
    if request := public_request(facts.get("requested")):
        result.update(requested=request, match=match(result.get("configured", {}), request))
    return result
