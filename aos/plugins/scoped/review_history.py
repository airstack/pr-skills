"""Reduce public declarations. A shared account is neither proof nor disproof of independence."""

import re
from hashlib import sha256

from aos.forge.facts import Review
from aos.observe import trace

from .diff import PUBLIC, SHA, commits

TAG = re.compile(r"<!-- (aos v2|@aos) ([^<>\n]+) -->")


def record(comment):
    match = TAG.match(comment.body)
    if not match:
        return None
    row = {}
    for token in match[2].split():
        key, sep, value = token.partition("=")
        if not sep or key in row:
            return None
        row[key] = value
    if match[1] == "@aos" and row.get("v") != "2":
        return None
    if row.get("action") not in {
        "ready",
        "round-start",
        "verdict",
        "signoff",
        "finding",
    }:
        return None
    native = isinstance(comment, Review)
    known = (
        match[1] == "aos v2"
        and SHA.fullmatch(row.get("head", ""))
        and SHA.fullmatch(row.get("base", ""))
        and PUBLIC.fullmatch(row.get("agent", ""))
        and PUBLIC.fullmatch(row.get("skill", ""))
        and row.get("scope") in {"full", "delta", "commit"}
        and row.get("phase") in {"cold", "peer", "follow-up"}
        and (row.get("scope") != "commit" or row.get("commit") == row["head"])
        and all(PUBLIC.fullmatch(k) for k in row.get("kind", "").split(","))
        and (
            not native
            or (
                comment.head == row["head"]
                and comment.state
                == {"approved": "APPROVED", "blocked": "CHANGES_REQUESTED"}.get(
                    row.get("result")
                )
            )
        )
    )
    return {
        **row,
        "author": comment.author,
        "url": comment.url,
        "native": native,
        "coverage": "declared" if known else "unknown",
        "body": comment.body[match.end() :].strip(),
        "digest": sha256(comment.body.strip().encode()).hexdigest(),
    }


def timeline(comments, reviews):
    events = sorted(
        (*comments, *reviews), key=lambda c: (c.created or c.updated or "", c.id)
    )
    return [r for c in events if (r := record(c))]


def rounds(pr, history):
    rows = []
    for event in history:
        head = event.get("head", "")
        if event["action"] not in ("ready", "round-start") or not SHA.fullmatch(head):
            continue
        if rows and rows[-1]["head"] == head:
            continue
        base = rows[-1]["head"] if rows else event.get("base", "")
        if not base and event["action"] == "ready":
            base = next(
                (r["base"] for r in history if r.get("head") == head and r.get("base")),
                "",
            )
        number = len(rows) + 1
        rows.append(
            {
                "round": number,
                "base": base,
                "head": head,
                "inspect": f"aos pr diff {pr.number} --round {number}",
            }
        )
    return rows


def corrections(pr, history, changes):
    found = {}
    for r in history:
        if (
            r["action"] != "round-start"
            or r["coverage"] != "declared"
            or r["agent"] == "unknown"
        ):
            continue
        later = False
        for c in changes:
            if later and c["agent"] == r["agent"]:
                found[c["commit"]] = {**c, "classification": "uncertain"}
            if c["commit"] == r["head"]:
                later = True
    for row in history:
        if row["action"] != "verdict" or row["coverage"] != "declared":
            continue
        for sha in row.get("fixes", "").split(","):
            if SHA.fullmatch(sha):
                entry = found.setdefault(sha, {"commit": sha, "agent": row["agent"]})
                if entry["agent"] == row["agent"]:
                    entry["classification"] = row.get("correction", "uncertain")
                    entry["self_approved"] = row.get("result") == "approved"
    for sha, entry in found.items():
        entry["peers"] = sorted(
            {
                r["agent"]
                for r in history
                if r.get("commit") == sha
                and r["coverage"] == "declared"
                and r.get("result") == "approved"
                and r["action"] == "verdict"
                and r["agent"] not in (entry["agent"], "unknown")
            }
        )
        entry["inspect"] = f"aos git show {sha}"
        if not entry["peers"] and entry["classification"] != "minor":
            entry["recommend"] = f"aos pr approve {pr.number} --commit {sha}"
    return list(found.values())


