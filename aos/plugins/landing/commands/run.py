"""Resume a single grant. Publication remains owned by the granular command."""

from time import monotonic, sleep

import click

from aos.core.api import Refused
from aos.core.identity import check_frozen
from aos.core.invocation import current
from aos.core.invocation.dispatcher import response
from aos.core.invocation.values import plain
from aos.plugins.protocol import validate_merger

from ..publication import BUDGET_MS
from ..rules import LEASE


def grant(workspace, generation):
    if not workspace.managed or not workspace.receiver:
        raise Refused("landing.enrolled_merger_required")
    with workspace.authority(readonly=True) as authority, authority.snapshot() as view:
        lease = view.get(LEASE) or {}
        actor = view.actor
        check_frozen(view, actor.seat)
        if actor.role != "merger" or (
            lease.get("merger"),
            lease.get("execution"),
            lease.get("generation"),
        ) != (actor.seat, actor.execution, generation):
            raise Refused("landing.wrong_receiver")
        if not lease.get("target") or lease.get("repository_id") != workspace.node:
            raise Refused("landing.unverified_destination")
        if lease["phase"] == "claimed" and any(
            row["state"] != "acked"
            for row in view.scan("inbox-to/" + actor.seat + "/").values()
        ):
            raise Refused("landing.inspect_inbox")
        return lease, (lease["expires_ms"] - view.now_ms - BUDGET_MS) / 1000


def reconcile(lease, repo):
    return response("unknown", status=2, outcome="unknown", retry="after-reconcile") | {
        "next": {
            "actor": lease["root"],
            "condition": "confirm merger shutdown",
            "cmd": f"aos pr landing reconcile {lease['pr']} --repo {repo} --head {lease['head']} --generation {lease['generation']}",
        }
    }


def unused(lease):
    return response("landing.insufficient_lease", status=1) | {
        "next": {
            "actor": lease["root"],
            "condition": "confirm merger shutdown and no attempted publication",
            "cmd": f"aos pr landing release {lease['pr']} --head {lease['head']} --generation {lease['generation']}",
        }
    }


@click.command()
@click.option(
    "--generation",
    required=True,
    type=click.IntRange(1, 2**63 - 1),
    help="Exact grant from the supervisor.",
)
@click.option(
    "--wait",
    type=click.IntRange(0, 240),
    default=0,
    show_default=True,
    help="Seconds to wait for checks within this grant.",
)
@click.option(
    "--publish", is_flag=True, help="Allow the checked merge request. Omit for preview."
)
@click.option(
    "--verbose", is_flag=True, help="Include the reviewed target and grant in guidance."
)
@click.pass_obj
def run(workspace, generation, wait, publish, verbose):
    """Check and land the current grant, or resume after waiting for CI.

    Example
      aos pr landing run --generation 1 --publish
    """
    ctx = current()
    end = monotonic() + wait
    while True:
        lease, remaining = grant(workspace, generation)
        repo = workspace.repository
        identity = {k: lease[k] for k in ("pr", "head", "generation", "target")}
        if verbose:
            ctx.note(
                f"PR {lease['pr']} into {lease['target']} under grant {generation}"
            )
        if receipt := lease.get("receipt"):
            answer = response("merged_pending_reconciliation", {**identity, **receipt})
            answer["replayed"] = True
            break
        if lease["phase"] != "claimed" or lease.get("effect"):
            return reconcile(lease, repo)
        if remaining <= 0:
            return unused(lease)
        try:
            child = ctx.run(
                "pr.landing.merge",
                pr=lease["pr"],
                head=lease["head"],
                repo=repo,
                issues=tuple(lease["issues"]),
                plan=lease["plan"],
                generation=generation,
                publish=publish and not ctx.dry_run,
            )
        except OSError:
            latest, _ = grant(workspace, generation)
            if latest.get("effect"):
                return reconcile(latest, repo)
            return response(
                "unavailable", status=2, outcome="unavailable", retry="safe"
            )
        answer = plain(child)
        if child.code in {"landing.expired_reconcile", "landing.insufficient_lease"}:
            latest, _ = grant(workspace, generation)
            if latest.get("effect") or latest["phase"] != "claimed":
                return reconcile(latest, repo)
            return unused(latest)
        if child.code == "protocol.required":
            answer["next"] = {
                "actor": lease["merger"],
                "cmd": "aos protocol files pr-merger",
            }
        if child.code == "merged_pending_reconciliation":
            answer["data"] = {**identity, **answer["data"]}
            break
        if child.code == "landing.manual_ci_required":
            ctx.instruct(
                "Ask a human to start CI on this head. Only the repository owner can change the target branch's merge-as-is policy. Do not push a bring-forward commit to trigger CI."
            )
            return answer
        if child.code in {
            "landing.local_gate_evidence_required",
            "landing.gate_approval_required",
        }:
            ctx.instruct(
                "Return the unused grant to the supervisor. Have the operator verify the queued head with aos --operator pr landing gates before a new claim."
            )
            return answer
        if child.code not in ("landing.checks_pending", "landing.green_ci_required"):
            return answer
        _, remaining = grant(workspace, generation)
        if remaining <= 0:
            return unused(lease)
        if ctx.dry_run or min(remaining, end - monotonic()) < 5:
            cmd = (
                f"aos pr landing run --generation {generation} --wait {wait} --publish"
            )
            return response("pending", identity, outcome="pending", retry="safe") | {
                "next": {
                    "actor": lease["merger"],
                    "cmd": cmd,
                    "condition": "checks change while this grant is live",
                }
            }
        sleep(5)
    answer["next"] = {"actor": lease["root"], "cmd": "aos pr landing ready"}
    return answer


run.aos_workflow = True
run.aos_dry_run = True
run.aos_editable = ("verbose",)
run.aos_children = ("pr.landing.merge",)
run.aos_codes = ("pending", "merged_pending_reconciliation", "unknown", "unavailable")


def validate(workspace, params):
    lease, _ = grant(workspace, params["generation"])
    if lease["phase"] != "claimed" or lease.get("effect"):
        return True
    validate_merger(workspace, params)
    return False


run.aos_validate = validate
