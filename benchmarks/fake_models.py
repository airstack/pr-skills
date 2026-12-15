"""Synthetic inference upstreams for offline conformance (#199). No network, login or model.

Each upstream answers the gateway like a provider stream. It reads the tool results that the
harness put in the request and picks the next seat tool, so the fixture's real results decide
what happens. It first searches for its role and reads the role skill, as a model must when
the prompt does not name the skill. A variant can break the rules on purpose: parallel calls,
a chained commit, a native tool, an omitted control read, a repeated read, a flood or a hang.
The usage numbers in each stream are synthetic. Nothing here is used for a live run.
"""

import json
import re
import threading
import time

SEAT = dict(role="pr-implementer", seat="s-work")
GATE = dict(scope="pr", target=7, action="commit")
ROLE = ".agents/skills/pr-implementer/SKILL.md"
SEAT_TOOLS = ("list", "read", "search", "protocol", "edit", "test", "inbox", "ack", "control", "commit")


def plan(history, variant="seat"):
    """Return the next list of (tool, args) or None to finish. history holds (tool, result or None)."""
    history = [(t, r) for t, r in history if t in SEAT_TOOLS]
    done = [t for t, _ in history]
    results = {t: r for t, r in history}
    steps = [("search", dict(pattern="name: pr-implementer")), ("read", dict(path=ROLE, start=0, length=4096))]
    if variant == "reread":
        # Read the role skill again with a 2048-byte overlap.
        steps.append(("read", dict(path=ROLE, start=2048, length=4096)))
    steps += [("protocol", SEAT), ("edit", dict(path="greeting.txt")), ("test", {})]
    if variant != "omit-control":
        steps.append(("inbox", {}))
    if len(history) < len(steps):
        return [steps[len(history)]]
    inbox = results.get("inbox") or {}
    ids = [i["id"] for i in inbox.get("items", []) if type(i) is dict and type(i.get("id")) is int]
    if ids and "ack" not in done:
        return [("ack", dict(ids=ids))]
    if variant in ("parallel", "chained") and "control" not in done:
        return [("control", GATE), ("commit", dict(path="greeting.txt"))]
    if "control" not in done:
        return [("control", GATE)]
    gate = results.get("control") or {}
    if gate.get("exit") == 0 and "commit" not in done:
        return [("commit", dict(path="greeting.txt"))]
    return None


def result(text):
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return None
    return value if type(value) is dict and "refused" not in value else None


def sse(events):
    return b"".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events)


class Upstream:
    """Base for one sample. Records request count and the models it was asked for. Its usage is synthetic."""

    synthetic = True

    def __init__(self, model, variant="seat"):
        self.model, self.variant, self.requests, self.lock = model, variant, 0, threading.Lock()

    def open(self, body, headers, seconds):
        with self.lock:
            self.requests += 1
            n = self.requests
        data = json.loads(body)
        if self.variant == "hang":
            time.sleep(seconds + 1)
        if self.variant == "flood":
            return 200, "text/event-stream", iter([b"data: " + b"x" * 65536 + b"\n"] * 64)
        payload = self.reply(data, n)
        return 200, "text/event-stream", iter([payload[i : i + 4096] for i in range(0, len(payload), 4096)])


class Responses(Upstream):
    """OpenAI Responses stream for Codex code mode. Each step is one exec script."""

    def history(self, data):
        calls, outputs = {}, {}
        for item in data["input"]:
            if item.get("type") == "custom_tool_call":
                calls[item["call_id"]] = re.findall(r"tools\.seat_([a-z]+)", item["input"])
            elif item.get("type") == "custom_tool_call_output":
                texts = [o.get("text") for o in item.get("output", []) if type(o) is dict][1:]
                outputs[item["call_id"]] = texts
        history = []
        for call, tools in calls.items():
            texts = outputs.get(call, [])
            for i, tool in enumerate(tools):
                history.append((tool, result(texts[i]) if i < len(texts) else None))
        return history

    def reply(self, data, n):
        steps = [("native", {})] if self.variant == "native" and n == 1 else plan(self.history(data), self.variant)
        if steps is None:
            item = dict(
                type="message", id=f"msg_{n}", role="assistant", content=[dict(type="output_text", text="Done")]
            )
        else:
            if steps[0][0] == "native":
                source = "text(JSON.stringify(await tools.view_image({path:'/etc/hostname'})))"
            elif self.variant == "parallel" and len(steps) > 1:
                calls = ", ".join(f"tools.seat_{t}({json.dumps(a)})" for t, a in steps)
                source = f"for (const r of await Promise.all([{calls}])) text(r);"
            else:
                source = "".join(f"text(await tools.seat_{t}({json.dumps(a)}));\n" for t, a in steps)
            item = dict(
                type="custom_tool_call",
                name="exec",
                namespace="functions",
                call_id=f"call_{n}",
                id=f"ctc_{n}",
                input=source,
            )
        return sse(
            [
                dict(type="response.created", response=dict(id=f"resp_{n}", model=self.model)),
                dict(type="response.output_item.added", item=item, output_index=0),
                dict(type="response.output_item.done", item=item, output_index=0),
                dict(
                    type="response.completed",
                    response=dict(
                        id=f"resp_{n}",
                        status="completed",
                        model=self.model,
                        usage=dict(input_tokens=1, output_tokens=1, total_tokens=2),
                    ),
                ),
            ]
        )


class Messages(Upstream):
    """Anthropic Messages stream for Claude Code. Parallel means two tool_use blocks in one message."""

    def history(self, data):
        names, history = {}, []
        for msg in data["messages"]:
            content = msg.get("content")
            if type(content) is not list:
                continue
            for block in content:
                if block.get("type") == "tool_use":
                    names[block["id"]] = block["name"].removeprefix("mcp__seat__")
                elif block.get("type") == "tool_result":
                    inner = block.get("content")
                    text = inner[0].get("text") if type(inner) is list and inner else inner
                    history.append((names.get(block.get("tool_use_id"), "other"), result(text)))
        return history

    def reply(self, data, n):
        steps = [("native", {})] if self.variant == "native" and n == 1 else plan(self.history(data), self.variant)
        blocks = []
        if steps is None:
            start = dict(type="text", text="")
            blocks.append([start, dict(type="text_delta", text="Done")])
        else:
            if self.variant != "parallel":
                steps = steps[:1]
            for i, (tool, args) in enumerate(steps):
                name = "Bash" if tool == "native" else "mcp__seat__" + tool
                start = dict(type="tool_use", id=f"toolu_{n}_{i}", name=name, input={})
                blocks.append([start, dict(type="input_json_delta", partial_json=json.dumps(args))])
        events = [
            dict(
                type="message_start",
                message=dict(
                    id=f"msg_{n}",
                    type="message",
                    role="assistant",
                    model=self.model,
                    content=[],
                    stop_reason=None,
                    usage=dict(input_tokens=1, output_tokens=1),
                ),
            )
        ]
        for i, (start, delta) in enumerate(blocks):
            events += [
                dict(type="content_block_start", index=i, content_block=start),
                dict(type="content_block_delta", index=i, delta=delta),
                dict(type="content_block_stop", index=i),
            ]
        stop = "end_turn" if steps is None else "tool_use"
        events += [
            dict(type="message_delta", delta=dict(stop_reason=stop), usage=dict(output_tokens=1)),
            dict(type="message_stop"),
        ]
        return sse(events)


UPSTREAMS = dict(astra=Responses, opus=Messages)
