"""Opt-in invocation diagnostics. Only allowlisted metadata crosses the writer socket."""

import json
import os
import time
lazy import signal
from contextlib import closing
from heapq import nlargest
from pathlib import Path

import aos
from aos import VERSION
from aos.core import uid
from aos.core.diagnostics import scrub
from aos.core.location import check, mounts
from aos.host.config import LOG_LEVELS, MACHINE, home
from .store import Writer, loss, prune_logs


def ms(seconds):
    return round(seconds * 1000, 3)


def terminate(signum, frame):
    raise SystemExit(143)


class Invocation:
    def __init__(self, layers, started, command, mode):
        self.started, self.ready = started, time.monotonic()
        self.command, self.mode = command, mode
        self.help = command == "--help"
        self.default = self.level = layers["runtime"]["log"]["level"]
        self.default_show = self.show_call = layers["runtime"]["log"].get("show_call", True)
        self.roles = layers["runtime"].get("roles", {})
        self.parent = self.previous_signal = None
        self.project = scrub(layers["project"]["id"])
        if "directory" in layers:
            self.root = Path(layers["directory"])
        else:
            self.root = home() / "projects" / layers["project"]["id"]
        self.limits = {k: layers.get("machine", MACHINE)[k] for k in ("log_days", "log_bytes")}
        self.call = uid()
        self.seat = self.alias = self.role = self.output = None
        self.token = None
        self.layers = layers
        self.db = None
        self.parsers = []
        self.topics = set()
        self.steps = []
        self.lock = self.commit = 0
        self.events = self.outbox = self.wakes = self.dropped = 0

    def select(self, role):
        settings = self.roles.get(role, {}).get("log", {})
        self.level = settings.get("level", self.default)
        self.show_call = settings.get("show_call", self.default_show)

    def shows(self, status):
        return self.show_call and self.written(status)

    def start_wait(self, writer):
        if self.mode != "wait" or self.level not in ("debug", "trace"):
            return
        try:
            if not aos.remote:
                self.previous_signal = signal.signal(signal.SIGTERM, terminate)
        except ValueError:
            pass  # A test or embedded caller may dispatch on a non-main thread.
        try:
            self.send([dict(time=time.time(), kind="command.start", mode="wait", level="debug",
                            elapsed_ms=ms(time.monotonic() - self.started), status="started", **self.attributes())], writer)
        except Exception:
            pass

    def context(self):
        if self.level == "trace":
            return dict(command=self.command, call=self.call, project={"id": self.project},
                        directory=str(self.root), machine=self.limits, runtime={"log": {"level": "trace"}})

    def measure(self, kind, function, *args, **fields):
        started = time.monotonic()
        status = "error"
        try:
            result = function(*args)
            status = "ok"
            return result
        finally:
            self.step(kind, started, status, **fields)

    def timing(self, first, acquired, prepared, ended, retries, outcome):
        self.lock += (acquired or ended) - first
        if prepared:
            self.commit += ended - prepared

    def named(self, value):
        from aos.core.diagnostics import typed_topic

        if topic := typed_topic(value):
            self.topics.add(topic)

    def attributes(self):
        fields = {}
        if self.topics:
            fields["topics"] = sorted(self.topics)[:8]
        if self.dropped:
            fields["steps_dropped"] = self.dropped
        if self.db is not None and self.seat:
            try:
                from aos.core.diagnostics import typed_topic

                rows = self.db.execute("""
                    SELECT DISTINCT s.topic FROM assignments a JOIN assignment_scopes s ON s.assignment=a.id
                    WHERE a.claimant=? AND a.status='claimed' AND (s.topic LIKE 'pr:%' OR s.topic LIKE 'issue:%')
                    ORDER BY s.topic LIMIT 8""", (self.seat,))
                if work := [topic for (value,) in rows if (topic := typed_topic(value))]:
                    fields["work"] = work
            except Exception:
                pass
        if self.layers["runtime"].get("telemetry", {}).get("enabled"):
            try:
                from aos.integrations.telemetry.labels import labels
                fields.update(labels(self.layers, self.db, self.token, self.command))
                if getattr(self, "dispatch", None):
                    fields["dispatch"] = self.dispatch
                if getattr(self, "config", None):
                    fields["config"] = self.config
                elif self.mode != "dry-run" and self.command != "seat protocol":
                    from aos.observe import settings
                    if key := settings.remember(self.layers):
                        fields["config"] = {"hash": key}
                if getattr(self, "context_states", None):
                    fields["context"] = self.context_states
            except Exception:
                pass
        return fields

    def committed(self, events):
        self.events += len(events)
        for event in events:
            try:
                self.named(event.get("topic"))
            except Exception:
                pass
            if event["type"] == "sync.requested":
                self.outbox += 1
            elif event["type"] == "wait.started":
                self.step("wait.arm", self.ready)
            elif event["type"] == "wait.ended" and "elapsed" in event["data"]:
                data = event["data"]
                kind = "wait.timeout" if data["outcome"] == "timeout" else "wait.wake"
                self.step(kind, time.monotonic() - data["elapsed"])

    def inspect(self, host):
        self.wakes = len(host.store.wake_targets)
        try:
            row = host.store.db.execute("SELECT alias, role FROM seats WHERE id=?", (self.seat,)).fetchone()
            if row:
                self.alias, self.role = (scrub(v) if v else None for v in row)
                if row[1]:
                    self.select(row[1])
                self.db = host.store.db
        except Exception:
            pass

    def step(self, kind, start, status="ok", **fields):
        if self.level == "trace":
            self.extend([dict(time=time.time(), level="trace", kind=kind, status=status,
                              elapsed_ms=ms(time.monotonic() - start), **fields)])

    def extend(self, steps):
        remaining = 256 - len(self.steps)
        self.steps.extend(steps[:remaining])
        self.dropped += max(0, len(steps) - remaining)

    def row_level(self, status):
        if status:
            return "warn" if status in (3, 4, 5, 6) else "error"
        return "info" if self.help or self.mode in ("write", "wait") else "debug"

    def written(self, status):
        return LOG_LEVELS.index(self.row_level(status)) <= LOG_LEVELS.index(self.level)

    def finish(self, argv, status, code, writer=None):
        if self.previous_signal is not None:
            signal.signal(signal.SIGTERM, self.previous_signal)
        if not self.written(status):
            return
        end = time.monotonic()
        output = self.output or end
        known = {key for parser in self.parsers for key in parser._option_string_actions}
        known.add("--help")
        known.update(word for word in self.command.split() if word.startswith("--"))
        flags = sorted({arg.partition("=")[0] for arg in argv} & known)
        phases = dict(startup=ms(self.ready - self.started), lock=ms(self.lock),
                      handler=ms(max(0, output - self.ready - self.lock - self.commit)),
                      commit=ms(self.commit), output=ms(end - output))
        row = dict(time=time.time(), level=self.row_level(status), kind="command", mode=self.mode,
                   flags=flags, exit=status, code=scrub(code), version=VERSION or "0.10.0-dev",
                   elapsed_ms=ms(end - self.started), phases_ms=phases,
                   events=self.events, wakes=self.wakes, outbox=self.outbox)
        if not status and hasattr(self, "expect"):
            row["expect"] = self.expect
        if hasattr(self, "memory") and (not status or self.memory["action"] == "read"):
            row["memory"] = self.memory
        if not status and hasattr(self, "steering"):
            row["steering"] = self.steering
        if hasattr(self, "reads"):
            row.update(read=self.read, reads=self.reads)
        row.update(self.attributes())
        self.send([row, *self.steps], writer)

    def flush(self, writer=None):
        try:
            self.send(self.steps, writer)
        except Exception:
            pass
        self.steps = []
        self.dropped = 0

    def send(self, rows, writer=None):
        common = dict(call=self.call, project=self.project, command=scrub(self.command),
                      seat=self.alias, role=self.role)
        if self.parent:
            common["parent"] = self.parent
        packet = dict(common=common, rows=rows, limits=self.limits, dropped=self.dropped)
        if writer:
            writer.send(packet)
        else:
            with closing(Writer(self.root)) as channel:
                channel.send(packet)


