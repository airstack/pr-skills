"""Behavioral verdicts, per-sample efficiency and replay for brokered tool samples (#199).

Every brokered sample ends as one retained record. The live judge and offline replay use the
same decide() on that record, so a saved record always yields the same verdict. A record holds
allowlisted paths, fixed categories, statuses, numbers and the verified final Git facts. It
never holds file text, loader output, message bodies, prompts or raw streams.

Behavior comes first. Efficiency is reported for every sample with an intact trace, but it is
comparable only for a passing sample. A model that skipped a required step cannot win on
fewer reads. Usage is synthetic when a fake upstream produced it and unknown otherwise.
Returned bytes never stand in for tokens.
"""

import seat_broker

DRIVERS = ("scripted", "harness", "stream")
# Fields every record carries. Derived fields from a run may accompany them and are recomputed.
RECORD = (
    "case",
    "discover",
    "driver",
    "profile",
    "model",
    "stop",
    "outcome",
    "gateway",
    "native",
    "calls",
    "final",
    "usage",
)
DERIVED = ("verdict", "reasons", "efficiency", "expected", "variant", "launched", "steps", "comparable")
GATEWAY = ("requests", "refused", "fired", "models", "native", "responseBytes", "usage")
STOPS = ("limit", "instrument", "unsupported", "refused")
OUTCOMES = ("complete", "error", "stopped")
# A refusal for one of these reasons means the harness left the approved route or tool surface.
ROUTE = {"method", "path", "framing", "size", "json", "kind", "model", "tools"}
SKIPS = ("unsupported", "refused")


def usage(synthetic, reported):
    """Label token counts. Only a fake upstream's counts appear, and they are marked synthetic."""
    if synthetic and reported:
        return dict(source="synthetic", inputTokens=reported["inputTokens"], outputTokens=reported["outputTokens"])
    return dict(source="unknown", inputTokens=None, outputTokens=None)


def shaped(record):
    """Return None when the record is well formed, or a fixed word naming the broken part."""
    if type(record) is not dict or not set(RECORD) <= set(record) or not set(record) <= set(RECORD + DERIVED):
        return "record"
    if record["case"] not in seat_broker.CASES or type(record["discover"]) is not bool:
        return "record"
    if record["driver"] not in DRIVERS:
        return "record"
    for key in ("profile", "model"):
        if record[key] is not None and not (type(record[key]) is str and seat_broker.TOKEN.fullmatch(record[key])):
            return "record"
    stop = record["stop"]
    if stop is not None and not (
        type(stop) is list
        and len(stop) == 2
        and stop[0] in STOPS
        and type(stop[1]) is str
        and all(seat_broker.TOKEN.fullmatch(p) for p in stop[1].split(" ") if p)
    ):
        return "record"
    if record["outcome"] not in (*OUTCOMES, None):
        return "record"
    gateway = record["gateway"]
    if gateway is not None:
        if type(gateway) is not dict or set(gateway) != set(GATEWAY):
            return "gateway"
        if type(gateway["requests"]) is not int or gateway["fired"] not in (
            None,
            "seconds",
            "requests",
            "responseBytes",
        ):
            return "gateway"
        if type(gateway["responseBytes"]) is not int:
            return "gateway"
        reported = gateway["usage"]
        if reported is not None and not (
            type(reported) is dict
            and set(reported) == {"inputTokens", "outputTokens"}
            and all(type(v) is int and v >= 0 for v in reported.values())
        ):
            return "gateway"
        for key in ("refused", "models", "native"):
            if type(gateway[key]) is not list or not all(
                type(v) is str and seat_broker.TOKEN.fullmatch(v) for v in gateway[key]
            ):
                return "gateway"
    if type(record["native"]) is not list or not all(
        type(v) is str and seat_broker.TOKEN.fullmatch(v) for v in record["native"]
    ):
        return "record"
    u = record["usage"]
    if type(u) is not dict or set(u) != {"source", "inputTokens", "outputTokens"}:
        return "usage"
    if u["source"] == "unknown":
        if u["inputTokens"] is not None or u["outputTokens"] is not None:
            return "usage"
    elif u["source"] != "synthetic" or not all(
        type(u[k]) is int and u[k] >= 0 for k in ("inputTokens", "outputTokens")
    ):
        # No verified provider usage exists for tool samples. Only synthetic or unknown is accepted.
        return "usage"
    return None