def _rechecks(pr, history, findings):
    """Only route published corrections. Leave findings open until a verdict."""
    if not findings or not any(
        r["action"] == "ready" and r.get("head") == pr.head for r in history
    ):
        return []
    by_url = {r["url"]: r for r in history}
    steps = []
    for (reader, kind), url in findings.items():
        old = by_url[url]
        if (
            old["coverage"] != "declared"
            or old["head"] == pr.head
            or reader == "unknown"
            or old["action"] != "verdict"
        ):
            return []
        cold = old["phase"] == "cold"
        if cold and old["base"] != pr.base:
            return []
        command = f"aos pr review {pr.number} --kind {kind} --agent {reader}"
        if cold:
            command += " --follow-up"
        steps.append(
            {
                "reader": reader,
                "kind": kind,
                "next": f"Resume {reader} if available · {command}",
            }
        )
    return steps


def review_summary(api, pr, comments, *, reviews=None):
    from .policy import carry, describe

    trace.work("pr", pr.number, observed=True)
    if reviews is None:
        reviews = api.reviews(pr.number)
    history = timeline(comments, reviews.items)
    policy = describe(api, pr)
    required = policy["requirements"]
    cold = {"cold"} | {
        k for k, v in policy["final"].items() if v.get("phase") == "cold"
    }
    changes = commits(pr.base, pr.head)
    authors = {c["agent"] for c in changes or () if c["agent"]}
    approved = {k: set() for k in required}
    active = set()
    findings = {}
    involved = set()
    follow_up = {}
    fresh = set()
    for r in history:
        if (
            r["coverage"] == "unknown"
            and r.get("result") == "blocked"
            and r.get("head") == "unknown"
        ):
            for kind in r.get("kind", "").split(","):
                findings[(r.get("agent"), kind)] = r["url"]
        if r["coverage"] != "declared" or r["action"] not in (
            "round-start",
            "verdict",
            "finding",
        ):
            continue
        reader = r["agent"]
        if r.get("commit"):
            involved.add(reader)
            continue
        if (
            r["action"] == "round-start"
            and reader not in involved
            and r["phase"] == "cold"
            and not findings
            and all(len(approved[k]) >= n for k, n in required.items() if k not in cold)
        ):
            fresh.add((reader, r["head"]))
        for kind in r["kind"].split(","):
            pair = (reader, kind)
            if r["action"] == "round-start":
                active.add(pair)
                continue
            active.discard(pair)
            if r.get("result") == "blocked" or r["action"] == "finding":
                if (
                    (reader, r["head"]) in fresh
                    and r["phase"] == "cold"
                    and r["scope"] == "full"
                ):
                    follow_up[pair] = r["head"]
                if kind in approved:
                    approved[kind].discard(reader)
                findings[pair] = r["url"]
                continue
            if r.get("result") != "approved" or kind not in approved:
                continue
            if not carry(api, pr, r["head"], kind, old_base=r["base"]):
                r["recheck"] = True
                continue
            findings.pop(pair, None)
            approved[kind].discard(reader)
            if (kind in cold or kind == "independent") and (
                reader in authors
                or reader == "unknown"
                or r.get("fixes")
                or reader in r.get("contributors", "").split(",")
            ):
                r["conflict"] = "independence unestablished"
                continue
            verified_follow_up = (
                r["phase"] == "follow-up"
                and r["scope"] == "delta"
                and pair in follow_up
                and r.get("since") == follow_up[pair]
            )
            if (
                kind in cold
                and not verified_follow_up
                and (
                    (reader, r["head"]) not in fresh
                    or r.get("phase") != "cold"
                    or r.get("scope") != "full"
                )
            ):
                r["conflict"] = "fresh full read needed"
                continue
            approved[kind].add(reader)
        if r["action"] != "round-start" and r.get("phase") != "cold":
            fresh.discard((reader, r["head"]))
        involved.add(reader)
    complete = reviews.complete and not (
        policy.get("requireSignoff") and policy["uncertain"]
    )
    openings = {
        k: n - len(approved[k]) for k, n in required.items() if n > len(approved[k])
    }
    return {
        "requirements": required,
        "policy": describe(api, pr),
        "openings": openings,
        "signoff": complete and not openings and not findings,
        "approved": {k: sorted(v) for k, v in approved.items()},
        "active": sorted(active),
        "findings": list(findings.values()),
        "rechecks": _rechecks(pr, history, findings),
        "history": history,
        "rounds": rounds(pr, history),
        "corrections": corrections(pr, history, changes or ()),
        "complete": complete,
        "attribution": "unknown"
        if changes is None or any(not c["agent"] for c in changes)
        else "declared",
        "native_approvals": [
            r.url for r in reviews.items if r.head == pr.head and r.state == "APPROVED"
        ],
    }
