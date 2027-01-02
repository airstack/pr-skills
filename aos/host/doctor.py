"""Local diagnostics. Never construct a Host, start duties or refresh threads."""

import json
import platform
import sqlite3
import sys
import time
from contextlib import closing, contextmanager
from pathlib import Path
from types import SimpleNamespace

from aos import VERSION
from aos.core import claims, location, reports, store, waits
lazy from aos.core import machines
from aos.observe import reader
from . import config, installation, pin, projects
from .catalog import DOCTOR


class ConcurrentWrite(Exception):
    pass


@contextmanager
def snapshot(path, shared=False):
    location.database(path, location.mounts())
    wal = Path(str(path) + "-wal")
    if shared and Path(str(path) + "-shm").exists():
        # Constant writes leave no quiet moment. An ordinary read transaction gives one consistent view.
        # It updates read marks in the shared index. Without an index nobody writes, and this would create one.
        # If the last writer closes right here, empty sidecars can remain. They are valid, and the next writer uses them.
        try:
            with closing(sqlite3.connect(location.sqlite_uri(path) + "?mode=ro", uri=True, timeout=0.25)) as db:
                db.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
                db.execute("PRAGMA temp_store=MEMORY")
                db.execute("BEGIN")
                db.execute("SELECT 1 FROM sqlite_schema").fetchone()  # BEGIN alone takes no view.
                yield db
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode & 255 in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                raise ConcurrentWrite from None
            raise
        return

    def signature(file):
        stat = file.stat()
        return stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns

    def files():
        return signature(path), signature(wal) if wal.exists() else None

    # Normal SQLite readers may create sidecars or update shared read marks.
    # Use a private WAL index and reject a racing write instead of taking locks.
    before = files()
    active = before[1] and before[1][1]
    options = "?mode=ro&vfs=unix-none" if active else "?mode=ro&immutable=1"
    try:
        with closing(sqlite3.connect(location.sqlite_uri(path) + options, uri=True, timeout=0)) as db:
            if active:
                db.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
                db.execute("PRAGMA locking_mode=EXCLUSIVE")
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("BEGIN")
            yield db
    except Exception:
        # A checkpoint can move pages under this reader. That error says nothing about the data.
        if files() != before:
            raise ConcurrentWrite from None
        raise
    if files() != before:
        raise ConcurrentWrite


