from functools import wraps

import click

from aos.core.context import deliver, emit
from aos.plugins.board.github import GitHub

NUMBER = click.IntRange(1, 2**63 - 1)


def read(ws, op, **p):
    with ws.authority(readonly=True) as authority:
        deliver(authority.call("project." + op, p))


def observed(fn):
    @click.option("--repo", required=True, help="GitHub OWNER/REPOSITORY.")
    @click.pass_obj
    @wraps(fn)
    def invoke(ws, repo, **payload):
        ws.verify_repository(repo)
        try:
            result = fn(ws, GitHub(repo), **payload)
        except (TypeError, KeyError, AttributeError, OverflowError, ValueError) as exc:
            raise click.UsageError(
                "Incomplete forge evidence. Recheck and retry."
            ) from exc
        emit(result)
        if result.get("ok") is False or result.get("next"):
            raise click.exceptions.Exit(1)

    return invoke
