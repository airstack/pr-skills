"""Public review operations and the shared verifier used by landing."""

from aos.core.api import Operation

from . import contracts as c
from . import rules

readers = ("owner", "coordinator", "reviewer", "operator", *rules.ROOTS)

operations = (
    Operation(
        "review.classification",
        c.Lookup,
        rules.classification,
        readers,
        "review.classification.inspected",
        c.Inspection,
        kind="read",
    ),
    Operation(
        "review.classify",
        c.Classify,
        rules.classify,
        ("owner", *rules.ROOTS),
        "review.classification.recorded",
        c.Classified,
        replay="resource",
    ),
    Operation(
        "review.plan",
        c.Plan,
        rules.plan,
        ("owner",),
        "review.plan.created",
        c.Planned,
        replay="resource",
    ),
    Operation(
        "review.attest",
        c.Verdict,
        rules.attest,
        ("reviewer",),
        "review.verdict.recorded",
        c.Attested,
        replay="resource",
    ),
    Operation(
        "review.status",
        c.Check,
        rules.status,
        readers,
        "review.plan.inspected",
        c.Summary,
        kind="read",
    ),
    Operation(
        "review.verify",
        c.Check,
        rules.verify,
        readers,
        "review.evidence.verified",
        c.Summary,
        kind="read",
    ),
)
