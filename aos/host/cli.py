import aos
lazy import argparse
lazy from importlib import import_module
from .catalog import DOCTOR, DOCUMENT_READ, DOCUMENTS, EARLY_COMMANDS, UNLOGGED
from contextlib import redirect_stdout
from io import StringIO
from itertools import islice
lazy import json
lazy import multiprocessing
import os
lazy import sqlite3
import sys
import time
from dataclasses import replace
from pathlib import Path

lazy from aos.arguments import argument_parser
lazy from aos.core import plans, reports, router, seats, waits, claims
lazy from aos.core.snapshot import Snapshot
lazy from .services import Services
from aos.core import Failure, uid
lazy from aos.core.store import Store
from aos.core.sync import Policy
lazy from aos.observe import settings
lazy from aos.observe.store import Writer
lazy from aos.sdk import Call, Request
lazy from .duties import Duties
lazy from .wait import listen
lazy from . import config, projects, registry, sync, actions, reach, many


def installed_commands():
    from aos.plugins import installed

    commands = registry.Registry()
    for plugin in installed():
        commands.add(plugin)
    return commands


def parse(commands, words):
    words = list(words)
    path = commands.command_path(words)
    if path and "--help" in words:
        with redirect_stdout(StringIO()) as help_text:
            try:
                commands.parsers[path](["--help"])
            except SystemExit as exc:
                if exc.code:
                    raise
                text = help_text.getvalue().strip()
                children = sorted(p for p in commands.parsers if p.startswith(path + " "))
                if children:
                    text += "\n\nSubcommands:"
                    for child in children:
                        text += "\n  " + child
                        if description := commands.descriptions.get(child):
                            text += "  " + description
                return None, text
            except Failure:
                pass
    if words and "--help" in words and words[0] in commands.hints:
        paths = sorted(
            p for p in commands.commands if p.split()[0] == words[0]
        )
        return None, "\n".join(
            [p + ("  " + desc if (desc := commands.descriptions.get(p)) else "") for p in paths]
            + ["Report: aos report " + commands.hints[words[0]]]
        )
    if not path:
        paths = sorted(
            p for p in commands.parsers if words and p.split()[0] == words[0]
        )
        usage = "\n".join(paths) or "Commands: " + ", ".join(
            sorted({p.split()[0] for p in commands.parsers} | {"git", "gh"})
        )
        raise Failure(
            "USAGE", message="Unknown command\n" + usage, next="aos --help"
        )
    try:
        args = commands.parsers[path](words[len(path.split()) :])
    except argparse.ArgumentError as exc:
        raise Failure("USAGE", message=str(exc), next=f"aos {path} --help") from exc
    return path, args


