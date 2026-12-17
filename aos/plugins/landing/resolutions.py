"""Resolve only chronologically ordered, same-author releases and independent acknowledgments."""

import re

from aos.core.api import Refused
from aos.core.registry import digest


def comment_id(url):
    # databaseId is a signed GraphQL Int. Issue comment IDs can exceed it.
    match = re.search(r"#(?:issuecomment-|pullrequestreview-)([1-9]\d*)$", url)
    if not match:
        raise Refused("landing.unverified_comment_id")
    return int(match[1])


def resolved(activity, owner, login):
    holds, findings, proof = {}, {}, []
    seen = set()
    for stamp, _, item, tag in activity:
        action = tag.get("action")
        if action not in ("hold", "hold-clear", "finding", "finding-ack"):
            continue
        author = item["author"]["login"]
        actor = tag["agent"]
        ident = comment_id(item["url"])
        if not author or ident in seen:
            raise Refused("landing.ambiguous_history")
        seen.add(ident)
        proof.append(
            {
                "id": ident,
                "action": action,
                "actor": actor,
                "login": author,
                "digest": digest([item["url"], stamp, item["body"]]),
            }
        )
        if action == "hold":
            if actor in holds:
                raise Refused("landing.ambiguous_history")
            holds[actor] = (author, stamp)
        elif action == "hold-clear":
            prior = holds.pop(actor, None)
            if (
                tag.get("for", actor) != actor
                or not prior
                or prior[0] != author
                or prior[1] >= stamp
            ):
                raise Refused("landing.unverified_release")
        elif action == "finding":
            findings[ident] = stamp, actor
        else:
            ids = tag.get("ids", "")
            if not re.fullmatch(r"[1-9]\d*(?:,[1-9]\d*)*", ids):
                raise Refused("landing.unverified_ack")
            if actor == owner:
                if author != login or tag.get("skill") != "pr-owner":
                    raise Refused("landing.unverified_ack")
            elif tag.get("skill") == "pr-implementer":
                proof[-1]["receipt"] = {
                    "comment": ident,
                    "actor": actor,
                    "login": author,
                    "body": digest(item["body"]),
                }
            else:
                raise Refused("landing.unverified_ack")
            for number in ids.split(","):
                prior = findings.pop(int(number), None)
                if not prior or prior[0] >= stamp or prior[1] == actor:
                    raise Refused("landing.unverified_ack")
    if holds or findings:
        raise Refused("landing.verify_public_hold_or_finding")
    return proof
