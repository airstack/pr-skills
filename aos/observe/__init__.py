"""Local observations. No dependency on Click, managed state or a collector."""

from . import trace
from .trace import log

__all__ = ["log", "trace"]