class Host:
    def __init__(self, layers, timing=None):
        self.layers = layers
        self.duties = None
        self.helper = None
        self.status_token = self.wait_status = None
        root = Path(layers["directory"])
        self.registry = registry.build(layers, root)
        self.providers = layers.providers
        machine = layers["machine"]
        self.policy = Policy(**{key: machine[key] for key in vars(Policy())})
        self.writer = Writer(root, machine["history_bytes"])
        self.store = Store(root, layers["project"]["id"], self.writer, timing)
        if aos.trace:
            self.store.invocation = aos.trace.call
            self.writer.observe = aos.trace.committed
        self.store.routing = self.registry.routing
        self.store.machine_id = layers["machine_id"]
        if self.store.identity[1] != layers["database_uuid"]:
            raise Failure("FENCED")

    def close(self):
        self.store.close()
        self.writer.close()

    def dispatch(self, words, *, instance=None, **flags):
        self.status_token = self.wait_status = None
        path, args = parse(self.registry, words)
        if not path:
            return args, []
        if aos.remote:
            aos.remote.validate(self.registry, path, args)
        req = args if isinstance(args, Request) else Request()
        warnings = []
        if path == "seat start":
            from aos import VERSION
            from .skills import note

            if VERSION and (warning := note(self.registry.checkout, VERSION)):
                warnings.append(warning)
        if path in ("config", "events export", "inbox attachment"):
            instance = None
        elif not instance:
            instance = self.providers[self.registry.providers["harness"]].identify(
                self.layers["machine_id"], child=req.child
            )
        if instance:
            self.store.machine_id.caller = instance.machine
        if path in self.registry.local:
            if registry.in_hook and self.registry.commands[path][1] != "read":
                raise Failure("USAGE", message="Hooks are read-only")
            return self.registry.local[path](self, path, args, instance, flags)

        def context(text):
            if flags.get("dry_run"):
                return text
            states = {}
            for key, contribute in self.registry.contexts.items():
                states[key] = "disabled"
                if self.layers["runtime"].get(key, {}).get("enabled"):
                    try:
                        text += "\n" + contribute(self, instance)
                        states[key] = "delivered"
                    except (Failure, OSError, ValueError, KeyError, TypeError, sqlite3.Error):
                        states[key] = "failed"
                        warnings.append(f"{key} context unavailable. Run aos doctor.")
            if aos.trace:
                aos.trace.context_states = states
            return text

        def configured(fact):
            if fact and not flags.get("dry_run"):
                settings.remember(self.layers)
                if aos.trace:
                    aos.trace.config = fact

        if req.protocol:
            parent = seats.shared_parent(self.store.db, instance)
            if parent and aos.trace:
                aos.trace.seat = seats.lookup(self.store.db, parent)["id"]
            if aos.trace:
                aos.trace.select(req.params[0])
                aos.trace.dispatch = seats.snapshot(self.layers, req.params[0], parent, delegated=True)
            configured(settings.describe(self.layers, req.params[0], args.steering))
            hint = (
                f"Inspect your parent's inbox with `aos inbox --seat {parent}`."
                if parent else "Parent seat unknown. Ask your parent for its alias."
            )
            result = context(f"{hint}\n{req.protocol}")
            if flags.get("structured") and args.steering:
                result = dict(text=result, steering=args.steering)
            return result, warnings
        result, advice = self.invoke(path, args, instance=instance, **flags)
        if path in ("seat start", "seat takeover"):
            configured(self.config_fact)
            if isinstance(result, str):
                result = context(result)
        if path == "seat start" and flags.get("dry_run") and args.reading:
            if flags.get("structured"):
                result["protocol"] = args.reading
            else:
                result = json.dumps(result, sort_keys=True) + "\n" + args.reading
        if path == "seat start" and flags.get("structured") and args.steering and flags.get("dry_run"):
            result["steering_preview"] = args.steering
        if path == "seat start" and flags.get("structured") and args.steering and not flags.get("dry_run"):
            result = dict(text=result, steering=args.steering)
        return result, warnings + advice

    def health(self):
        lines = []
        for adapter in self.providers.constructed():
            if health := getattr(adapter, "health", None):
                lines.extend(islice(health(), 2))
        return lines

    def rearm(self, topic):
        """A report on a finished topic asks for one read at the next poll turn."""
        finished = """SELECT f.id FROM feeds f JOIN topics t ON t.id=f.topic
            JOIN sources s ON s.id=f.id WHERE f.topic=? AND t.ended_at IS NOT NULL
            AND f.coverage='complete' AND s.due>0"""
        if not self.store.db.execute(finished, (topic,)).fetchone():
            return
        try:
            self.store.write(lambda tx: tx.db.execute(
                f"UPDATE sources SET due=0 WHERE id IN ({finished})", (topic,)))
        except Failure:
            # The report already stands. A later one can ask again.
            pass

    def wake_many(self, batch, out, instance, structured):
        """Wake as many seats as the time allows. A job of its own takes the others."""
        sender = instance.thread_route if instance else None
        extra = many.wakes(out, *reach.deliver(self.store, self.layers, sender, raw=True))
        if waiting := many.later(out):
            ids = [seat for seat, alias, _ in batch.posts if alias in waiting]
            many.continued(out, waiting, (self.duties or Duties(self)).wake(ids))
        return many.result(batch, out, extra, structured)

    def invoke(
        self,
        path,
        args=(),
        *,
        instance=None,
        bound=None,
        seat="system",
        generation=1,
        operator=False,
        override=False,
        dry_run=False,
        structured=False,
        **prepared,
    ):
        if path not in self.registry.commands:
            raise Failure("USAGE")
        started = time.monotonic()
        # A failed invocation must never leave a wake for the next command.
        self.store.wake_targets.clear()
        self.store.told.clear()
        self.store.wake_deadline = None
        _, mode, handler, _ = self.registry.commands[path]
        if registry.in_hook and mode != "read":
            raise Failure("USAGE", message="Hooks are read-only")
        request = args if isinstance(args, Request) else None
        options = args if isinstance(args, Request) else Request()
        inspect = options.inspection

        def remember_status_seat(token, row):
            role = row["role"]
            if not role and path == "seat start":
                role = options.event[1]
            if aos.trace:
                aos.trace.seat = token.seat
                aos.trace.token = token
                aos.trace.select(role)
            runtime = self.layers["runtime"]
            settings = runtime["roles"].get(role, {})
            routing = self.layers["project"]["routing"]
            if (role in (routing["board"], routing["lane"]) and not operator and not registry.in_hook
                    and path != "seat start" and mode != "wait"
                    and settings.get("no_wait_status", runtime["no_wait_status"])):
                self.wait_status = token, role, routing
            if path.split()[0] != "inbox" and settings.get("urgent_status", runtime["urgent_status"]):
                self.status_token = token

        fresh = None
        expected = None
        stale = False
        target = options.takeover
        restart = path == "seat start" and not dry_run
        if instance:
            expected = bound or seats.previous(self.store.db, instance, restart=restart)
            if not expected and not target:
                # Prepare with the seat's role account even on the first
                # command from a resumed harness. Bind again under the lock.
                match = seats.routed(self.store.db, instance, self.store.machine_id, restart=restart)
                if match:
                    seat = match["id"]
                elif instance.child and not inspect and path in ("inbox", "inbox list"):
                    inspect = seats.shared_parent(self.store.db, instance)
                    if inspect:
                        request = replace(request, inspection=inspect)
        if inspect:
            mode = "read"
            seat = seats.lookup(self.store.db, inspect)["id"]
        elif instance:
            # Presenting mail is a write, but only for an existing inbox.
            if path in ("inbox", "inbox list") and not expected and seat == "system":
                return "No seat bound. Run aos seat start <role> to receive mail.", []
            if expected and not target:
                try:
                    remember_status_seat(expected, expected.check(self.store.db))
                except Failure:
                    if mode != "read" and not dry_run:
                        raise
                    stale = True
                seat, generation = expected.seat, expected.generation
        if aos.trace:
            aos.trace.seat = seat
            if inspect and not dry_run:
                aos.trace.mode = "read"
            if path == "seat start":
                aos.trace.select(options.event[1])
            elif seat != "system" and (mode == "wait" or inspect or not expected):
                aos.trace.inspect(self)
            if mode == "wait":
                aos.trace.start_wait(self.writer)
        if request and request.prepare:
            request = request.prepare(
                replace(request, prepare=None),
                Snapshot(self.store.db, dry_run, override),
                self.layers,
                seat,
            )
        self.config_fact = getattr(request, "config", None)
        call = Call(
            path,
            self.store.project,
            self.store.invocation or uid(),
            seat,
            generation,
            (request,) if request else tuple(args),
            operator,
            override,
            dry_run,
        )
        warnings = (
            [f"Read-only view for {inspect}"] if inspect else self.registry.advice(call)
        )
        if stale:
            warnings.append(seats.fenced(self.store.db, seat))
        blockers = []
        if request and request.plan and request.plan.scope:
            blockers, advice = plans.preview(self.store.db, call, request.plan)
            warnings.extend(advice)
            if dry_run and request.plan.foreground:
                warnings.extend(actions.preview(self, request.plan.foreground))
            if request.plan.scope.review:
                reports.requests_first(warnings)
            if blockers:
                warnings.append(
                    (
                        ("Would override " if override else "Blocked by ")
                        if dry_run
                        else "Override requested for "
                    )
                    + ", ".join(b["scope"] for b in blockers)
                )
        if mode == "read" or dry_run:
            with self.store.read() as db:
                plan = handler(call, Snapshot(
                    db, machine=self.store.machine_id, structured=structured,
                    grace=self.layers["machine"]["listener_grace"],
                    accountable=self.store.routing.assignment_role, park_owner=self.store.routing.park_owner,
                ))
                if mode == "read" and (plan.events or plan.messages):
                    raise Failure("USAGE")
            result = (
                plan.result
                if mode == "read"
                else {
                    "preview": True,
                    "blockers": blockers,
                    "overrides": blockers if override else [],
                }
            )
        else:
            # Resolve plan handlers before entering the bounded write transaction.
            apply_plan = plans.apply
            snapshot_type = Snapshot
            publication = request.plan.publication if request and request.plan else None
            prepare = self.registry.destinations.get(path)
            dest = (
                publication.destination
                if publication
                else prepare(call)
                if prepare
                else None
            )

            def apply(tx, staged=None, foreground=None, group=None):
                current = call
                if aos.remote and aos.remote.context:
                    aos.remote.guard(tx.db, path, request)
                if instance:
                    token = (
                        expected
                        if expected and not target
                        else seats.bind(tx, instance, target, restart=restart, started=started,
                                        dispatch=getattr(request, "dispatch", None))
                    )
                    bound = token.check(tx.db)
                    if path == "seat start" and not bound["role"] and expected and request.dispatch:
                        # A prior unroled command can already own this execution.
                        tx.dispatch = request.dispatch
                        tx.db.execute("UPDATE executions SET dispatch=? WHERE id=? AND dispatch IS NULL",
                                      (json.dumps(tx.dispatch), token.execution))
                    remember_status_seat(token, bound)
                    if not target and seat != "system" and token.seat != seat:
                        raise Failure("FENCED", message="Seat changed during preparation")
                    tx.token = token
                    tx.wake_hint = instance.wake_hint
                    tx.actor = token.seat
                    current = replace(
                        call, seat=token.seat, generation=token.generation
                    )
                    now = time.time()
                    if instance.thread:
                        tx.db.execute(
                            """UPDATE threads SET wake_error=CASE WHEN wake_error IN ('pending','uncertain')
                               AND wake_boot=? AND wake_until>=? THEN wake_error END,active_run=NULL,settled=NULL,
                               status='unknown',availability=NULL,refreshed_at=NULL,restriction=NULL,settled_at=NULL,archived=NULL
                               WHERE seat=? AND (availability IS NOT NULL OR wake_error IS NOT NULL)""",
                            (claims.BOOT, started, tx.actor),
                        )
                    seats.clear_alerts(tx, tx.actor, end_unknown=True)
                    tx.db.execute(
                        "UPDATE seats SET last_seen=? WHERE id=?",
                        (now, tx.actor),
                    )
                snapshot = snapshot_type(tx.db)
                snapshot.expect(current.seat, current.generation)
                if group:
                    return group(tx, current)
                plan = handler(current, snapshot)
                if foreground:
                    action, deadline = foreground
                    plan = replace(
                        plan,
                        events=plan.events
                        + (("action.reserved", action, current, deadline),),
                    )
                if staged:
                    plan = replace(plan, publication=staged)
                outcome = apply_plan(tx, plan, dest, current)
                if self.config_fact and not isinstance(outcome, Failure):
                    tx.event("seat.configured", tx.actor, **self.config_fact)
                return outcome

            def write_group(group):
                nonlocal expected

                def handle(tx):
                    apply(tx, group=group)
                    return getattr(tx, "token", None)
                # The first write of an unbound agent binds its seat for the next ones.
                expected = self.store.write(handle, call=call.correlation, actor=seat, operator=operator) or expected

            if batch := getattr(request, "many", None):
                result = many.send(self.store, batch, write_group)
            elif request and request.plan and request.plan.foreground:
                result, fresh = actions.run(
                    self, call, request.plan.foreground, apply, warnings
                )
            elif dest is None and not publication:
                result = self.store.write(
                    apply, call=call.correlation, actor=seat, operator=operator
                )
            else:
                if publication:
                    prepared.update(
                        publication_plan=publication,
                        body=publication.body,
                        expires=publication.expires,
                    )
                result = sync.send(
                    self.store,
                    self.providers,
                    dest,
                    actor=seat,
                    operator=operator,
                    call=call.correlation,
                    policy=self.policy,
                    handler=apply,
                    launch=False,
                    **prepared,
                )
            if isinstance(result, Failure):
                raise result
            if isinstance(result, dict) and result.pop("broadcast", False):
                router.deliver_directives(self.store, pages=16)
            if isinstance(result, waits.Wait):
                if result.warning:
                    warnings.append(result.warning)
                for line in self.health():
                    print(line, file=sys.stderr, flush=True)
                if aos.remote:
                    aos.remote.watch(self.duties, result)
                result = listen(
                    self.store,
                    result,
                    self.duties or Duties(self),
                    self.layers["machine"]["counter_ms"] / 1000,
                    instance,
                )
        if path == "report" and not (dry_run or inspect or registry.in_hook):
            self.rearm(request.address)
        outcomes = []
        if not dry_run and (batch := getattr(request, "many", None)):
            result = self.wake_many(batch, result, instance, structured)
        elif (self.store.wake_targets or self.store.told) and not dry_run:
            outcomes = reach.deliver(self.store, self.layers, instance.thread_route if instance else None)
            if isinstance(result, dict) and "label" in result:
                result["wakes"] = outcomes
            else:
                warnings.extend(outcomes)
        if (mode == "read" or not dry_run) and path in self.registry.renderers:
            result = self.registry.renderers[path](
                Services(self.layers, self.store, structured=structured), result
            )
        if fresh and (fn := self.registry.followers.get(path)):
            from . import follow

            if note := follow.run(self, fn, call, result, fresh, instance):
                warnings.append(note)
        if not bound and path not in ("events export", "seat trace") and not dry_run and not inspect and not stale and mode != "wait":
            if (self.duties and path in ("seat start", "seat takeover") and instance.thread
                    and claims.t3(instance.thread_provider) and not instance.agent):
                try:
                    self.duties.launch("threads", force=True)
                except Exception:
                    pass
            if options.refresh_threads:
                (self.duties or Duties(self)).launch("threads", force=True)
            if mode == "write" and self.duties:
                self.duties.turn(foreground=True)
            else:
                self.helper = sync.ensure(self.store, self.providers, self.policy)
        if path == "seat list" or (path in ("inbox send", "inbox ask", "inbox reply")
                                   and self.store.wake_deadline is not None and outcomes):
            lines = self.health()
            if lines and isinstance(result, str):
                result = "\n".join((result, *lines))
            else:
                warnings.extend(lines)
        if not inspect:
            warnings.extend(self.registry.advice(call, (str(result)[:512],)))
        return result, warnings


