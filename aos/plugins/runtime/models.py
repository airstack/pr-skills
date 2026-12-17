"""Resolve a local route against current approvals, quota holds and prior PR choices."""

from typing import get_args

import msgspec

from aos.core.api import Refused

from .contracts import Effort

EFFORTS = get_args(Effort)


def _live(ctx, key):
    item = ctx.get(key)
    if item and item["expires_ms"] > ctx.now_ms:
        ctx.valid_until_ms = min(
            ctx.valid_until_ms or item["expires_ms"], item["expires_ms"]
        )
        return item
    return None


def _approval(role, lane):
    return f"runtime/approval/{role}/" + (f"lane/{lane}" if lane else "fleet")


def _avoid(instance, model=None):
    return "runtime/avoid/" + instance + ("/" + model if model else "")


def _usable(ctx, route):
    return not (
        _live(ctx, _avoid(route.instance))
        or _live(ctx, _avoid(route.instance, route.model))
    )


def _expiry(ctx, p):
    return ctx.now_ms + 60000 * p.minutes


def approve(ctx, p):
    policy = p.policy
    if not p.model and not p.effort:
        raise Refused("runtime.empty_override")
    if p.replace and (not p.model or p.replace not in policy.models):
        raise Refused("runtime.invalid_replacement")
    if policy.need == "all" and p.model and not p.replace:
        raise Refused("runtime.replacement_required")
    if policy.need == "all" and p.model in policy.models and p.model != p.replace:
        raise Refused("runtime.duplicate_model")
    if p.model and not any(
        route.model == p.model and _usable(ctx, route) for route in policy.routes
    ):
        raise Refused("runtime.unavailable_model")
    expires = _expiry(ctx, p)
    key = _approval(policy.role, p.lane)
    return _save(
        ctx,
        key,
        {
            "model": p.model,
            "replace": p.replace,
            "effort": p.effort,
            "revision": policy.revision,
            "reason": p.reason,
            "minutes": p.minutes,
        },
        expires,
    )


def _save(ctx, key, policy, expires):
    current = ctx.get(key) or {}
    if current.get("expires_ms", 0) > ctx.now_ms and all(
        current.get(k) == v for k, v in policy.items()
    ):
        return {"expires_ms": current["expires_ms"]}
    ctx.put(key, {**policy, "expires_ms": expires})
    return {"expires_ms": expires}


def avoid(ctx, p):
    return _save(
        ctx,
        _avoid(p.instance, p.model),
        {"minutes": p.minutes, "reason": p.reason},
        _expiry(ctx, p),
    )


def _choice(route, effort):
    opts = {
        k: v.replace("{effort}", effort) if isinstance(v, str) else v
        for k, v in route.options.items()
    }
    return {
        "model": route.model,
        "instance": route.instance,
        "via": route.via,
        "effort": effort,
        "options": opts,
    }


def choose(ctx, p, *, record):
    policy = p.policy
    lane = (ctx.get("seat/" + ctx.actor.seat) or {}).get("lane")
    notes = list(policy.notes)
    models = list(policy.models)
    effort = policy.effort
    for scope in [lane, None] if lane else [None]:
        override = _live(ctx, _approval(policy.role, scope))
        if not override or override["revision"] != policy.revision:
            continue
        if override["model"]:
            if policy.need == "all":
                models[models.index(override["replace"])] = override["model"]
            else:
                models = [override["model"]]
        effort = override["effort"] or effort
        notes.append("approved_override")
        break
    if p.effort and p.effort != effort:
        if not p.reason or EFFORTS.index(p.effort) > EFFORTS.index(effort) + 1:
            raise Refused("runtime.approval_required")
        effort = p.effort
        notes.append("dispatch_override")
    previous = (
        ctx.get(f"runtime/pick/{p.pr}/{policy.differ}")
        if policy.differ and p.pr
        else None
    )
    vendors = set((previous or {}).get("vendors", ()))
    selected, gaps = select_routes(policy, models, effort, notes, vendors, ctx)
    if record and selected and not gaps and p.pr:
        key = f"runtime/pick/{p.pr}/{policy.role}"
        value = {
            "models": [route.model for route in selected],
            "vendors": sorted({route.vendor for route in selected if route.vendor}),
            "effort": effort,
            "revision": policy.revision,
            "reason": p.reason,
        }
        if value != ctx.get(key):
            ctx.put(key, value)
    return {
        "role": policy.role,
        "kind": policy.kind,
        "revision": policy.revision,
        "limits": msgspec.to_builtins(policy.limits),
        "choices": [_choice(r, effort) for r in selected],
        "gaps": gaps,
        "notes": list(dict.fromkeys(notes)),
    }


def explain(ctx, p):
    return choose(ctx, p, record=False)


def pick(ctx, p):
    return choose(ctx, p, record=True)


def select_routes(policy, models, effort, notes, vendors=(), ctx=None):
    """File-only checks use the same choice rules without fleet exclusions."""
    candidates = {}
    for route in policy.routes:
        if route.model not in models and route.model not in policy.substitutes.values():
            continue
        if ctx is not None and not _usable(ctx, route):
            notes.append("avoided")
        elif route.efforts and effort not in route.efforts:
            notes.append("effort_unavailable")
        else:
            candidates.setdefault(route.model, route)
    if policy.need == "first" and vendors:
        models.sort(
            key=lambda m: (
                m not in candidates
                or not candidates[m].vendor
                or candidates[m].vendor in vendors
            )
        )
    selected, gaps = [], []
    reserved = set(models).intersection(candidates)
    for model in models:
        if model in candidates:
            selected.append(candidates[model])
            continue
        substitute = policy.substitutes.get(model)
        if (
            (policy.need == "all" or not reserved)
            and substitute in candidates
            and substitute not in reserved
        ):
            selected.append(candidates[substitute])
            reserved.add(substitute)
            notes.append("machine_approval")
        else:
            gaps.append(model)
    if policy.need == "first" and selected:
        selected = selected[:1]
        gaps = []
        if selected[0].model != models[0]:
            notes.append("fallback")
    if any(route.vendor in vendors for route in selected):
        notes.append("same_vendor")
    return selected, gaps
