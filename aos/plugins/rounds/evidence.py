"""Review policy floors and canonical evidence. Only fingerprints persist."""

import re
from hashlib import sha256
from typing import get_args

from aos.core.api import Refused, encode
from aos.core.registry import digest

from .contracts import Evidence, FileSummary, Level

LEVELS = get_args(Level)
DOCS = (".md", ".txt", ".rst")
SECURITY = re.compile(r"(^|[/_.-])(auth|security|permissions|sandbox)([/_.-]|$)")


def compact(files, changed):
    files = sorted(files, key=lambda f: f.path)
    if len(files) != changed or len({f.path for f in files}) != len(files):
        raise Refused("review.incomplete_files")
    paths = [path.lower() for f in files for path in (f.path, f.previous) if path]
    return FileSummary(
        sha256(encode(files)).hexdigest(),
        all(path.endswith(DOCS) for path in paths),
        any(SECURITY.search(path) for path in paths),
        sum(f.changes for f in files if not f.path.lower().endswith(DOCS)),
    )


def _cold(text):
    return bool(re.search(r"\bcold\b", re.sub(r"\bno cold\b", "", text)))


def normalized(pr: int, evidence: Evidence):
    if evidence.summary is not None and evidence.files:
        raise Refused("review.ambiguous_files")
    details = evidence.summary or compact(evidence.files, evidence.changed)
    if len(set(evidence.issues)) != len(evidence.issues):
        raise Refused("review.duplicate_issue")
    raw = [line.lower() for line in evidence.depth]
    depth = [" ".join(line.split()) for line in raw]
    # Cosmetic normalization must never turn "no  cold" into a waiver.
    if _cold(" ".join(raw)) != _cold(" ".join(depth)):
        depth = raw
    revision = digest(
        [
            pr,
            evidence.head,
            evidence.base,
            evidence.repository_id,
            evidence.target,
            evidence.target_allowed,
            evidence.policy,
            details,
            evidence.changed,
            sorted(evidence.issues),
            evidence.priority,
            evidence.urgent,
            depth,
            sorted(set(evidence.findings_only)),
            evidence.reports_exempt,
        ]
    )
    return revision, " ".join(depth), details


def minimum(p):
    evidence = p.evidence
    revision, depth, details = normalized(p.pr, evidence)
    docs = details.docs
    level = "docs" if docs else "standard"
    # Reader specializations describe staffing, not the risk of the change.
    risk = re.sub(r"\bsecurity[- ]reader(s)?\b|\bsecurity profile\b", "", depth)
    declared = [c for c in LEVELS if re.search(rf"\b{c}\b", risk)]
    if p.level == "reports":
        if not docs or not evidence.reports_exempt or "reports" not in declared:
            raise Refused("review.reports_exemption_required")
        level = "reports"
    if evidence.urgent or details.security:
        level = "security"
    level = max([level, p.level, *declared], key=LEVELS.index)
    explicit = re.findall(r"\b(\d+)\s+(?:reads?|readers?|subagents?)\b", depth)
    if any(len(n) > 3 or int(n) > 64 for n in explicit):
        raise Refused("review.invalid_count")
    reads = max(int(level != "reports"), p.reads, *map(int, explicit))
    size = details.size
    needs_cold = level == "security" or size >= 300 or _cold(depth)
    return {
        "revision": revision,
        "level": level,
        "reads": reads,
        "cold": max(int(needs_cold), p.cold),
        "restricted": level in evidence.findings_only,
    }