def state(layers, result, problem, shared=False):
    root = Path(layers["directory"])
    settings = layers["machine"]
    path = root / "state/state.sqlite"
    now = time.time()

    def age(timestamp):
        return max(0, int(now - timestamp))

    with snapshot(path, shared) as db:
        db.row_factory = sqlite3.Row
        if layers["runtime"].get("memory", {}).get("enabled"):
            from aos.memory.workspaces import sweep
            result["memory_eligible"] = sweep(root, db, layers["machine_id"],
                                              layers["runtime"]["memory"]["retention_days"])
        files = [p.stat() for p in (path, path.with_name("state.sqlite-wal")) if p.exists()]
        last_write = max(f.st_mtime for f in files)
        result["state"] = dict(schema=db.execute("PRAGMA user_version").fetchone()[0],
                               bytes=sum(f.st_size for f in files),
                               wal_bytes=sum(f.st_size for f in files[1:]),
                               last_write=int(last_write))
        if result["state"]["wal_bytes"] > 4 * store.WAL_BYTES:
            problem("Database log is large", "aos inbox --wait")
        store.database_identity(db, layers["project"]["id"])
        high, = db.execute("SELECT seq FROM project").fetchone()
        swept, backed = db.execute("SELECT swept,backed FROM maintenance").fetchone()
        result["duties"] = dict(sweep_age_s=age(swept), sweep_seconds=settings["sweep_seconds"])
        if last_write > swept + settings["sweep_seconds"]:
            problem("Sweep overdue", "aos events status")

        backlog = stuck = 0
        for delivery in reports.outbox(db, layers.providers.slots):
            backlog += 1
            stuck += bool(delivery["reason"])
        uncertain, expired = db.execute("""
            SELECT count(*) FILTER (WHERE status='uncertain' OR quarantine),
                   count(*) FILTER (WHERE status='started' AND (boot!=? OR until<=?))
            FROM attempts WHERE status IN ('started','uncertain') OR quarantine""",
            (claims.BOOT, time.monotonic())).fetchone()
        result["sync"] = dict(backlog=backlog, stuck=stuck, uncertain=uncertain, expired=expired)
        report = "aos report board:" + layers["project"]["board"]
        if stuck:
            problem("Stuck outbox deliveries", report)
        if uncertain or expired:
            problem("Uncertain or expired attempts", report)

        grace = settings["listener_grace"]
        machine = claims.Here(layers["machine_id"], root.parents[1], layers["project"]["id"])
        if claims.serving(machine):
            for line in machines.summary(db, machine):
                problem(line, "aos serve status")
        routing = layers["project"]["routing"]
        leads = routing["board"], routing["lane"]
        owner = routing["assignment"]
        if layers["runtime"]["wake"] == "off":
            owner = None
        for row in db.execute("SELECT * FROM presence WHERE retired IS NULL OR auto_memberships IS NOT NULL"):
            if waits.away(row, machine):
                continue
            seat = row["alias"] or row["id"]
            reach = waits.reachability(row, grace, machine)
            if row["role"] in leads:
                gap = waits.lead_gap(db, row["id"], row["execution"], leads, routing["assignment"], diagnostic=True)
                if gap is not None:
                    problem(f"{seat} {reach} · {gap}",
                            f"aos seat start {row['role']}, then aos inbox --wait in the background")
            if waits.parked(db, row, owner):
                continue
            if row["deadline"] is not None and reach != "listening":
                problem(f"{seat} stale or expired wait", "aos seat list --refresh")
            if row["deaf_since"] is not None and (
                row["wake_error"] or reach in ("dormant", "waiting", "archived", "missing", "retired")
            ):
                problem(f"{seat} stranded", "aos seat list --refresh")
            elif waits.warned_unknown(db, row):
                problem(f"{seat} claimed work · state unknown · check T3", "aos seat list --refresh")
            elif waits.health(db, row["id"], grace, machine=machine, park_owner=owner) == "deaf":
                problem(f"{seat} deaf", "aos seat list --refresh")
            elif reach == "dormant" and db.execute("""
                SELECT 1 FROM assignments WHERE claimant=? AND status='claimed'
                UNION ALL SELECT 1 FROM current_obligations
                WHERE seat=? AND closed IS NULL AND expires>? LIMIT 1""",
                (row["id"], row["id"], now),
            ).fetchone():
                problem(f"{seat} dormant with open work", "aos seat list --refresh")

    copies = [p.stat().st_mtime for p in (root / "backups").glob("copy-*/inventory.json")
              if not p.is_symlink() and not p.parent.is_symlink()]
    days = settings["backup_days"]
    result["backup"] = dict(age_s=age(max(copies)) if copies else None, backup_days=days,
                            copies=len(copies), backup_copies=settings["backup_copies"])
    if last_write > max(copies, default=backed) + days * 86400:
        problem("Backup overdue", "aos events status")

    history = reader.status(SimpleNamespace(root=root), high,
                            opener=lambda root: snapshot(root / "events/events.sqlite", shared))
    # History is committed asynchronously. A trailing gap can still be in flight.
    gaps = sum(end < high for _, end in history["gaps"])
    failures = history.get("maintenance_failures", 0)
    result["history"] = dict(high=high, retained=history["retained"], gaps=gaps,
                             losses=sum(history["losses"].values()), log_gap=history["log_gap"],
                             maintenance_failures=failures)
    if failures:
        problem(f"{failures} recorded maintenance failures", "aos events read --type maintenance.failed")
    if history.get("unavailable") and (root / "events/events.sqlite").exists():
        problem("History unavailable", "aos events status")
    # Nobody can repair an old gap. `aos events status` still shows it.
    if history["recent"] or history["log_gap"]:
        problem("History gaps or losses", "aos events status")


