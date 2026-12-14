"""Decode historical owners only at ingestion. Never grant an execution to a historical key."""

import re

import aos_state


class Malformed(ValueError):
    """An invalid tag is local to a single comment."""


def owner(raw, data, number):
    if not re.fullmatch(r"[^\s\[]+\[[a-z0-9-]+\|[^\]\s]+\]@\S+", raw):
        raise Malformed("invalid v1 owner")
    if raw not in data["aliases"]:
        coverage = data.get("coverage")
        if coverage is not None and (not number or number in coverage["numbers"]):
            raise ValueError("unresolved cutover owner: reconcile the private inventory before recovery")
        with aos_state.transaction() as latest:
            if raw not in latest["aliases"]:
                historical = aos_state.key("hist")
                latest["aliases"][raw] = historical
                latest["history"][historical] = raw
            data["aliases"].update(latest["aliases"])
    return data["aliases"][raw]
