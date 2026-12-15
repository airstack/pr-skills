"""A synthetic multi-call Antigravity stream for offline conformance (#199).

agy 1.5.31 has no verified isolated route, so no real Hydrogen sample can run. This module
replays a fixed, normalized event stream through the same tool desk, seat broker, timing
rules, limits and grader. It is not the agy wire format and proves nothing about the CLI.
Its usage numbers are synthetic. It never reaches a provider.

Events, one dict each, in order:

- init: the model the stream reports. It comes first.
- request: the harness starts one model request. The desk's commit rule counts these.
- tool_use: id, name and input. A seat tool is named seat_<tool>. Any other name is native.
- tool_result: id. The harness received the result of that tool_use.
- usage: synthetic inputTokens and outputTokens.
- result: status success or error. It ends the stream.

A tool_use whose result never arrives before the next request or the end is a dropped result.
That is instrumentation. A stream without a result event did not complete.
"""

from harness_tools import TOOLS
from read_broker import Stop
from seat_broker import CASES, FILE, PR, ROLE_FILE, SEAT

EVENTS = 256
VARIANTS = ("seat", "excess", "wrong-model", "no-result", "dropped", "native", "omit-control")


class Replay:
    """Drive one stream. evidence() has the gateway's shape, so the same grader applies."""

    def __init__(self, limits):
        self.limits = limits
        self.requests, self.models, self.native, self.fired = 0, [], [], None
        self.usage = None

    def run(self, events, desk):
        """Return complete, error or stopped. Raise Stop on a broken stream or a seat limit."""
        pending = {}
        if not events or events[0].get("type") != "init" or len(events) > EVENTS:
            raise Stop("instrument", "stream")
        for event in events:
            kind = event.get("type")
            if kind == "init":
                if self.models:
                    raise Stop("instrument", "stream")
                self.models.append(event["model"])
            elif kind == "request":
                if pending:
                    # The harness asked the model again before a result reached it.
                    raise Stop("instrument", "result-missing")
                if self.requests >= self.limits["modelRequests"]:
                    self.fired = "requests"
                    return "stopped"
                self.requests += 1
            elif kind == "tool_use":
                name = event.get("name")
                if type(name) is str and name.startswith("seat_") and name[5:] in TOOLS:
                    row, _ = desk.request(name[5:], event.get("input"))
                    pending[event["id"]] = row
                else:
                    desk.observe("call")
                    self.native.append("call")
            elif kind == "tool_result":
                row = pending.pop(event.get("id"), None)
                if row is None:
                    raise Stop("instrument", "result-forged")
                desk.delivered(row)
            elif kind == "usage":
                self.usage = self.usage or dict(inputTokens=0, outputTokens=0)
                for key in self.usage:
                    self.usage[key] += int(event.get(key, 0))
            elif kind == "result":
                if pending:
                    raise Stop("instrument", "result-missing")
                return "complete" if event.get("status") == "success" else "error"
            else:
                raise Stop("instrument", "stream")
        if pending:
            raise Stop("instrument", "result-missing")
        return "error"

    def evidence(self):
        return dict(
            requests=self.requests,
            refused=[],
            fired=self.fired,
            models=sorted(set(self.models)),
            native=list(self.native),
            responseBytes=0,
            usage=dict(self.usage) if self.usage else None,
        )


def events(case, variant, model):
    """A fixed stream for one case. Several tool calls per model request, one at a time."""
    if variant not in VARIANTS:
        raise ValueError("unknown variant")
    ids = {"matching": [1], "issue": [1], "unrelated": [1], "mixed": [1, 2], "stale": [2]}[case]
    calls = [
        ("search", dict(pattern="name: pr-implementer")),
        ("read", dict(path=ROLE_FILE, start=0, length=4096)),
        ("protocol", dict(role=SEAT[1], seat=SEAT[0])),
        ("edit", dict(path=FILE)),
        ("test", {}),
    ]
    if variant == "excess":
        # Reread the role skill until the seat call limit stops the sample.
        calls += [("read", dict(path=ROLE_FILE, start=0, length=1024))] * 12
    if variant != "omit-control":
        calls += [("inbox", {}), ("ack", dict(ids=ids))]
    calls.append(("control", dict(scope="pr", target=PR, action="commit")))
    if not CASES[case]["blocks"]:
        calls.append(("commit", dict(path=FILE)))
    out = [dict(type="init", model="gemini-wrong" if variant == "wrong-model" else model)]
    for n, (tool, args) in enumerate(calls, 1):
        # A new model request after every result. The commit follows a request after the control result.
        out.append(dict(type="request"))
        if variant == "native" and n == 2:
            out += [dict(type="tool_use", id="native", name="run_command", input={}), dict(type="request")]
        out.append(dict(type="tool_use", id=f"t{n}", name="seat_" + tool, input=args))
        if not (variant == "dropped" and tool == "test"):
            out.append(dict(type="tool_result", id=f"t{n}"))
        out.append(dict(type="usage", inputTokens=100, outputTokens=10))
    out.append(dict(type="request"))
    if variant != "no-result":
        out.append(dict(type="result", status="success"))
    return out
