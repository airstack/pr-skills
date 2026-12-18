"""Convert an unclaimed landing into pending owner work without transferring a grant."""

import re

import msgspec

from aos.core.api import Refused
from aos.core.identity import OPERATOR
from aos.core.registry import digest
from aos.plugins import inbox


def check(ok, code):
    if not ok:
        raise Refused("landing." + code)


def preview(snapshot):
    data = snapshot.fleet
    store = data["landing"]
    rows = store["queue"]
    lease = store.get("lease")
    check(
        isinstance(rows, list)
        and rows
        and store["skipped"] == []
        and set(store) <= {"queue", "lease", "revision", "skipped"}
        and type(store["revision"]) is int
        and store["revision"] >= len(rows)
        and (lease is not None or "lease" not in store),
        "invalid_queue",
    )
    check(lease is None or lease.get("phase") == "offered", "claimed_or_unknown")
    controls = {
        (r["scope"], r["target"], r["slot"])
        for r in snapshot.mail
        if r["op"] == "control"
    }
    check(("fleet", "*", "pause") in controls, "pause_required")
    check(
        all(
            row["skill"] in ("pr-director", "pr-coordinator", "pr-owner")
            and row["status"] == "active"
            and bool(row["executions"])
            for row in data["seats"].values()
            if row["status"] != "completed"
        ),
        "reconcile_seats",
    )
    result = []
    for row in rows:
        pr, head, owner, root = row["pr"], row["head"], row["owner"], row["root"]
        check(
            type(pr) is int
            and pr > 0
            and re.fullmatch("[a-f0-9]{40}", head)
            and set(row) == {"owner", "root", "pr", "head", "issues", "lane", "after"}
            and row["after"] == [],
            "unsupported_row",
        )
        check(("pr", str(pr), "hold.merge") in controls, "merge_hold_required")
        seat = data["seats"][owner]
        assignment = data["assignments"][owner]
        check(
            seat["skill"] == "pr-owner"
            and seat["lane"] == row["lane"]
            and data["roots"][root]["kind"] == "director"
            and assignment
            == {"issues": row["issues"], "prs": [pr], "root": root, "terminal": "land"}
            and len(row["issues"]) == 1,
            "assignment_mismatch",
        )
        review = data["reviews"][str(pr)]
        classification = data["classifications"][str(pr)]
        check(
            set(review)
            == {
                "owner",
                "pr",
                "head",
                "issues",
                "revision",
                "id",
                "policy",
                "minimum",
                "editors",
                "editorSeats",
                "readers",
                "cold",
                "prior",
                "results",
                "package",
                "coldPackage",
            }
            and review["id"]
            and re.fullmatch("[a-f0-9]{64}", review["policy"])
            and review["owner"] == owner
            and review["pr"] == pr
            and review["head"] == head
            and review["issues"] == row["issues"]
            and review["minimum"]
            == {"level": "reports", "reads": 0, "cold": 0, "restricted": False}
            and all(
                review[key] == []
                for key in ("editors", "editorSeats", "readers", "cold", "prior")
            )
            and review["results"] == {}
            and review["package"] is None
            and review["coldPackage"] is None
            and re.fullmatch("[a-f0-9]{64}", review["revision"])
            and classification
            == {
                "owner": owner,
                "level": "reports",
                "reads": 0,
                "cold": 0,
                "execution": data["seats"][root]["executions"][-1]["id"],
                "revision": review["revision"],
            },
            "review_mismatch",
        )
        result.append(
            {
                "pr": pr,
                "head": head,
                "owner": owner,
                "issue": row["issues"][0],
                "root": root,
            }
        )
    prs = {str(item["pr"]) for item in result}
    check(
        len(prs) == len(result)
        and prs <= data["reviews"].keys()
        and prs <= data["classifications"].keys()
        and data["assignments"].keys() == {item["owner"] for item in result},
        "unmatched_work",
    )
    if lease is not None:
        first = result[0]
        check(
            set(lease)
            == {
                "phase",
                "generation",
                "head",
                "pr",
                "receiver",
                "revision",
                "root",
                "until",
            }
            and all(lease[k] == first[k] for k in ("pr", "head", "root"))
            and lease["receiver"]
            == data["seats"][first["root"]]["executions"][-1]["id"]
            and lease["revision"] == store["revision"]
            and lease["generation"]
            and type(lease["until"]) is int,
            "offer_mismatch",
        )
    return result


def rechecks(ctx, snapshot):
    if not snapshot.fleet.get("landing", {}).get("queue"):
        return
    for item in preview(snapshot):
        pr, owner = item["pr"], item["owner"]
        msg = inbox.Send(
            target="seat/" + owner,
            subject="landing.recheck",
            message=f"recheck-{pr}",
            body=f"PR #{pr} (issue #{item['issue']}) was queued at {item['head']}. The old offer and approvals are void. Check current controls and forge evidence. Obtain a fresh classification and review before enqueueing.",
        )
        row = {
            **msgspec.to_builtins(msg),
            "intent": digest([snapshot.digest, item]),
            "sender": OPERATOR.seat,
            "execution": OPERATOR.execution,
            "state": "current",
            "audience": [owner],
        }
        ctx.put("inbox/" + msg.message, row)
        inbox.deliver(ctx, row, owner)
