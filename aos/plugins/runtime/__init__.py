"""Bundled provider for policy-derived routes and advisory session boundaries."""

from typing import get_args

from aos.core.api import Operation
from aos.plugins.seats import Role

from . import contracts as c
from . import models, observation

seats = get_args(Role)
actors = ("operator", *seats)
operations = (
    Operation(
        "runtime.pick",
        c.Select,
        models.pick,
        actors,
        "runtime.model.selected",
        c.Selection,
        replay="resource",
        internal=True,
    ),
    Operation(
        "runtime.explain",
        c.Select,
        models.explain,
        actors,
        "runtime.model.explained",
        c.Selection,
        kind="read",
        internal=True,
    ),
    Operation(
        "runtime.approve",
        c.Approve,
        models.approve,
        ("operator",),
        "runtime.override.approved",
        c.Changed,
        replay="resource",
        internal=True,
    ),
    Operation(
        "runtime.avoid",
        c.Avoid,
        models.avoid,
        ("operator",),
        "runtime.route.avoided",
        c.Changed,
        replay="resource",
        internal=True,
    ),
    Operation(
        "runtime.observe",
        c.Observation,
        observation.observe,
        seats,
        "runtime.session.observed",
        c.Observed,
        replay="resource",
        internal=True,
    ),
)
