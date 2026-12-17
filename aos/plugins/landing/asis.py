"""Decide whether the reviewed head can land against the authorized target branch."""

from fnmatch import fnmatchcase

from aos.core.api import Refused
from aos.plugins.rounds.github import Observation


def _paths(rows):
    paths = set()
    for row in rows:
        name = row["filename"]
        old = row.get("previous_filename")
        if (
            not isinstance(name, str)
            or not name
            or (row.get("status") == "renamed" and not old)
            or (old is not None and (not isinstance(old, str) or not old))
        ):
            raise Refused("landing.incomplete_base_files")
        paths.add(name)
        if old:
            paths.add(old)
    return paths


def _changed(forge, view):
    base = view.evidence.base
    # GitHub only includes files on page one. A saturated page may omit a risk.
    data = forge.api(f"repos/{forge.repo}/compare/{base}...{view.tip}?per_page=1")
    rows = data["files"]
    if (
        data["status"] != "ahead"
        or data["base_commit"]["sha"] != base
        or data["merge_base_commit"]["sha"] != base
        or not isinstance(rows, list)
        or len(rows) >= 300
    ):
        raise Refused("landing.incomplete_base_files")
    return _paths(rows)


def require_run(forge, view: Observation, cfg):
    """Refuse stale generated files even on a PR exempt from starting CI."""
    paths = {p for f in view.files for p in (f.path, f.previous) if p}
    require = cfg.get("AOS_MERGE_ASIS_CI") == "yes"
    behind = view.tip != view.evidence.base
    outputs = cfg.get("AOS_GENERATED_PATHS", "").split()
    if (require or (behind and outputs)) and view.evidence.changed >= 3000:
        raise Refused("landing.incomplete_pr_files")
    if require:
        exempt = cfg.get("AOS_MERGE_NOCI_PATHS", "").split()
        # A bare *.md exempts only a root file. Other globs can match slashes.
        require = not all(
            any(("/" in pat or "/" not in p) and fnmatchcase(p, pat) for pat in exempt)
            for p in paths
        )
    if not behind:
        return require

    def matches(path, patterns):
        return any(fnmatchcase(path, pattern) for pattern in patterns)

    skip = cfg.get("AOS_GENERATED_EXCEPT", "").split()
    inputs = cfg.get("AOS_GENERATED_INPUTS", "").split()

    def generated(path):
        return matches(path, outputs) and not matches(path, skip)

    guard = any(generated(p) for p in paths)
    if guard and any(matches(p, inputs) for p in paths):
        raise Refused("landing.generated_refresh_required")
    if not guard and not require:
        return False

    changes = _changed(forge, view)
    if guard:
        same_file = cfg.get("AOS_GENERATED_MATCH") == "file"
        if any(
            matches(p, inputs) or (generated(p) and (not same_file or p in paths))
            for p in changes
        ):
            raise Refused("landing.generated_refresh_required")
    if require:
        risk = cfg.get("AOS_MERGE_RISK_PATHS", "").split()
        if changes & paths or any(matches(p, risk) for p in changes):
            raise Refused("landing.refresh_base_and_review")
    return require
