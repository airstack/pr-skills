"""Scheduler operations re-read current authority and permissions on every attempt."""

from aos.core.api import Operation

from . import admission, assignments, evidence
from . import contracts as c
from .access import check_release, guard
from .admission import check_root

__all__ = ("check_release", "check_root", "guard", "operations")
supervisors = ("director", "queue", "coordinator", "work-on-issue")
readers = (*supervisors, "owner", "operator")


def operation(name, params, plan, roles, event, result=c.Assignment, *, read=False):
    return Operation(
        "scheduler." + name,
        params,
        plan,
        roles,
        "scheduler." + event,
        result,
        kind="read" if read else "mutate",
        replay="resource",
    )


operations = (
    operation(
        "inspect",
        c.PullRequest,
        evidence.inspect,
        readers,
        "pr.inspected",
        c.Observe,
        read=True,
    ),
    operation(
        "snapshot",
        c.Empty,
        evidence.snapshot,
        readers,
        "snapshot.inspected",
        c.Snapshot,
        read=True,
    ),
    Operation(
        "scheduler.sync",
        c.Sync,
        evidence.synchronize,
        readers,
        "scheduler.snapshot.synchronized",
        c.Synced,
        internal=True,
        replay="resource",
    ),
    operation(
        "observe", c.Observe, evidence.observe, ("operator",), "pr.observed", c.Observed
    ),
    operation(
        "admit",
        c.Admit,
        admission.admit,
        readers,
        "admission.checked",
        c.Admission,
        read=True,
    ),
    operation(
        "refer", c.Refer, admission.refer, ("operator",), "referral.created", c.Referred
    ),
    operation(
        "receive",
        c.Referral,
        admission.receive,
        ("director",),
        "referral.received",
        c.Referred,
    ),
    operation(
        "reserve", c.Reserve, assignments.reserve, supervisors, "assignment.reserved"
    ),
    operation(
        "dispatch", c.Intent, assignments.dispatch, supervisors, "assignment.dispatched"
    ),
    operation(
        "expand", c.Expand, assignments.expand, supervisors, "assignment.expanded"
    ),
    operation(
        "promote", c.Promote, assignments.promote, supervisors, "assignment.promoted"
    ),
    operation("bind", c.Bind, assignments.bind, ("owner",), "assignment.bound"),
    operation(
        "release", c.Intent, assignments.release, supervisors, "assignment.released"
    ),
    operation(
        "status",
        c.Status,
        assignments.status,
        readers,
        "assignment.inspected",
        read=True,
    ),
)
