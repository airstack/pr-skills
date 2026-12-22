"""Run the named publication once, after a fresh foreground commit."""

from contextlib import contextmanager
import time

import aos
from aos.core import Failure, topics

PUBLISH = "pr tests publish"


@contextmanager
def invocation(host, call, words):
    parent = aos.trace
    if not parent:
        yield
        return

    from aos.observe.log import Invocation

    store = host.store
    previous = store.invocation, store.timing, host.writer.observe
    trace = Invocation(host.layers, time.monotonic(), PUBLISH, "write")
    trace.parent = call.correlation
    aos.trace = trace
    store.invocation, store.timing, host.writer.observe = trace.call, trace.timing, trace.committed
    status, code = 1, "INTERNAL"
    try:
        yield
        status, code = 0, "OK"
    except Failure as exc:
        status, code = exc.exit_code, exc.code
        raise
    finally:
        aos.trace = parent
        store.invocation, store.timing, host.writer.observe = previous
        try:
            trace.inspect(host)
            trace.finish(words, status, code, host.writer)
        except Exception:
            pass  # Diagnostics cannot change the result.


def run(host, fn, call, receipt, token, instance):
    warning = "Warning · test evidence not published"
    retry = ""
    try:
        words = fn(call, receipt, host.layers)
        if words is None:
            return None
        number, _, _, head, _ = words
        board = call.args[0].plan.foreground.board
        command = f"aos {PUBLISH} {number} --verified"
        project = host.layers["project"]
        if board != project["board"] or len(set(topics.repositories(project))) > 1:
            command += f" --board {board}"
        retry = f" · retry: {command} --head {head}"
        with invocation(host, call, words):
            request = host.registry.parsers[PUBLISH](words, follow_board=board)
            result, warnings = host.invoke(PUBLISH, request, instance=instance, bound=token,
                                    structured=True, operator=call.operator)
        ended = "".join(
            f"\n{w}" for w in warnings if w.startswith(("follow ended: ", "deferral lifted: "))
        )
        if result["unchanged"]:
            return f"Test evidence · confirmed · unchanged · head {head}{ended}"
        latest = {row["suite"]: row["result"] for row in reversed(result["published"])}
        suites = " · ".join(f"{suite} {value}" for suite, value in latest.items())
        return f"Test evidence · confirmed · {suites} · head {head}{ended}"
    except Failure as exc:
        details = exc.details
        if exc.code == "UNCERTAIN" and (attempt := details.get("attempt")):
            return f"{warning} · aos {PUBLISH} --inspect {attempt}"
        if moved := details.get("moved"):
            return f"Warning · head moved to {moved} · evidence not published"
        if retry and details.get("records") == []:
            return f"Test evidence · none verified for {head} · after the suite completes: {command}"
        reason = " ".join(str(details.get("message", exc.code)).splitlines())
        if (hint := details.get("next")) and hint.startswith("git fetch origin "):
            reason += " · " + hint
        return f"{warning} · {reason}{retry}"
    except Exception:
        return f"{warning} · unexpected error{retry}"
