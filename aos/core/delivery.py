"""Share subject eligibility between the delivery and supervisor reads."""


def paused(ctx, scope):
    return bool((ctx.get("control/" + scope) or {}).get("active"))


def held_subject(ctx, subject, reason=""):
    kind, _, tail = subject.partition("/")
    if kind == "decision":
        record = ctx.get(subject) or {}
        return any(
            record.get(k) and held_subject(ctx, f"{k}/{record[k]}")
            for k in ("pr", "issue")
        )
    if subject.startswith("landing/pr/"):
        kind, tail = "pr", subject.split("/")[2]
    if kind in ("review", "classification") or subject.startswith("scheduler/change/"):
        kind, tail = "pr", subject.split("/")[2 if kind == "scheduler" else 1]
    if kind not in ("pr", "issue"):
        return False
    number = tail.split("/")[0]
    if reason in ("landing.granted", "landing.queued", "landing.unblocked") and (
        paused(ctx, "fleet/merge") or paused(ctx, f"{kind}/{number}/merge")
    ):
        return True
    return bool(ctx.get(f"freeze-{kind}/{number}") or paused(ctx, f"{kind}/{number}"))
