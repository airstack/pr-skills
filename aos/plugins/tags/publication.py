"""One verified GitHub issue comment per seat, PR and explicit feedback intent."""

import re

import msgspec

from aos.core.api import Name, Refused
from aos.core.registry import digest
from aos.core.types import Head, Number
from aos.plugins.rounds.github import observe

from .feedback import SKILLS
from .signature import attributed

HEAD_ACTIONS = {"round-start", "verdict", "finding", "finding-ack", "hold-clear"}
VERDICTS = {"approved": "LGTM", "nonblocking": "NON-BLOCKING", "blocked": "BLOCKS"}


def _body(actor, role, action, head, intent, body, ids, plan, verdict):
    if (
        not re.fullmatch(r"[a-zA-Z0-9_-]+", actor)
        or actor.startswith("hist-")
        or role not in SKILLS
    ):
        raise Refused("tag.invalid_agent")
    body = body.strip()
    if not body or len(body.encode()) > 16000 or "\x00" in body or "<!--" in body:
        raise Refused("tag.invalid_body")
    if action == "finding" and not re.match(r"^1[.)] +\S", body):
        raise Refused("tag.number_findings")
    fields = [f"action={action}", f"skill={SKILLS[role]}", f"agent={actor}"]
    if action in HEAD_ACTIONS:
        fields.append(f"head={head}")
    if action == "round-start":
        if not plan:
            raise Refused("tag.invalid_round")
        fields.append(f"plan={plan}")
    if action == "verdict":
        if verdict not in VERDICTS or not plan or len(body.splitlines()) != 1:
            raise Refused("tag.verdict_required")
        fields.append(f"plan={plan}")
        body = VERDICTS[verdict] + " " + body
    if action == "finding-ack":
        fields.append("ids=" + ",".join(map(str, ids)))
    if action in ("review-release", "hold-clear"):
        fields.append("for=" + actor)
    fields.extend([f"intent={intent}", "v=2"])
    return "<!-- @aos " + " ".join(fields) + " -->\n" + body


def _comment(forge, pr, row, expected=None):
    if (
        not isinstance(row, dict)
        or str(row.get("issue_url")).lower()
        != f"https://api.github.com/repos/{forge.repo}/issues/{pr}"
        or not isinstance(row.get("body"), str)
    ):
        raise Refused("tag.unverified_destination")
    try:
        number = msgspec.convert(row["id"], Number)
        login = msgspec.convert(row["user"]["login"], Name)
    except (KeyError, TypeError, ValueError) as exc:
        raise Refused("tag.unverified_destination") from exc
    if expected and number != expected:
        raise Refused("tag.unverified_destination")
    return {"comment": number, "login": login, "body": digest(row["body"])}


def _current(forge, pr, head, action):
    row = forge.api(f"repos/{forge.repo}/pulls/{pr}")
    if (
        not isinstance(row, dict)
        or row.get("number") != pr
        or row.get("state") != "open"
        or not isinstance(row.get("head"), dict)
        or row["head"].get("sha") != head
    ):
        raise Refused("tag.stale_head")
    if action == "reopen":
        labels = row.get("labels")
        if (
            not isinstance(labels, list)
            or len(labels) >= 100
            or any(
                not isinstance(label, dict)
                or not label.get("name")
                or label["name"].lower() == "ci-signoff"
                for label in labels
            )
        ):
            raise Refused("tag.verify_ci_signoff_removed")


def publish(
    authority,
    forge,
    action,
    pr,
    head,
    intent,
    body,
    *,
    ids=(),
    issues=(),
    plan=None,
    verdict=None,
    evidence=None,
):
    actor = authority.caller.seat
    raw = authority.state.read("seat/" + actor)[1]
    role = msgspec.json.decode(raw)["role"] if raw else None
    try:
        head = msgspec.convert(head, Head)
        intent = msgspec.convert(intent, Name)
        if plan is not None:
            plan = msgspec.convert(plan, Name)
        login = msgspec.convert(forge.api("user")["login"], Name)
    except (KeyError, ValueError, TypeError) as exc:
        raise Refused("tag.invalid_input") from exc
    if len(ids) > 32 or len(set(ids)) != len(ids):
        raise Refused("tag.invalid_sources")
    ids = sorted(ids)
    text = _body(actor, role, action, head, intent, body, ids, plan, verdict)
    text = attributed(authority, SKILLS[role], text, pr, action)
    sources = [
        _comment(forge, pr, forge.api(f"repos/{forge.repo}/issues/comments/{cid}"), cid)
        for cid in ids
    ]
    payload = {
        "pr": pr,
        "head": head,
        "plan": plan,
        "verdict": verdict,
        "sources": sources,
        "intent": intent,
        "login": login,
        "action": action,
        "body": digest(text),
    }
    status = authority.provider_call("tag.status", payload)
    if status.exit_code or status.data.get("comment"):
        return status
    if status.data["phase"] == "new":
        if action in {"round-start", "verdict"}:
            payload["evidence"] = evidence or observe(forge, pr, issues, head)
        _current(forge, pr, head, action)
        status = authority.provider_call("tag.reserve", payload)
        if status.exit_code or status.data.get("comment"):
            return status
    if status.code == "committed":
        row = forge.post(pr, text)
    else:
        matches = [entry for entry in forge.comments(pr) if entry.get("body") == text]
        if len(matches) != 1:
            raise Refused("tag.reconcile_destination")
        row = matches[0]
    receipt = _comment(forge, pr, row)
    if receipt["body"] != payload["body"] or receipt["login"] != login:
        raise Refused("tag.unverified_destination")
    return authority.provider_call(
        "tag.record", {**payload, "comment": receipt["comment"]}
    )
