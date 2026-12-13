"""Decode historical owners only at ingestion. Never grant an execution to a historical key."""

import re

import aos_state


def owner(raw, data):
    if not re.fullmatch(r"[^\s\[]+\[[^\]]+\]@\S+", raw):
        raise ValueError("invalid v1 owner")
    if raw not in data["aliases"]:
        with aos_state.transaction() as latest:
            if raw not in latest["aliases"]:
                historical = aos_state.key("hist")
                latest["aliases"][raw] = historical
                latest["history"][historical] = raw
            data["aliases"].update(latest["aliases"])
    return data["aliases"][raw]
