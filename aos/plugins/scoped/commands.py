"""One command catalog for packaged invocation and plugin validation."""

from . import (
    board,
    broker,
    diagnostics,
    evidence,
    inspect,
    issues,
    policy_hooks,
    read,
    report,
    reviews,
    watch,
    workflow,
)
from .runtime import compose


def actions():
    return [
        *issues.ACTIONS,
        read.read,
        inspect.protocol,
        *diagnostics.session_tools(),
        diagnostics.status,
        diagnostics.detail,
        inspect.artifact,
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