def main(argv, *, started=None):
    return execute(argv, started=started)


def execute(argv, *, started=None, worker=None):
    started = started or time.monotonic()
    host = None
    managed = False
    status, code = 1, "INTERNAL"

    def correlation(exit_code):
        try:
            if aos.trace and aos.trace.shows(exit_code):
                return {"call": aos.trace.call}
        except Exception:
            pass
        return {}

    def begin(layers, command, mode):
        if not layers or os.environ.get("_AOS_FORK_CHECK") == "1":
            return
        runtime = layers["runtime"]
        if runtime["log"]["level"] != "off" or any("log" in r for r in runtime["roles"].values()):
            try:
                from aos.observe.log import Invocation
                aos.trace = Invocation(layers, started, command, "dry-run" if flags.dry_run else mode)
                aos.trace.parsers.append(parser)
            except Exception:
                aos.trace = None

    parser = argument_parser(
        prog="aos", exit_on_error=False, allow_abbrev=False, add_help=False
    )
    for flag in ("operator", "override", "dry-run", "json"):
        parser.add_argument("--" + flag, action="store_true")
    path = ""
    status_fields = {}
    pin_warnings = []

    def warn(message):
        if "--json" in argv:
            pin_warnings.append(message)
        else:
            print(message, file=sys.stderr)

    try:
        spoke = None
        if not worker and projects.has_link():
            from aos.net.spoke import resolve

            spoke = resolve()
        if spoke and argv[:1] == ["project"]:
            raise Failure("USAGE", message="Project administration requires the hub")
        if not worker and argv[:2] == ["project", "restore"]:
            from .setup import restore

            return restore(argv[2:], warn)
        if not worker and argv[:2] == ["project", "init"]:
            from .setup import initialize

            return initialize(argv[2:])
        doctor = DOCTOR.split()
        if "-h" in argv:
            end = argv.index("--") if "--" in argv else len(argv)
            argv = ["--help" if x == "-h" else x for x in argv[:end]] + argv[end:]
        if worker:
            flags, words = argparse.Namespace(**worker.call["flags"]), worker.call["words"]
            worker.check(installed_commands())
        else:
            flags, words = parser.parse_known_args(argv)
        if words == ["--help"]:
            try:
                layers = spoke or projects.resolve(settings_only=True)
            except Exception:
                layers = None
            begin(layers, "--help", "read")
            parser.print_help()
            commands = installed_commands()
            paths = set(commands.parsers) | set(EARLY_COMMANDS) | set(UNLOGGED) | {DOCUMENT_READ, *DOCUMENTS}
            projects_help = sorted(p for p in UNLOGGED if p.startswith("project "))
            nouns = sorted({p.split()[0] for p in paths if not p.startswith(("-", "project "))})
            print("Commands: " + ", ".join(projects_help + nouns) + ". Use aos <noun> --help.")
            print("Find guides: aos read --dirs · aos read --aliases · aos read --references")
            print("Repo documents that agents need: aos docs list")
            status, code = 0, "OK"
            return status
        path = " ".join(words[:2])
        managed = words[:1] != ["setup"]
        structured = vars(flags).pop("json")
        try:
            if spoke and words[:1] in (["serve"], ["project"]):
                raise Failure("USAGE", message=f"Run aos {words[0]} on the hub")
            if words[:len(doctor)] == doctor:
                from .doctor import command

                if spoke and words == doctor:
                    from aos.net.spoke import health
                    return health(spoke, structured)
                return command(words[len(doctor):], structured)
            outcome = (0, "OK")
            if words[:1] in (["serve"], ["link"]):
                from aos.net.manage import command
                result, warnings = command(words, flags.dry_run)
            elif words[:1] in ([DOCUMENT_READ], ["docs"]):
                if words[0] == "docs":
                    from aos.docs.inventory import command

                    path = path if path in DOCUMENTS else "docs"
                else:
                    from functools import partial

                    from aos.docs.command import command

                    path, command = DOCUMENT_READ, partial(command, linked=bool(spoke))
                try:
                    layers = spoke or projects.resolve(settings_only=True, warn=warn)
                except Exception:
                    layers = None
                begin(layers, path, "read")
                result, read_status, read_code = command(words[1:], structured)
                outcome = read_status, read_code
                warnings = []
            elif words[:1] == ["setup"]:
                from .setup import manage

                if words[1:2] == ["skills"]:
                    path = " ".join(words[:3])
                result, lines, warnings = manage(words[1:], flags.dry_run)
                if not structured:
                    result = "\n".join(lines)
            elif words and (entry := EARLY_COMMANDS.get(words[0])):
                module, function = entry.split(":")
                try:
                    layers = spoke or projects.resolve(settings_only=True, warn=warn)
                except config.PinError:
                    raise
                except (Failure, OSError, ValueError, sqlite3.Error):
                    layers = None
                path = words[0]
                begin(layers, path, "read")
                result, warnings = getattr(import_module(module), function)(
                    words[1:], config.home(), layers, dry_run=flags.dry_run)
            else:
                if spoke:
                    from aos.net.spoke import forward
                    commands = registry.build(spoke, Path(spoke["directory"]))
                    path = commands.command_path(words) or path
                    return forward(spoke, commands, words, dict(json=structured, **vars(flags)))
                layers = projects.resolve(warn=warn)
                if worker:
                    worker.verify(layers)
                if path not in UNLOGGED:
                    begin(layers, "unknown", "unknown")
                host = Host(layers, aos.trace.timing if aos.trace else None)
                command = host.registry.command_path(words)
                path = command or path
                if aos.trace:
                    # Internal fixture commands have no CLI parser. Keep their registered name on refusal.
                    aos.trace.command = command or (path if path in host.registry.commands else "unknown")
                if "--help" in words:
                    if aos.trace:
                        aos.trace.mode, aos.trace.help = "read", True
                        if not command and words[0] in host.registry.hints:
                            aos.trace.command = words[0]
                elif path in host.registry.commands:
                    mode = host.registry.commands[path][1]
                    if aos.trace and not flags.dry_run:
                        aos.trace.mode = mode
                    if mode != "wait" and any(
                        host.registry.hooks.get((path, phase)) for phase in ("before", "after")
                    ):
                        host.registry.hook_context = multiprocessing.get_context("fork")
                    if mode != "read" and not flags.dry_run:
                        host.duties = Duties(host)
                try:
                    result, warnings = host.dispatch(words, instance=worker.instance if worker else None,
                                                     structured=structured, **vars(flags))
                finally:
                    if host.status_token:
                        try:
                            if line := seats.urgent_status(host.store.db, host.status_token):
                                status_fields["inbox_urgent"] = line
                        except sqlite3.Error:
                            pass
                    if host.wait_status:
                        try:
                            if line := waits.no_wait_status(host.store.db, *host.wait_status):
                                status_fields["no_wait"] = line
                        except sqlite3.Error:
                            pass
            if aos.trace:
                aos.trace.output = time.monotonic()
            warnings = pin_warnings + warnings
            if path == "config" and isinstance(result, dict) and not structured:
                result = config.text(result, compact=words == ["config"])
            if structured:
                print(
                    json.dumps(
                        dict(
                            code=outcome[1],
                            exit=outcome[0],
                            command=path,
                            **correlation(outcome[0]),
                            result=result,
                            warnings=warnings,
                            **status_fields,
                        ),
                        default=lambda v: (
                            v.decode(errors="replace")
                            if isinstance(v, bytes)
                            else str(v)
                        ),
                    )
                )
                status, code = outcome
                return status
            for warning in warnings:
                print(warning, file=sys.stderr)
            if isinstance(result, bytes):
                sys.stdout.buffer.write(result)
            elif isinstance(result, str):
                print(result)
            else:
                print(json.dumps(result, sort_keys=True))
            for name, line in status_fields.items():
                print(f"{name}: {line}", file=sys.stderr)
        finally:
            if host:
                if worker:
                    worker.snapshot(host.store)
                    if worker.context and worker.call.get("ended") and sys.exception():
                        worker.refused(host.store)
                if aos.trace:
                    aos.trace.inspect(host)
                else:
                    host.close()
        status, code = outcome
        return status
    except (
        Failure,
        ValueError,
        EOFError,
        OSError,
        sqlite3.Error,
        argparse.ArgumentError,
    ) as error:
        # Lazy imports run inside dispatch. Preserve import failures and their traceback.
        frame = error.__traceback__
        while frame:
            if frame.tb_frame.f_globals.get("__name__") in (
                "importlib._bootstrap",
                "importlib._bootstrap_external",
            ):
                raise
            frame = frame.tb_next
        if managed and isinstance(error, config.PinError) and error.logging and not aos.trace:
            begin(error.logging, "unknown", "unknown")
            if aos.trace:
                try:
                    if words and words[0] in EARLY_COMMANDS:
                        aos.trace.command = words[0]
                    else:
                        commands = installed_commands()
                        if command := commands.command_path(words):
                            aos.trace.command = command
                            if not flags.dry_run:
                                aos.trace.help = "--help" in words
                                aos.trace.mode = "read" if aos.trace.help else commands.commands[command][1]
                except Exception:
                    pass
        code = error.code if isinstance(error, Failure) else "CONFIG"
        status = error.exit_code if isinstance(error, Failure) else 2
        if aos.trace:
            aos.trace.output = time.monotonic()
        details = error.details if isinstance(error, Failure) else {}
        fields = (
            dict(
                code=code,
                exit=status,
                command=path,
                **correlation(status),
                message=str(error),
                next=getattr(error, "next", None)
                or (
                    "aos setup --help"
                    if path.partition(" ")[0] == "setup"
                    else "aos config" if code == "CONFIG" else "aos --help"
                ),
            )
            | details
            | (status_fields if "--json" in argv else {})
        )
        if pin_warnings:
            fields["warnings"] = pin_warnings
        if "--json" not in argv:
            print(
                f"error: {fields['message']} [{code}]\n{fields['next']}",
                file=sys.stderr,
            )
        print(
            json.dumps(
                fields,
                default=lambda v: (
                    v.decode(errors="replace") if isinstance(v, bytes) else str(v)
                ),
            ),
            file=sys.stderr,
        )
        if "--json" not in argv:
            for name, line in status_fields.items():
                print(f"{name}: {line}", file=sys.stderr)
        return status
    except KeyboardInterrupt:
        status, code = 130, "INTERRUPTED"
        raise
    except SystemExit as error:
        status = error.code if type(error.code) is int else 1
        code = "TERMINATED" if status == 143 else "USAGE" if status else "OK"
        raise
    finally:
        if aos.trace:
            if "--json" not in argv and (fields := correlation(status)):
                try:
                    sys.stdout.flush()
                except Exception:
                    pass
                try:
                    print(f"[aos:call:{fields['call']}]", file=sys.stderr, flush=True)
                except Exception:
                    pass
            trace, aos.trace = aos.trace, None
            try:
                trace.finish(argv, status, code, host.writer if host else None)
            except Exception:
                # Diagnostics must never replace the command outcome.
                pass
            finally:
                if host:
                    host.close()
