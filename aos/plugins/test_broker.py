"""Read completed broker history. Never start a test."""

lazy import json
lazy import subprocess
lazy import re
lazy from datetime import datetime, UTC
lazy from aos.core import topics
from aos.core.store import Failure


NARROW = "narrowed run"


def history(repo, days=7, *, backfill=False, timeout=None):
    def unavailable(reason):
        return Failure("UNAVAILABLE", message=reason, next="test-broker doctor")

    try:
        reply = subprocess.run(
            ["test-broker", "usage", "--runs", "--json", "--no-color",
             "--days", str(days), "--repo", repo],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=timeout or (10 if backfill else 30),
        )
    except FileNotFoundError:
        raise unavailable("test-broker is not on the PATH")
    except subprocess.TimeoutExpired:
        raise unavailable("test-broker usage failed (timeout)")
    except OSError as exc:
        raise unavailable(f"test-broker usage failed ({exc.errno})")
    if reply.returncode:
        raise unavailable(f"test-broker usage failed ({reply.returncode})")
    try:
        data = json.loads(reply.stdout)
    except (ValueError, RecursionError):
        raise unavailable("test-broker usage returned invalid JSON")
    if not isinstance(data, dict):
        raise unavailable("test-broker usage expected an object")
    schema = data.get("schema")
    if not isinstance(schema, str) or not re.fullmatch(r"test-broker-usage/2(?:\.[0-9]+)?", schema):
        name = schema if isinstance(schema, str) else "missing"
        raise unavailable(f"test-broker answered schema {name}; AOS reads test-broker-usage/2")
    if not isinstance(data.get("runs"), list):
        raise unavailable("test-broker usage expected a runs list")
    return data["runs"]


def counts(shards):
    if not isinstance(shards, list) or not shards:
        return {}
    sums = dict(passed=0, failed=0, skipped=0)
    for shard in shards:
        try:
            for key in sums:
                value = shard["log"]["tests"][key]
                if type(value) is not int or value < 0:
                    return {}
                sums[key] += value
        except (KeyError, TypeError):
            return {}
    return dict(total=sum(sums.values()), **sums)


def timestamp(value):
    time = datetime.fromisoformat(value)
    if time.tzinfo is None:
        raise ValueError
    return time.astimezone(UTC)


def identifier(value):
    return (isinstance(value, str) and 0 < len(value) <= 128
            and value.isprintable() and " " not in value)


def match(row, tree):
    if not identifier(row.get("id")) or not identifier(row.get("suite")):
        return "malformed"
    if row.get("tree") is None:
        return "no tree recorded"
    if row["tree"] != tree:
        return "tree differs from the head (dirty or other snapshot)"
    how = row.get("endedHow") or "running"
    if how != "done" or not row.get("endedAt"):
        if how in ("infra", "error"):
            return "infrastructure failure"
        if how in ("not started", "released", "advised"):
            return how
        return f"did not complete ({how})" if isinstance(how, str) and how.isprintable() else "malformed"
    args = row.get("argsN", 0)
    if row.get("shape") != "whole" or type(args) is not int or args:
        return NARROW
    code = row.get("exitCode")
    if type(code) is not int or not 0 <= code <= 127 or code == 3:
        return f"exit {code if type(code) is int else 'null'} is not a test result"
    try:
        start, end = map(timestamp, (row.get("startedAt"), row["endedAt"]))
        if end < start:
            return "no valid times"
    except (ValueError, TypeError, OverflowError):
        return "no valid times"
    where = row.get("where")
    if not isinstance(where, str) or not where or not where.isprintable():
        return "malformed"
    return dict(
        suite=row["suite"], run=row["id"], head=row["head"], tree=tree,
        result="failed" if code else "passed", environment=where[:32],
        started=start.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        completed=end.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        **counts(row.get("shards")),
    )


def select(rows, repo, head, tree, suites=(), seat="operator", role=None):
    suites = tuple(suites)
    groups, skipped, other = {}, [], 0
    for row in rows:
        if not isinstance(row, dict):
            skipped.append(dict(reason="malformed"))
            continue
        if not isinstance(row.get("repo"), str) or row["repo"].casefold() != repo.casefold():
            continue
        if row.get("head") != head or not re.fullmatch("[0-9a-f]{40}", head):
            other += 1
            continue
        if suites and row.get("suite") not in suites:
            continue
        record = match(row, tree)
        if isinstance(record, str):
            item = dict(reason=record)
            for field, key in (("suite", "suite"), ("run", "id")):
                if identifier(row.get(key)):
                    item[field] = row[key]
            skipped.append(item)
            continue
        record["seat"] = seat
        if role:
            record["role"] = role
        groups.setdefault(record["suite"], []).append(record)
    if len(groups) > 24:
        raise Failure("USAGE", message="too many suites; use --suite")
    records = []
    for suite in sorted(groups):
        group = sorted(groups[suite], key=lambda r: (r["started"], r["run"]), reverse=True)
        records.extend(group[:3])
    return dict(records=records, skipped=skipped, other_heads=other,
                missing=sorted(set(suites).difference(groups)))