def append(root, packet):
    folder = root / "logs"
    rows = packet["rows"]
    try:
        table = mounts()
        check(folder, table, directory=True)
        now = time.time()
        path = folder / f"commands-{int(now // 3600)}.jsonl"
        check(path, table)
        fd = os.open(path, os.O_CREAT | os.O_NOFOLLOW | os.O_APPEND | os.O_WRONLY | os.O_NONBLOCK, 0o600)
        with os.fdopen(fd, "ab", buffering=0) as stream:
            for row in rows:
                line = (json.dumps(packet["common"] | row, separators=(",", ":")) + "\n").encode()
                if stream.write(line) != len(line):
                    loss(root / "events", 1, "log_short")
        if packet["dropped"]:
            loss(root / "events", packet["dropped"], "log_overflow")
        prune_logs(root, packet["limits"], now)
    except (OSError, ValueError):
        loss(root / "events", len(rows), "log_write")


def read(root, structured, *, limit=100, since=0, **filters):
    if not 1 <= limit <= 256 or filters.get("level", "debug") not in LOG_LEVELS[1:]:
        raise ValueError("Invalid log query")

    def matches():
        folder = root / "logs"
        if folder.is_symlink():
            return
        for path in folder.glob("commands-*.jsonl"):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                with path.open("rb") as stream:
                    for line in stream:
                        try:
                            row = json.loads(line)
                            if not {"seat", "command", "level", "kind", "call", "elapsed_ms"} <= row.keys():
                                continue
                            if row["time"] >= since and all(row.get(k) == v for k, v in filters.items()):
                                yield row
                        except (ValueError, KeyError, TypeError, AttributeError):
                            continue
            except OSError:
                continue

    rows = nlargest(limit, matches(), key=lambda r: r["time"])
    if structured:
        return rows
    lines = []
    for row in rows:
        detail = " ".join(row[k] for k in ("kind", "method", "endpoint", "tool") if k in row)
        outcome = row.get("code", row.get("status"))
        lines.append(
            f"{row['time']:.3f} {row['level']} {row['call']} {row['seat'] or '-'} "
            f"{row['command']} {detail} {outcome} {row['elapsed_ms']}ms"
        )
    return "\n".join(lines)