def documents(checkout, project, result, problems, roles=None, sources=None, runtime=None, primary=None):
    from aos.docs.check import Checker, installed
    from aos.docs.roots import Roots

    roots = Roots(checkout, project["docs"], project["docAliases"])
    checker = Checker(roots)
    # A worktree can have renamed a document together with its alias.
    origin_note = " · settings of the primary checkout" if primary not in (None, roots.checkout) else ""
    result["docs"] = checker.run(installed(roots), roles)
    if roles and any(r.keys() & {"startup", "references", "format"} for r in roles.values()):
        from aos.docs.steering import enabled, origin, render
        if not enabled(roles):
            problems.append(dict(message="Steering inactive", next="aos setup steering"))
        from aos.docs.when import Setup
        setup = Setup(runtime)
        seen = set()
        for role in (roles.keys() - {"*"}) | {"director"}:
            if roles.get(role, {}).get("reads"):
                problems.append(dict(message=f"Legacy roles.{role}.reads", next="Classify as inject or references"))
            _, facts = render(roles, role, sources or {}, roots=roots, setup=setup)
            for entry in facts["entries"]:
                reason = entry.get("error") or (entry["state"] if entry["state"] in ("partial", "omitted") else "")
                key = origin(entry)
                if reason and (key, reason) not in seen:
                    seen.add((key, reason))
                    name = entry.get("target") or ("@" + entry["alias"] if "alias" in entry else "")
                    problems.append(dict(
                        message=f"{key}: {name + ' · ' if name else ''}{reason}{origin_note}",
                        # The list leaves the settings of one machine out.
                        next="aos docs check" if "error" in entry and entry["source"] != "runtime.local.jsonc"
                        else "aos seat protocol " + role))
        for message in dict.fromkeys(setup.problems):
            problems.append(dict(message=message, next="aos read 'aos:setup.md#parts-for-one-setup'"))
    unmapped = {p["target"] for p in checker.problems if p["reason"] == "unmapped_alias"}
    for item in checker.problems:
        if item["reason"] == "unknown_alias" and item["target"] in unmapped:
            continue
        if item["source"].startswith("roles."):
            import shlex

            message = "{source} {target} · {reason}".format(**item) + origin_note
            if item["reason"] == "heading_not_found":
                target = roots.aliases.get(item["target"].removeprefix("@"), item["target"])
                command = "aos read --toc " + shlex.quote(target.rpartition("#")[0])
            else:
                command = "aos read " + shlex.quote(item["target"])
        elif item["reason"] == "unmapped_alias":
            message = item["target"] + " unmapped"
            command = "aos read 'aos:setup.md#aliases-and-starters'"
        else:
            message = "{source}:{line} cites {target} · {reason}".format(**item) + origin_note
            command = "aos docs check"
        problems.append(dict(item, message=message, next=command))
    if checker.partial:
        problems.append(dict(message="Reference check partial", next="aos read --dirs"))


