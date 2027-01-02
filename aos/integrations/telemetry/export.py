"""One local pull. A final checkpoint seals the bounded JSON lines."""

import json
import os
import re
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

from aos.core import location, verdicts
from aos.core.dispatch import public_request, public_snapshot, value
from aos.core.diagnostics import typed_topic as topic
from aos.core.store import Failure
from aos.observe import settings
from aos.observe.store import record
from aos.observe.reader import open_history

EVENT = "id seq seat_id execution call type v recorded_at".split()
COMMAND = "kind call command seat role time version exit code elapsed_ms tag session skills worktree".split()
COMMAND += "model effort model_from effort_from models dispatch".split()
COMMAND += "mode flags topics work steps_dropped session_from harness agent".split()
ACTIONS = {f"pr {name}": name for name in ("create", "ready", "approve", "review", "request-changes", "merge")}
ACTIONS["pr tests publish"] = "tests-publish"
STATES = ("success", "failure", "pending", "error")


def emit(kind, rows):
    """Print pages of at most 128 rows. A collector rejects a line above 1 MiB, so keep pages well below it."""
    page, size = [], 0

    def flush():
        print('{"' + kind + '":[' + ",".join(page) + "]}")

    for row in rows:
        text = json.dumps(row, separators=(",", ":"))
        if page and (len(page) == 128 or size + len(text) > 1 << 19):
            flush()
            page, size = [], 0
        page.append(text)
        size += len(text) + 1
    if page:
        flush()


def attach(row, fact, root, sent):
    """Add the config fact. The first row of each hash in one export also carries the definition."""
    if fact := settings.public(fact):
        row["config"] = fact
        key = fact["hash"]
        if key not in sent:
            sent.add(key)
            if found := settings.load(root, key):
                row["config_def"] = found


def history(root, cursor, result, sent=None):
    sent = set() if sent is None else sent
    if not (root / "events/events.sqlite").exists():
        result.update(generation=None, floor=0, pruned_arrival=0, arrival=0, gaps=result["high"], through=0)
        print(json.dumps({"generation": None}))
        return
    with open_history(root) as db:
        legacy = db.execute("PRAGMA user_version").fetchone()[0] == 1
    if legacy:
        # Use the writer's allocation lock and atomic generation replacement.
        record(root, [])
    with open_history(root) as db:
        db.execute("BEGIN")
        generation, floor, result["pruned_arrival"] = db.execute("SELECT * FROM store").fetchone()
        print(json.dumps({"generation": generation}))
        high = db.execute("SELECT coalesce(max(arrival),0) FROM events").fetchone()[0]
        latest = db.execute("SELECT max(recorded) FROM events").fetchone()[0]
        result["latest_us"] = round((latest or 0) * 1e6)
        after = cursor.get("arrival", 0) if cursor.get("generation") == generation else 0
        through = cursor.get("through", 0) if after else 0
        if not after < through <= high:
            through = high
        retained = db.execute("SELECT count(*) FROM events WHERE seq>? AND seq<=?",
                              (floor, result["high"])).fetchone()[0]
        result.update(generation=generation, floor=floor, arrival=after, through=through,
                      gaps=max(0, result["high"] - floor - retained))
        def rows():
            for arrival, raw in db.execute(
                "SELECT arrival,payload FROM events WHERE arrival>? AND arrival<=? ORDER BY arrival LIMIT 2048",
                (after, through),
            ):
                result["arrival"] = arrival
                event = json.loads(raw)
                row = {k: event[k] for k in EVENT}
                row["topic"] = topic(event["topic"])
                if event["type"] in ("seat.started", "seat.taken_over"):
                    if facts := public_snapshot(event["data"].get("dispatch")):
                        row["dispatch"] = facts
                if event["type"] == "seat.request_observed":
                    if request := public_request(event["data"].get("requested")):
                        row["requested"] = request
                if event["type"] == "seat.configured":
                    attach(row, event["data"], root, sent)
                if event["type"] == "workflow.recorded":
                    data = event.get("data", {})
                    kind, head = data.get("kind_name"), data.get("head")
                    if isinstance(kind, str) and kind in ACTIONS:
                        row["action"] = ACTIONS[kind]
                        if isinstance(head, str) and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", head):
                            row["head"] = head
                        if kind == "pr tests publish" and data.get("state") in STATES:
                            row["state"] = data["state"]
                        if kind == "pr merge" and data.get("observed") is True:
                            row["observed"] = True
                            if type(data.get("merged_at")) in (int, float):
                                row["merged_at"] = data["merged_at"]
                            if train := topic(data.get("train")):
                                row["train"] = train
                if event["type"] in ("memory.create", "memory.update", "memory.delete"):
                    row["memory"] = dict(version=1, id=event["subject"],
                                         type=event["data"]["memory_type"], revision=event["data"]["revision"])
                if event["type"] == "wait.ended":
                    data = event["data"]
                    row.update(elapsed=data.get("elapsed"), outcome=data.get("outcome"))
                yield row
        emit("history", rows())
        # Pruning may remove the final row of a previous boundary.
        if result["arrival"] < through and not db.execute(
            "SELECT 1 FROM events WHERE arrival>? AND arrival<=?", (result["arrival"], through)
        ).fetchone():
            result["arrival"] = through
        result["behind"] = result["arrival"] < high