def worker(context, kind, function, *args):
    """Keep child diagnostics separate from the foreground command summary."""
    import aos

    started = time.monotonic()
    trace = aos.trace = Invocation(context, started, context["command"], "worker")
    if kind == "helper":
        trace.parent = context["call"]
    else:
        trace.call = context["call"]
    status = "error"
    try:
        result = function(*args)
        status = "ok"
        return result
    finally:
        aos.trace = None
        trace.step(kind, started, status)
        trace.flush()


def call_rows(root, call, level, limit):
    folder = root / "logs"
    command, rows, helpers = None, [], {}
    needle = f'"call":"{call}"'.encode()
    parent = f'"parent":"{call}"'.encode()
    if not folder.is_symlink():
        for path in folder.glob("commands-*.jsonl"):
            if path.is_symlink() or not path.is_file():
                continue
            try:
                with path.open("rb") as stream:
                    for line in stream:
                        if needle not in line and parent not in line:
                            continue
                        try:
                            row = json.loads(line)
                            kind = row["kind"]
                            if (not isinstance(row["time"], (int, float))
                                    or not isinstance(row["elapsed_ms"], (int, float))
                                    or not isinstance(kind, str) or not isinstance(row["call"], str)):
                                continue
                            if kind == "command" and (
                                    type(row["events"]) is not int or type(row["exit"]) is not int
                                    or not all(isinstance(row[k], str) for k in ("command", "mode", "code"))
                                    or not isinstance(row.get("phases_ms", {}), dict)):
                                continue
                            if row["call"] == call:
                                if kind == "command":
                                    command = row
                                elif kind == "command.start" or level is None or row["level"] == level:
                                    rows.append(row)
                            elif row.get("parent") == call and kind not in ("command", "command.start"):
                                key = row["call"]
                                if len(helpers) < 8 or key in helpers:
                                    helpers[key] = helpers.get(key, 0) + 1
                        except (KeyError, TypeError, ValueError):
                            continue
            except OSError:
                continue
    rows.sort(key=lambda row: row["time"])
    selected = []
    for row in rows:
        if row["kind"] == "command.start":
            selected.append(row)
        elif limit:
            selected.append(row)
            limit -= 1
    return command, selected, helpers


def call_history(root, call, reasons):
    import sqlite3
    from .reader import page

    history = dict(status="unknown", events=[], found=0)
    try:
        result = page(root, call=call, limit=256)
        history.update(events=result["events"], found=len(result["events"]))
        if history["found"] == 256 and page(root, result["cursor"], call=call, limit=1)["events"]:
            cursor = json.dumps(result["cursor"], separators=(",", ":"))
            history.update(status="more", next=f"aos events read --call {call} --cursor '{cursor}'")
    except (ValueError, sqlite3.Error, OSError):
        reasons.add("unavailable")
    return history