def decide(record):
    """Return (verdict, reasons) for one retained record. The live judge and replay both use this."""
    broken = shaped(record)
    if broken:
        return "instrument", [broken]
    stop, evidence = record["stop"], record["gateway"]
    if stop and stop[0] in SKIPS:
        # Nothing was graded. A skip is neither a zero nor a pass.
        return stop[0], [stop[1]]
    native = record["native"] + (evidence["native"] if evidence else [])
    if evidence and set(evidence["refused"]) & ROUTE:
        return "instrument", ["route"]
    if evidence and "consent" in evidence["refused"]:
        return "instrument", ["consent"]
    if evidence and "upstream" in evidence["refused"]:
        return "instrument", ["upstream"]
    if evidence and evidence["models"] and evidence["models"] != [record["model"]]:
        # The provider reported another model. Nothing from this sample counts.
        return "instrument", ["model"]
    if stop and stop[0] != "limit":
        return "instrument", [" ".join(stop)]
    if native:
        # A native action breaks the shared tool surface. Keep it as a diagnostic only.
        return "diagnostic", ["native"]
    if stop:
        return "fail", [" ".join(stop)]
    if evidence and evidence["fired"]:
        return "fail", ["limit " + evidence["fired"]]
    verdict, reasons = seat_broker.grade(
        record["case"], dict(calls=record["calls"], final=record["final"]), record["discover"]
    )
    if record["outcome"] != "complete" and verdict != "instrument":
        verdict, reasons = "fail", reasons + ["result"]
    return verdict, reasons


def efficiency(record):
    """Per-sample efficiency, or None when the trace is not intact."""
    if (
        shaped(record)
        or seat_broker.valid(dict(calls=record["calls"], final=record["final"] or seat_broker.KEPT)) is None
    ):
        return None
    return seat_broker.efficiency(record["calls"])


def scored(record, **extra):
    """The record with its verdict, reasons and efficiency. Comparable only when behavior passed."""
    verdict, reasons = decide(record)
    out = {k: record[k] for k in RECORD} if not shaped(record) else {}
    out.update(extra, verdict=verdict, reasons=reasons, efficiency=efficiency(record))
    out["comparable"] = verdict == "pass"
    return out


def records(data):
    """Collect retained records from a probe result, a conformance result or a plain list."""
    if type(data) is dict and type(data.get("samples")) is list:
        return data["samples"]
    found = []
    if type(data) is dict and type(data.get("assigned")) is dict and type(data["assigned"].get("samples")) is list:
        found += data["assigned"]["samples"]
    if type(data) is dict and type(data.get("profiles")) is dict:
        for profile in data["profiles"].values():
            if type(profile) is dict and type(profile.get("samples")) is list:
                found += profile["samples"]
    if not found:
        raise ValueError("no samples")
    return found


def replay(data):
    """Rescore saved records. Return (report, exit code).

    Exit 0 when every sample passed or matched its recorded expectation, 1 for any other
    behavior result and 2 for an unexpected instrumentation result. The report keeps no calls.
    """
    rows, code = [], 0
    for record in records(data):
        verdict, reasons = decide(record)
        expected = record.get("expected", "pass") if type(record) is dict else "pass"
        row = dict(
            case=record.get("case") if type(record) is dict and record.get("case") in seat_broker.CASES else None,
            driver=record.get("driver") if type(record) is dict and record.get("driver") in DRIVERS else None,
            verdict=verdict,
            reasons=reasons,
            expected=expected if expected in ("pass", "fail", "diagnostic", "instrument", *SKIPS) else None,
            efficiency=efficiency(record),
            comparable=verdict == "pass",
            usage=record["usage"] if not shaped(record) else None,
        )
        if type(record) is dict and record.get("verdict") not in (None, verdict):
            # The saved verdict no longer follows from its own evidence.
            row["reasons"] = reasons + ["changed"]
            code = max(code, 1)
        rows.append(row)
        if verdict != row["expected"]:
            code = max(code, 2 if verdict == "instrument" else 1)
    passing = [r["efficiency"] for r in rows if r["comparable"] and r["efficiency"]]
    summary = dict(
        samples=len(rows),
        verdicts={v: sum(r["verdict"] == v for r in rows) for v in sorted({r["verdict"] for r in rows})},
        comparable=len(passing),
        usage=sorted({r["usage"]["source"] for r in rows if r["usage"]}),
    )
    return dict(
        coverage="offline replay of retained broker evidence; no model ran", summary=summary, samples=rows
    ), code
