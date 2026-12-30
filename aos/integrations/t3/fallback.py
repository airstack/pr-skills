"""T3 as a second carrier for direct mail while AOS cannot reach the other machine.

The callers decide which message, once for each, and keep the intent. This module makes one attempt.
"""

import time

from aos.core import Failure
from . import auth, health
from .threads import Threads
from .transport import T3Error, ThreadNotFound
from .transport.auto import AutoTransport, INVALID

LIMIT = 4000
TIMEOUT = 10
# One attempt never takes longer than its read and its send.
SECONDS = 2 * TIMEOUT
CUT = "\n[Cut. Your inbox shows the rest.]"


def environment(root):
    """The T3 environment of this machine, from its sign-in or from the `t3` command."""
    try:
        if found := auth.load_metadata(root)["current"].get("environment_id"):
            return found
        return health.environment(root, time.monotonic() + 3)
    except INVALID:
        # The services must run without T3.
        return None


def text(head, title, body=""):
    full = "\n\n".join(part for part in (head, title, body) if part)
    return full if len(full) <= LIMIT else full[:LIMIT - len(CUT)] + CUT


def carry(root, environment, thread, message, intend, project="auto"):
    """Read the thread, save the intent and send once. Return the result and its reason.

    `not delivered` is proof that T3 did not take the message. If `intend` refuses, return None.
    """
    client = None
    try:
        if not environment:
            raise T3Error("the T3 environment of the other machine is unknown")
        client = AutoTransport(root, project).select(True)
        if not client:
            raise T3Error("T3 MCP is not available here · aos t3 status")
        found = Threads.evidence(client.thread_status(thread, TIMEOUT, environment))["availability"]
        if found in ("waiting", "archived"):
            raise T3Error("the thread waits for input" if found == "waiting" else "the thread is archived")
        if not intend():
            return None
        try:
            client.thread_send(thread, message, TIMEOUT, environment=environment)
        except T3Error:
            raise
        except Exception:
            # Only a T3Error proves that nothing was sent.
            return "uncertain", ""
    except ThreadNotFound:
        return "not delivered", "the thread is unknown"
    except T3Error as exc:
        return "not delivered", str(exc)
    except Failure:
        # The intent was not saved, so nothing was sent. The caller decides about the next attempt.
        raise
    except Exception:
        return "not delivered", "T3 gave an answer that AOS cannot read"
    finally:
        if client:
            client.close()
    return "sent", ""
