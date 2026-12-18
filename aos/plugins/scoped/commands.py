"""One command catalog for packaged invocation and plugin validation."""

from . import (
    board,
    broker,
    evidence,
    issues,
    policy_hooks,
    report,
    reviews,
    watch,
    workflow,
)
from .runtime import compose


def actions():
    return [
        *issues.ACTIONS,
        *board.ACTIONS,
        *watch.ACTIONS,
        *report.ACTIONS,
        *reviews.ACTIONS,
        *workflow.ACTIONS,
        *evidence.ACTIONS,
        *broker.ACTIONS,
        *policy_hooks.TARGETS,
    ]


def cli(root):
    return compose(root, actions())