def parse(words, *, follow_board=None):
    from functools import partial
    from aos.arguments import argument_parser
    from aos.sdk import Request
    from . import workflow

    path = "pr tests publish"
    parser = argument_parser(prog="aos " + path, exit_on_error=False, allow_abbrev=False)
    arg = parser.add_argument
    arg("--board")
    arg("--inspect", metavar="ATTEMPT")
    if not any(w == "--inspect" or w.startswith("--inspect=") for w in words):
        arg("number")
        arg("--head", default="")
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument("--state", choices=("success", "failure", "pending", "error"))
        mode.add_argument("--verified", action="store_true")
        arg("--context")
        arg("--description")
        arg("--suite", action="append")
        arg("--days", type=int)
    if follow_board is not None:
        arg("--backfill", action="store_true")
        parser.set_defaults(board=follow_board)
    opts = parser.parse_args(words)
    if not opts.inspect:
        if opts.verified:
            if opts.context is not None or opts.description is not None:
                raise Failure("USAGE", message="--context and --description require --state")
            if opts.days is not None and not 1 <= opts.days <= 366:
                raise Failure("USAGE", message="--days must be 1 to 366")
        elif opts.days is not None or opts.suite:
            raise Failure("USAGE", message="--suite and --days require --verified")
        elif (opts.context or "").casefold().startswith("test-broker/"):
            raise Failure("USAGE", message="test-broker/ contexts are for verified evidence. Use --verified.")
    return Request(prepare=partial(workflow.prepare, path, opts))


def head_tree(head, timeout=5):
    if not re.fullmatch("[0-9a-f]{40}", head):
        raise Failure("UNAVAILABLE", message="Invalid PR head")
    try:
        tree = subprocess.check_output(
            ["git", "rev-parse", "--verify", "--quiet", head + "^{tree}"],
            stderr=subprocess.DEVNULL, timeout=timeout, text=True,
        ).strip()
        if re.fullmatch("[0-9a-f]{40}", tree):
            return tree
    except (OSError, subprocess.SubprocessError):
        pass
    raise Failure("UNAVAILABLE", message=f"Head {head} is not in this checkout",
                  next=f"git fetch origin {head}")


def unverified(head, skipped):
    text = f"No verified completed test-broker run covers {head} · only whole-suite runs count"
    narrow = [f"{r.get('suite', '?')} run {r.get('run', '?')}" for r in skipped if r["reason"] == NARROW]
    if narrow:
        more = f" and {len(narrow) - 5} more" if len(narrow) > 5 else ""
        text += " · narrow runs for this head: " + ", ".join(narrow[:5]) + more
    return text


def manual(action, layers, number, head):
    command = f"aos pr tests publish {number} --state success --head {head}"
    project = layers["project"]
    board = action.board
    if board and (board != project["board"] or len(set(topics.repositories(project))) > 1):
        command += f" --board {board}"
    return command


def prepare(action, snapshot, layers, seat, role):
    from dataclasses import replace
    opts = action.params
    if not opts["verified"]:
        check = dict(context=opts["context"] or "aos/manual", state=opts["state"])
        params = dict(**check, checks=[check],
                      description=opts["description"] or "Manual result · not verified")
        return replace(action, params=params, verdict=check["state"])
    if snapshot.preview:
        return action
    if action.provider not in layers.providers:
        raise Failure("UNAVAILABLE")
    head = layers.providers[action.provider].candidate(action)["head"]
    if action.head and action.head != head:
        raise Failure("CONFLICT", message="Head changed", moved=head)
    import aos
    if aos.remote:
        tree, rows = aos.remote.evidence(head)
    else:
        tree = head_tree(head)
        rows = history(action.repo, 7, backfill=True) if opts.get("backfill") else history(action.repo, opts["days"] or 7)
    alias = snapshot.alias(seat) if role else "operator"
    selection = select(rows, action.repo, head, tree, opts["suite"] or (), alias, role)
    if not selection["records"]:
        number = action.topic.split("#")[-1].removeprefix("pr:")
        raise Failure("UNAVAILABLE", message=unverified(head, selection["skipped"]),
                      next=f"Run the whole suite on a clean checkout of {head}, then aos pr tests publish {number} --verified"
                           f" · or, if the tests that your project requires passed: {manual(action, layers, number, head)}",
                      **selection)
    latest = {r["suite"]: r for r in reversed(selection["records"])}
    checks = []
    for suite in sorted(latest):
        record = latest[suite]
        checks.append(dict(context="test-broker/" + suite,
                           state="success" if record["result"] == "passed" else "failure",
                           verified=True, run=record["run"], tree=tree))
    verdict = "failure" if any(c["state"] == "failure" for c in checks) else "success"
    params = dict(mode="verified", provider="test-broker", checks=checks, **selection)
    return replace(action, params=params, head=head, verdict=verdict)


def render(services, result):
    if services.structured or "published" not in result:
        return result
    lines = [f"{result['status']} · {result['subject']} · test-broker · head {result['head']}"]
    if result.get("unchanged"):
        lines[0] += " · unchanged"
    for r in result["published"]:
        line = f"{r['suite']} · {r['result']} · run {r['run']} · {r['environment']}"
        if "total" in r:
            line += f" · {r['passed']:,} passed · {r['skipped']:,} skipped"
        lines.append(line)
    for r in result["skipped"]:
        lines.append(f"skipped · {r.get('suite','?')} · run {r.get('run','?')} · {r['reason']}")
    if result["other_heads"]:
        lines.append(f"other heads · {result['other_heads']} runs")
    for suite in result["missing"]:
        lines.append(f"Warning · missing · {suite} · no verified completed run for this head")
    return "\n".join(lines)
