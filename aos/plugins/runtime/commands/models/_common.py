from typing import get_args

import click
import msgspec

from aos.core.api import Refused
from aos.core.context import deliver, emit
from aos.core.registry import digest

from ...contracts import Effort
from ...policy import resolve

efforts = click.Choice(get_args(Effort))


def policy_options(fn):
    fn = click.option(
        "--harness", help="Resolve a local harness instead of T3 instances."
    )(fn)
    return click.argument("role")(fn)


def approval_options(fn):
    fn = click.option(
        "--minutes", type=click.IntRange(1, 1440), default=1440, show_default=True
    )(fn)
    return click.option(
        "--reason",
        required=True,
        help="Owner instruction. Only its digest is retained.",
    )(fn)


def submit(workspace, operation, reason=None, role=None, harness=None, **params):
    if role is not None:
        try:
            params["policy"] = resolve(workspace.root, role, harness)
        except Refused as exc:
            guidance = {
                "runtime.ambiguous_reader": "Choose review-reader or security-reader.",
                "runtime.invalid_role": "Use a model role such as review-owner (owner) or review-reader (reviewer).",
                "runtime.invalid_policy": "Check config.json and rerun aos setup check.",
                "runtime.invalid_machine": "Check config.local.json and rerun aos setup check.",
            }
            emit(
                {
                    "outcome": "refused",
                    "code": str(exc),
                    "data": {},
                    "next": {
                        "action": guidance.get(
                            str(exc),
                            "Run aos setup check and ask the owner to resolve configuration gaps.",
                        )
                    },
                }
            )
            raise click.exceptions.Exit(1) from exc
    if reason is not None:
        if not reason.strip() or len(reason) > 500 or len(reason.splitlines()) != 1:
            raise click.UsageError(
                "Use one nonempty reason line of up to 500 characters."
            )
        params["reason"] = digest(reason)
    with workspace.authority() as authority:
        result = authority.provider_call("runtime." + operation, params)
    if result.data.get("gaps"):
        suffix = f" --harness {harness}" if harness in {"codex", "claude"} else ""
        result = msgspec.structs.replace(
            result,
            outcome="refused",
            code="runtime.route_missing",
            data={
                **result.data,
                "next": f"Check the file inventory with aos setup check --role {params['policy'].role}{suffix}. Ask the owner to resolve missing routes.",
            },
        )
    elif result.code == "runtime.approval_required":
        result = msgspec.structs.replace(
            result,
            data={
                **result.data,
                "next": "Supply --reason for one dispatch within one step up, or ask the owner for approval.",
            },
        )
    deliver(result)
