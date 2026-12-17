"""Report requirements apply to the current execution, including after a handoff."""

from aos.core.api import Refused

from .store import local, origin


def require_completion(workspace):
    identity = origin(workspace)
    reports = local(workspace)
    if identity["role"] not in reports.required:
        return "not_required"
    keys = ("fleet", "epoch", "agent", "execution", "role", "lane")
    found = False
    for row in reversed(reports.load(role=identity["role"])):
        if all(row.fields.get(key) == identity[key] for key in keys):
            if not row.problems():
                return "verified"
            found = True
    raise Refused("reports.unfinished" if found else "reports.missing")
