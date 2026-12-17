"""Preserve CI inspection guidance across granular and workflow invocations."""

from functools import wraps

from aos.core.invocation.dispatcher import response

from ..ci import Blocked


def diagnostic(callback):
    @wraps(callback)
    def invoke(workspace, *args, **kwargs):
        try:
            return callback(workspace, *args, **kwargs)
        except Blocked as exc:
            return response(str(exc), status=1) | {
                "next": {
                    "actor": workspace.caller.seat,
                    "cmd": exc.next_command,
                    "condition": exc.condition,
                }
            }

    return invoke