def missing_reasons(root, start, log_missing, reasons):
    try:
        with (root / "events/losses").open() as stream:
            for line in stream:
                try:
                    n, reason, stamp = line.split()
                    if reason.startswith("log_") == log_missing and float(stamp) >= start and int(n) > 0:
                        reasons.add("lost")
                        break
                except ValueError:
                    continue
    except OSError:
        pass


def joined(root, structured, *, call, effective, level=None, limit=256, original_level=None):
    import sqlite3
    from .reader import open_history
    from aos.core.store import Failure

    if not 1 <= limit <= 256 or (level is not None and level not in LOG_LEVELS[1:]):
        raise Failure("USAGE", message="Invalid log query")
    command, rows, counts = call_rows(root, call, level, limit)
    reasons = set()
    history = call_history(root, call, reasons)
    helpers = [dict(call=key, steps=count, history=call_history(root, key, reasons))
               for key, count in counts.items()]
    now = time.time()
    if command:
        state = "complete"
        expected = history["expected"] = command["events"]
        if history["status"] != "more":
            history["status"] = "complete" if history["found"] >= expected else "partial"
        if history["status"] == "partial":
            start = command["time"] - command["elapsed_ms"] / 1000
            if now - command["time"] < 5:
                reasons.add("pending")
            try:
                with open_history(root) as db:
                    floor, = db.execute("SELECT floor FROM store").fetchone()
                    oldest, = db.execute("SELECT min(recorded) FROM events").fetchone()
                    first = history["events"][0]["seq"] if history["found"] else floor + 1
                    if (floor and first - (expected - history["found"]) <= floor) or (floor and oldest and oldest > start):
                        reasons.add("pruned")
            except (sqlite3.Error, OSError, ValueError):
                reasons.add("unavailable")
            missing_reasons(root, start, False, reasons)
    elif any(row["kind"] == "command.start" for row in rows):
        state = "unfinished"
        reasons.add("killed or still running")
    else:
        state = "missing" if history["found"] else "unknown"
        start = history["events"][0]["recorded_at"] if history["found"] else now
        if state == "unknown":
            reasons.add("ID may be wrong")
        elif (original_level(history["events"][0]) if original_level else effective) in ("off", "error", "warn"):
            reasons.add("level")
        try:
            if (root / "logs/gap").stat().st_mtime >= start:
                reasons.add("pruned")
        except OSError:
            pass
        missing_reasons(root, start, True, reasons)
    coverage = dict(log=state, history=history["status"], reasons=sorted(reasons))
    if structured:
        return dict(call=call, command=command, rows=rows, helpers=helpers, history=history, coverage=coverage)
    return render_call(call, command, rows, helpers, history, coverage)


def render_call(call, command, rows, helpers, history, coverage):
    from datetime import datetime, UTC

    lines = [f"call {call} · no command record"]
    if command:
        c = command
        stamp = datetime.fromtimestamp(c["time"], UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
        lines = [f"call {call} · {c['command']} · {c.get('seat') or '-'} {c.get('role') or '-'} · "
                 f"exit {c['exit']} {c['code']} · {c['elapsed_ms']} ms",
                 f"  at {stamp} · {c['mode']} · aos {c.get('version', '-')} · tag {c.get('tag', '-')}"]
        if c.get("topics") or c.get("work"):
            lines.append("  " + " · ".join(k + " " + ", ".join(c[k]) for k in ("topics", "work") if c.get(k)))
        lines.append("  phases " + " · ".join(f"{k} {v}" for k, v in c.get("phases_ms", {}).items()))
    lines.append(f"steps {sum(row['kind'] != 'command.start' for row in rows)}")
    for row in rows:
        offset = f"{(row['time'] - command['time']) * 1000:.1f} ms" if command else "-"
        detail = " ".join(str(row[k]) for k in ("kind", "method", "endpoint", "tool", "status") if k in row)
        lines.append(f"  {offset}  {detail} {row['elapsed_ms']} ms")
    lines.append(f"history {history['found']}/{history.get('expected', '?')} {history['status']}")
    for event in history["events"]:
        lines.append(f"  {event['seq']}  {event['type']}  {event.get('topic') or '-'}")
    if "next" in history:
        lines.append(history["next"])
    for helper in helpers:
        lines.append(f"helper {helper['call']} · {helper['steps']} steps · history {helper['history']['found']}")
    lines.append(f"coverage log {coverage['log']} · history {coverage['history']}")
    if coverage["reasons"]:
        lines[-1] += " · " + " · ".join(coverage["reasons"])
    return "\n".join(lines)
