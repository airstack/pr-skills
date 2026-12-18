"""Keep authority, independence evidence and duplicate suppression outside retention."""

from aos.core.api import Refused
from aos.core.identity import check_frozen
from aos.core.registry import digest


def ensure_clear(ctx, *keys):
    if any(ctx.get(key) for key in keys):
        raise Refused("retention.work_open")


def retired(ctx, sid, changes):
    key = "seat/" + sid
    seat = ctx.get(key)
    if not seat or seat["active"] or seat.get("lost"):
        raise Refused("retention.not_retired")
    check_frozen(ctx, sid)
    ensure_clear(ctx, "children/" + sid, "effects/seat/" + sid, "decisions/open/" + sid)
    assignment = ctx.get("assignment/" + sid)
    if assignment and assignment["phase"] != "released":
        raise Refused("retention.work_open")
    if (
        seat["role"] == "merger"
        and (ctx.get("landing/lease") or {}).get("merger") == sid
    ):
        raise Refused("retention.work_open")
    execution = seat["execution"]
    receiver = ctx.get("execution/" + execution) or {}
    address = receiver.get("route")
    fence = ctx.get("route/" + digest(address)) or {}
    if (
        not address
        or seat.get("route", address) != address
        or receiver.get("active") is not False
        or fence.get("active") is not False
        or receiver.get("seat") != sid
        or fence.get("seat") != sid
        or fence.get("execution") != execution
        or not receiver.get("evidence")
        or receiver["evidence"] != fence.get("evidence")
    ):
        raise Refused("retention.fence_required")
    # The same route remains fenced. Keep the identity and supervision chain even
    # after the PR is closed, as the implementer may still author another issue.
    compact = {
        k: v
        for k, v in seat.items()
        if k not in {"route", "model", "effort", "routing_verified"}
    }
    if compact != seat:
        changes[key] = compact
    compact_receiver = {
        k: v
        for k, v in receiver.items()
        if k not in {"native", "harness", "model", "effort"}
    }
    if receiver != compact_receiver:
        changes["execution/" + execution] = compact_receiver
    if ctx.get("watch-mode/execution/" + execution):
        changes["watch-mode/execution/" + execution] = None
    protocol = "protocol/" + execution
    if ctx.get(protocol) is not None:
        changes[protocol] = None


def landed(ctx, pr, changes):
    landing = ctx.get(f"landing/pr/{pr}") or {}
    observation = ctx.get(f"scheduler/pr/{pr}") or {}
    if (
        landing.get("phase") != "landed"
        or not landing.get("merge_sha")
        or observation.get("state") != "merged"
        or observation["head"] != landing["head"]
    ):
        raise Refused("retention.merge_required")
    if (ctx.get("landing/lease") or {}).get("pr") == pr:
        raise Refused("retention.work_open")
    ensure_clear(ctx, f"reservation/pr/{pr}", f"effects/pr/{pr}", f"freeze-pr/{pr}")
    key = f"review/{pr}"
    proof = f"retention/pr/{pr}"
    if any(
        ctx.pending(k)
        for k in (
            f"pr/{pr}",
            key,
            f"scheduler/change/{pr}",
            f"scheduler/change/{pr}/progress",
            f"landing/pr/{pr}",
        )
    ):
        raise Refused("retention.pending")
    existing = ctx.get(proof)
    review = ctx.get(key)
    if not review and existing and existing["head"] == landing["head"]:
        return
    if (
        existing
        or not review
        or review["head"] != landing["head"]
        or review["status"] not in ("approved", "nonblocking")
        or review["waiting"]
        or set(review["results"]) != set(review["bindings"])
    ):
        raise Refused("retention.review_incomplete")
    classification = ctx.get(f"classification/{pr}") or {}
    issues = set(observation["issues"]) | set(
        classification.get("body", {}).get("issues", ())
    )
    for n in issues:
        ensure_clear(
            ctx, f"reservation/issue/{n}", f"effects/issue/{n}", f"freeze-issue/{n}"
        )
    for sid in (review["owner"], review["implementer"], *review["bindings"]):
        check_frozen(ctx, sid)
        ensure_clear(ctx, "decisions/open/" + sid, "effects/seat/" + sid)
    for sid, binding in review["bindings"].items():
        result_key = f"{key}/result/{sid}"
        row = ctx.get(result_key) or {}
        package = review["cold_package"] if sid in review["cold"] else review["package"]
        if (
            row.get("plan") != review["id"]
            or row["package"] != package
            or row["verdict"] != review["results"][sid]
            or row["edited"]
            or any(row.get(k) != v for k, v in binding.items())
        ):
            raise Refused("retention.review_incomplete")
        if ctx.pending(f"{key}/reader/{sid}"):
            raise Refused("retention.pending")
        changes[result_key] = None
    changes[key] = None
    # No evidence that linked issues closed. Preserve the complete identity set,
    # plan/package links, verdicts and bindings. Never retire the landing guard.
    changes[proof] = {
        k: review[k]
        for k in (
            "id",
            "head",
            "owner",
            "implementer",
            "authors",
            "seen",
            "bindings",
            "cold",
            "results",
            "package",
            "cold_package",
            "classification",
            "status",
        )
    } | {"issues": sorted(issues)}
