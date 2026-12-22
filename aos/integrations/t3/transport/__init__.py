"""Transport errors, identifiers and monotonic deadlines."""
import time

TIMEOUT = "T3 MCP timed out"


class T3Error(ValueError):
    """Only fixed descriptions may cross the adapter boundary."""

    @property
    def diagnostic(self):
        return str(self)


class ThreadNotFound(T3Error):
    pass


def identifier(value):
    if not isinstance(value, str) or not value or value.startswith("-") or not value.isprintable():
        raise T3Error("invalid T3 identifier")
    return value


def left(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise T3Error(TIMEOUT)
    return remaining