def read_fields(record):
    if record.get("command") == "seat start":
        expect = record.get("expect")
        targets = expect.get("targets") if isinstance(expect, dict) else None
        if not isinstance(targets, list) or len(targets) > 16:
            return {}
        fields = {k: expect[k] for k in ("role", "delegated", "source", "digest") if k in expect}
        keys = "i form alias target revision span lines at error".split()
        fields["targets"] = [{k: t[k] for k in keys if k in t} for t in targets if isinstance(t, dict)]
        return {"expect": fields}
    if record.get("command") != "read":
        return {}
    fields = {}
    summary, reads = record.get("read"), record.get("reads")
    if isinstance(summary, dict):
        keys = "selectors toc resume context max_chars chars".split()
        fields["read"] = {k: summary[k] for k in keys if k in summary}
    if isinstance(reads, list) and len(reads) <= 64:
        keys = ("i sel form alias target revision lines bytes ranges ranges_more emitted "
                "emitted_bytes omitted truncated entries error").split()
        fields["reads"] = [{k: r[k] for k in keys if k in r} for r in reads if isinstance(r, dict)]
    return fields


def commands(root, cursor, result, sent=None):
    sent = set() if sent is None else sent
    folder = root / "logs"
    table = location.mounts()
    location.check(folder, table, directory=True)
    positions = result["logs"] = {}
    remaining = 8192
    for path in sorted(folder.glob("commands-*.jsonl")):
        location.check(path, table)
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
            info = os.fstat(stream.fileno())
            key = f"{path.stem}:{info.st_dev}:{info.st_ino}"
            offset = cursor.get("logs", {}).get(key, 0)
            if offset > info.st_size:
                result["malformed"] += 1
                offset = 0
            stream.seek(offset)
            def rows():
                nonlocal remaining
                while remaining and stream.tell() < info.st_size:
                    remaining -= 1
                    line = stream.readline(info.st_size - stream.tell())
                    if not line.endswith(b"\n"):
                        stream.seek(-len(line), 1)
                        break
                    try:
                        record = json.loads(line)
                        if record.get("kind") not in ("command", "command.start"):
                            continue
                        row = {k: record[k] for k in COMMAND if k in record}
                        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", row.get("worktree") or ""):
                            row.pop("worktree", None)
                        if "dispatch" in row:
                            row["dispatch"] = public_snapshot(row["dispatch"])
                        for key in ("model", "effort"):
                            if key in row:
                                row[key] = value(row[key])
                        for key in ("model_from", "effort_from"):
                            if row.get(key) not in ("request", "config", "mixed"):
                                row.pop(key, None)
                        if "models" in row:
                            row["models"] = list(map(value, row["models"])) if isinstance(row["models"], list) else []
                        row.update(read_fields(record))
                        if isinstance(record.get("context"), dict):
                            row["context"] = {k: v for k, v in record["context"].items() if re.fullmatch("[a-z0-9_-]{1,32}", k)
                                              and v in ("delivered", "failed", "disabled")}
                        if isinstance(record.get("memory"), dict):
                            m = record["memory"]
                            safe = {k: m[k] for k in ("version", "action", "seat", "id", "revision",
                                                      "type", "count", "recorded_at") if k in m}
                            keys = "workspace memory_id memory_type revision ranges emitted_bytes truncated error sel".split()
                            safe["reads"] = [{k: r[k] for k in keys if k in r}
                                             for r in m.get("reads", [])[:64] if isinstance(r, dict)]
                            row["memory"] = safe
                        if isinstance(record.get("steering"), dict):
                            steering = record["steering"]
                            keys = "version role digest delegated listing".split()
                            safe = {k: steering[k] for k in keys if k in steering}
                            fields = "origin source kind index target revision span bytes state error alias filtered".split()
                            safe["entries"] = [{k: e[k] for k in fields if k in e}
                                               for e in steering.get("entries", [])[:96] if isinstance(e, dict)]
                            row["steering"] = safe
                        if record["kind"] == "command":
                            row["phases_ms"] = {k: record["phases_ms"][k] for k in
                                                ("startup", "lock", "handler", "commit", "output")}
                        else:
                            row.pop("exit", None)
                            row.pop("code", None)
                            if record["mode"] != "wait" or not isinstance(record["call"], str):
                                raise ValueError
                        if not isinstance(record["command"], str) or not isinstance(record["elapsed_ms"], (float, int)):
                            raise ValueError
                        stamp = round(float(record["time"]) * 1e6)
                    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
                        result["malformed"] += 1
                        continue
                    result["latest_us"] = max(result["latest_us"], stamp)
                    attach(row, record.get("config"), root, sent)
                    yield row
            emit("commands", rows())
            positions[key] = stream.tell()
            if stream.tell() < info.st_size:
                result["behind"] = True
    try:
        result["log_gap"] = (folder / "gap").stat().st_mtime_ns
    except FileNotFoundError:
        result["log_gap"] = 0


