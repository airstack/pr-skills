"""Invocation state is scoped to the active command, including nested calls."""

from contextvars import ContextVar

active = ContextVar("aos_invocation", default=None)


def current():
    frame = active.get()
    if frame is None:
        raise RuntimeError("no active AOS invocation")
    return frame
