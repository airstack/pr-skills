"""One command catalog for packaged invocation and plugin validation."""

from . import broker, evidence, issues, policy_hooks, reviews, workflow
from .runtime import compose


def actions():
    return [
        *issues.ACTIONS,
        *reviews.ACTIONS,
        *workflow.ACTIONS,
        *evidence.ACTIONS,
        *broker.ACTIONS,
        *policy_hooks.TARGETS,
    ]


def cli(root):
    return compose(root, actions())