def state(db):
    db.row_factory = sqlite3.Row
    emit("seats", map(dict, db.execute(
        """SELECT s.id,s.alias,s.role,s.execution,s.retired,p.alias AS parent
           FROM seats s LEFT JOIN seats p ON p.id=s.parent""")))
    def assignments():
        for row in db.execute("""SELECT a.id,claimant,role,status,s.topic FROM assignments a
                                 LEFT JOIN assignment_scopes s ON s.assignment=a.id"""):
            yield dict(row) | {"topic": topic(row["topic"])}
    emit("assignments", assignments())
    def prs():
        for row in db.execute("SELECT id,head,verdict,checks_dirty FROM topics WHERE id LIKE 'pr:%'"):
            if address := topic(row["id"]):
                _, checks = verdicts.current(db, address, row["head"])
                yield dict(topic=address, head=row["head"], verdict=row["verdict"],
                           dirty=bool(row["checks_dirty"]), total=len(checks),
                           failed=sum(v in verdicts.FAILED for v in checks.values()),
                           passed=sum(v in verdicts.PASSING for v in checks.values()))
    emit("prs", prs())


def run(layers, protocol, probe):
    root = Path(layers["directory"])
    source = layers["project"]["id"] + ":" + layers["database_uuid"]
    primary = Path(layers["sources"]["project.id"]).parents[2]
    from aos.host.config import validate_docs

    docs = {}
    for key, value in layers["project"].get("docs", {}).items():
        try:
            validate_docs({"docs": {key: value}})
            docs[key] = value
        except ValueError:
            continue
    print(json.dumps(dict(protocol=protocol, source=source, primary=str(primary), docs=docs)))
    if probe:
        return
    try:
        cursor = json.loads(sys.stdin.read(1 << 20))
        if not isinstance(cursor, dict) or not isinstance(cursor.get("logs", {}), dict):
            raise ValueError
        for value in (cursor.get("arrival", 0), cursor.get("through", 0),
                      cursor.get("latest_us", 0), *cursor.get("logs", {}).values()):
            if type(value) is not int or not 0 <= value < 2**63:
                raise ValueError
    except ValueError:
        raise Failure("USAGE", message="Expected a JSON checkpoint on stdin. Start with {}.") from None
    if cursor.get("source") != source:
        cursor = {}
    uri = location.sqlite_uri(root / "state/state.sqlite")
    with closing(sqlite3.connect(uri + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        high, identity = db.execute("SELECT seq,database_uuid FROM project").fetchone()
        if identity != layers["database_uuid"]:
            raise Failure("FENCED", message="Project replaced during export")
        runtime = layers["runtime"]
        debug = runtime["log"]["level"] in ("debug", "trace") and all(
            role.get("log", {}).get("level", "debug") in ("debug", "trace")
            for role in runtime["roles"].values()
        )
        result = dict(source=source, high=high, observed_us=time.time_ns() // 1000,
                      losses=0, malformed=0, latest_us=0, behind=False,
                      debug=debug)
        state(db)
    losses = root / "events/losses"
    location.check(losses, location.mounts())
    if losses.exists():
        result["losses"] = sum(int(line.split()[0]) for line in losses.read_text().splitlines())
    sent = set()
    history(root, cursor, result, sent)
    commands(root, cursor if cursor.get("generation") == result["generation"] else {}, result, sent)
    if cursor.get("generation") == result["generation"]:
        result["latest_us"] = max(result["latest_us"], cursor.get("latest_us", 0))
    print(json.dumps({"checkpoint": result}))
