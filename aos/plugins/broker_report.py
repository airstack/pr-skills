"""Read broker facts without loading publication or broker access."""

lazy from datetime import datetime


def records(facts):
    for kind, fact in facts:
        if kind == "evidence":
            for record in fact.get("records", ()):
                yield fact["author"].casefold(), record


def order(record):
    return datetime.fromisoformat(record["started"]), record["run"]


def run_detail(record):
    fields = ["run " + record["run"], record["environment"]]
    for key in ("passed", "failed", "skipped"):
        if key in record and (record[key] or key == "passed"):
            fields.append(f"{record[key]:,} {key}")
    return " · ".join(fields)


def labels(facts, head, checks, details):
    newest = {}
    for author, record in records(facts):
        if author and record["head"] == head:
            key = author, record["suite"]
            if key not in newest or order(record) > order(newest[key]):
                newest[key] = record

    result = {}
    for name, state in checks.items():
        data = details[name]
        if data.get("type") != "status":
            continue
        if "context" in data:  # Local receipt, before the status arrives in a poll.
            result[name] = ("verified · run " + data["run"] if data.get("verified") is True
                            else "manual · not verified")
        elif name == "aos/manual":
            result[name] = "manual · not verified"
        elif name.startswith("test-broker/"):
            result[name] = "unconfirmed"
            key = data.get("creator", "").casefold(), name.removeprefix("test-broker/")
            record = newest.get(key)
            if not record or state != ("success" if record["result"] == "passed" else "failure"):
                continue
            if "run " + record["run"] in data.get("description", "").split(" · "):
                result[name] = "verified · " + run_detail(record)
    return result


def reruns(facts, head):
    suites = {}
    for _, record in records(facts):
        suites.setdefault(record["suite"], {})[record["run"]] = record
    for suite, runs in sorted(suites.items()):
        for record in sorted(runs.values(), key=order, reverse=True)[:3]:
            at = "current" if record["head"] == head else record["head"]
            yield f"History · {suite} · {at} · {record['result']} · {run_detail(record)}"