def diagnose():
    result = dict(python=dict(path=sys.executable, version=platform.python_version()))
    problems, suggestions = [], []

    def problem(message, next_command):
        problems.append(dict(message=message, next=next_command))

    def inspecting(name):
        result["config"] = dict(layer=name, valid=False)

    layers = {}
    inspecting("checkout")
    launcher = result["launcher"] = dict(running=VERSION or "0.10.0-dev", shim=None, pin=None)
    try:
        layout = config.git_layout(Path.cwd())
        primary = config.primary(Path.cwd(), layout=layout)
        try:
            shim = installation.shim_version(primary.parent.parent)
            if shim and pin.SERIES.fullmatch(shim):
                launcher["series"] = shim
                shim = installation.selected(shim)
            launcher["shim"] = shim
            if shim and "-fork." in shim:
                launcher["local_commits"] = installation.applied_fork(layout[0]).get("commits", "unknown")
        except (ValueError, OSError):
            problem("Invalid checkout launcher", "aos setup list")
        layers = config.read_checkout(primary, inspecting=inspecting)
        documents(layout[2], layers["project"], result, problems, layers["runtime"]["roles"], layers["sources"],
                  layers["runtime"], primary.parents[1].resolve())
        target = launcher["pin"] = layers["project"].get("aos")
        if target:
            for name in ("running", "shim"):
                if name == "running" and not VERSION:
                    continue
                value = launcher[name]
                verdict = pin.compatibility(target, value) if value else "missing"
                launcher[name + "_compatibility"] = verdict
                if verdict in ("incompatible", "missing"):
                    repair = "aos setup update" if pin.SERIES.fullmatch(target) else f"aos setup update {target}"
                    problem(f"{name} {verdict} with pin", repair)
        elif VERSION:
            problem("Missing project pin", "aos project init")
        inspecting("registration")
        result["project"] = dict(id=layers["project"]["id"])
        projects.load_settings(layers, inspecting=inspecting)
        inspecting("project adapters")
        layers = projects.Resolved(layers)
        result["config"] = dict(valid=True)
        for retry in (True, True, False):
            # Values read during a write can be wrong. Keep only those of a quiet attempt.
            # The last attempt reads beside the writers.
            found, notes = {}, []
            try:
                state(layers, found, lambda message, step: notes.append(dict(message=message, next=step)),
                      shared=not retry)
            except ConcurrentWrite:
                if retry:
                    continue
                raise
            except BaseException:
                result.update(found)
                problems.extend(notes)
                raise
            result.update(found)
            problems.extend(notes)
            break
    except ConcurrentWrite:
        problem("State changed during inspection", f"aos {DOCTOR}")
    except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError, sqlite3.Error):
        if result["config"]["valid"]:
            problem("Unreadable or incompatible state", "aos project restore --help")
        else:
            problem("Cannot load " + result["config"]["layer"], "aos config")

    from aos.integrations.t3 import advice
    from aos.integrations.t3.commands import summary

    try:
        root = config.home() / "t3"
        if result["config"]["valid"]:
            if advice.off(root, layers) and advice.timed_out(Path(layers["directory"])):
                problems.append(dict(advice.PROBLEM))
            elif item := advice.suggestion(root, layers):
                suggestions.append(dict(item))
        result["t3"], degraded = summary(root, layers)
        if degraded:
            problem("T3 transport unavailable or degraded", "aos t3 status --check")
    except ValueError:
        problem("Invalid T3 settings", "aos t3 status")
    return result | dict(problems=problems, suggestions=suggestions)


def command(words, structured):
    if words == ["--help"]:
        print(f"aos {DOCTOR} [--json] · local health checks · exit 1 for problems")
        return 0
    if words:
        raise store.Failure("USAGE", next=f"aos {DOCTOR} --help")
    result = diagnose()
    problems, suggestions = result.pop("problems"), result.pop("suggestions")
    code = int(bool(problems))
    if structured:
        print(json.dumps(dict(command=DOCTOR, code="UNHEALTHY" if code else "OK", exit=code,
                              result=result | dict(problems=problems, suggestions=suggestions), warnings=[])))
    else:
        for section, fields in result.items():
            if not isinstance(fields, dict):
                print(f"{section:9}", fields)
                continue
            values = (f"{k}={v if v is not None else '-'}" for k, v in fields.items())
            print(f"{section:9}", " ".join(values))
        for item in problems:
            print(f"! {item['message']} · next {item['next']}")
        if suggestions:
            from aos.integrations.t3.advice import line

            for item in suggestions:
                print(line(item))
    return code
