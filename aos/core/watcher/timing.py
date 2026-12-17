"""One eligibility rule for batched delivery and overdue checks."""


def eligible_ms(reason, stamp, receipt, normal, low):
    if reason != "inbox.unread" or not stamp:
        return stamp
    priority = (receipt or {}).get("priority", "normal")
    return stamp + {"urgent": 0, "low": low}.get(priority, normal) * 1000
