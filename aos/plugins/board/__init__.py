"""The board adapter verifies destinations outside the state writer."""

from . import absence, edits, lifecycle, orders, publication, recovery, repair
from .orders import notify

__all__ = ["notify", "operations"]
operations = (
    *lifecycle.operations,
    *edits.operations,
    *orders.operations,
    *publication.operations,
    *recovery.operations,
    absence.operation,
    repair.operation,
)
