"""One dispatch path for parsed Click callbacks, workflow children and hooks."""

import io
from contextlib import redirect_stdout
from dataclasses import replace
from time import monotonic, time_ns
from uuid import uuid4

import click
import msgspec

from aos.observe import log
from aos.observe import trace as observation

from ..api import Context, Refused
from ..identity import actor_for
from ..output import machine_output
from . import active
from .frame import Frame
from .values import freeze, plain


def response(
    code, data=None, *, status=0, execution="executed", retry=None, outcome=None
):
    return {
        "code": code,
        "data": data,
        "execution": execution,
        "ok": status == 0,
        "exit": status,
        "outcome": outcome or ("ok", "refused", "error")[min(status, 2)],
        "retry": retry or ("after-reconcile" if status == 2 else "never"),
    }


def captured(value, text, status):
    if text:
        try:
            value = msgspec.json.decode(text)
        except msgspec.DecodeError:
            value = {"output": text.rstrip()}
    if isinstance(value, dict) and "code" in value and "outcome" in value:
        return {
            **response(value["code"], status=status),
            **value,
            "exit": value.get("exit", status),
            "ok": value.get("ok", status == 0),
        }
    return response("completed" if not status else "failed", value, status=status)


class Session:
    def __init__(self, ctx, preview, trace):
        self.id = uuid4()
        self.preview = preview
        self.trace = trace or preview
        self.root = ctx.find_root()
        self.selection = ctx.meta.get("selection")
        self.actor = self.root.obj.caller
        self.fleet = None
        self.notes, self.effects, self.events = [], [], []
        self.deadline = monotonic() + 300
        self.calls = 0
        self.original = ""

    def check_budget(self):
        if monotonic() >= self.deadline:
            raise Refused("command_deadline")

    def record(self, frame, action, **details):
        if self.trace and len(self.events) < 256:
            self.events.append(
                dict(
                    route=frame.command,
                    phase=frame._phase,
                    provider=frame._provider,
                    id=str(frame.id),
                    depth=len(frame.stack) - 1,
                    action=action,
                    **details,
                )
            )

    def leaf(self, path):
        command = self.root.command
        for key in path.split("."):
            if not isinstance(command, click.Group) or key not in command.commands:
                raise Refused("unknown_child")
            command = command.commands[key]
        if isinstance(command, click.Group):
            raise Refused("invalid_child_group")
        if hasattr(command, "materialize"):
            command = command.materialize(self.preview)
        return command

    def verify(self, frame):
        workspace = frame._ctx.obj
        if not workspace.receiver:
            return
        with workspace.authority(readonly=True) as auth:
            self.fleet = auth.state.fleet
            context = Context(
                None,
                time_ns() // 1000000,
                auth.state.read,
                production=workspace.managed,
            )
            self.actor = frame.actor = actor_for(
                context, workspace.caller, getattr(frame._ctx.command, "aos_source", "")
            )
            frame.fleet = self.fleet
            op = auth.registry.operations.get(
                getattr(frame._ctx.command, "aos_source", "")
            )
            if op and self.actor.role not in op.roles:
                raise Refused("role_denied")

    def step(self, frame, phase, entry, result=None):
        command = frame._ctx.command
        component = entry or command
        write = (
            entry.write
            if entry
            else (command.aos_write or bool(frame._ctx.params.get("publish")))
        )
        supports = entry.dry_run if entry else getattr(command, "aos_dry_run", False)
        frame._phase_start(phase, entry, write)
        self.check_budget()
        if self.preview and (
            (write and not supports)
            or (phase == "after" and result["execution"] != "executed" and not supports)
        ):
            decision = "deferred" if phase == "after" else "skipped"
            self.record(frame, decision)
            return response("preview", execution=decision)
        self.record(frame, "preview" if self.preview and write else "execute")
        status = 0
        with (
            observation.span(
                "plugin." + phase if entry else "handler",
                kind="plugin" if entry else "internal",
                phase=phase,
            ),
            redirect_stdout(io.StringIO()) as output,
        ):
            value = None
            try:
                if phase == "handler":
                    value = getattr(command, "aos_handler", command.callback)(
                        **frame._ctx.params
                    )
                elif phase == "before":
                    value = component.load()(frame)
                else:
                    value = component.load()(frame, freeze(result))
            except click.exceptions.Exit as exc:
                status = exc.exit_code
            except Refused as exc:
                return response(str(exc), status=1)
            except click.ClickException as exc:
                if not entry and frame._ctx.meta.get("scoped"):
                    return response(
                        "usage_error"
                        if isinstance(exc, click.UsageError)
                        else "failed",
                        {"message": exc.format_message()},
                        status=exc.exit_code,
                    )
                if not entry and not self.selection and not self.trace:
                    raise
                return response(
                    "usage_error" if isinstance(exc, click.UsageError) else "failed",
                    status=exc.exit_code,
                    retry="safe" if isinstance(exc, click.UsageError) else "never",
                )
            except Exception:
                if not entry:
                    raise
                return response(
                    "hook_write_unknown"
                    if write and not self.preview
                    else "component_failed",
                    status=2,
                    retry="after-reconcile" if write and not self.preview else "safe",
                )
        if phase == "handler" and len(frame.stack) == 1:
            self.original = output.getvalue()
        answer = captured(value, output.getvalue(), status)
        if self.preview and write and answer["ok"]:
            answer.update(code="preview", execution="planned")
        if write and not self.preview:
            self.effects.append(
                {
                    "route": frame.command,
                    "phase": phase,
                    "provider": frame._provider,
                    "code": answer["code"],
                    "trace": answer.get("trace"),
                }
            )
        return answer

    def hook_warning(self, frame, result):
        if result.get("retry") == "after-reconcile":
            frame.note(
                f"{frame._phase} hook write outcome unknown. Inspect the destination before repeating this action."
            )
        else:
            frame.note(
                f"Optional {frame._phase} guidance unavailable ({result['code']})."
            )

    def execute(self, frame):
        self.calls += 1
        if self.calls > 64:
            raise Refused("command_count_limit")
        hooks = self.selection.hooks.get(frame.command, ()) if self.selection else ()
        entry = self.selection.commands.get(frame.command) if self.selection else None
        if hooks or entry:
            self.verify(frame)
        suppress_writes = False
        if validator := getattr(frame._ctx.command, "aos_validate", None):
            try:
                suppress_writes = validator(frame._ctx.obj, frame._ctx.params)
            except Refused as exc:
                answer = response(str(exc), status=1)
                if exc.next_command:
                    answer["next"] = {"actor": self.actor.seat, "cmd": exc.next_command}
                return answer
        token = active.set(frame)
        started = monotonic()
        try:
            for hook in hooks:
                if hook.phase != "before":
                    continue
                if suppress_writes and hook.write:
                    self.record(frame, "deferred", reason="recorded_intent")
                    continue
                result = self.step(frame, "before", hook)
                if not result["ok"]:
                    if frame._ctx.meta.get("scoped") and not entry:
                        self.hook_warning(frame, result)
                        continue
                    return result
                if result["execution"] == "skipped":
                    self.record(frame, "deferred", reason="before_hook")
                    return response("preview", execution="deferred")
            result = self.step(frame, "handler", entry)
            for hook in hooks:
                if hook.phase != "after":
                    continue
                if (suppress_writes or result.get("replayed")) and hook.write:
                    self.record(frame, "deferred", reason="replayed")
                    continue
                if (
                    result["execution"] in {"skipped", "deferred"}
                    or monotonic() >= self.deadline
                ):
                    self.record(frame, "deferred", reason="handler_or_deadline")
                    continue
                follow = self.step(frame, "after", hook, result)
                if not follow["ok"] and (
                    not hook.write or frame._ctx.meta.get("scoped")
                ):
                    self.hook_warning(frame, follow)
                    continue
                if not follow["ok"]:
                    result.setdefault("followups", []).append(follow)
                    if (
                        result["exit"] < follow["exit"]
                        or follow["retry"] == "after-reconcile"
                    ):
                        result.update(
                            ok=False,
                            exit=max(result["exit"], follow["exit"]),
                            retry=follow["retry"],
                        )
            return result
        finally:
            active.reset(token)
            self.record(frame, "finish", elapsed_us=int((monotonic() - started) * 1e6))


def dispatch(ctx):
    root = ctx.find_root()
    opts = root.params
    path = ctx.command.aos_path
    preview = opts["dry_run"] or (
        path in ("pr.landing.run", "pr.landing.merge") and not ctx.params.get("publish")
    )
    if preview and root.obj.history:
        root.obj = ctx.obj = replace(root.obj, history=False)
    if (
        not root.meta.get("scoped")
        or path.startswith("events.")
        or path == "board.preview"
    ):
        return _dispatch(ctx, root, opts, path, preview)
    mode = "relay" if path == "pr.report" else "json" if opts["json_output"] else "text"
    with observation.invocation(
        root.obj.root,
        path,
        output_mode=mode,
        create=not getattr(ctx.command, "aos_existing_store", False),
    ):
        if path.startswith(("issue.", "pr.")):
            observation.work(
                path.split(".")[0],
                ctx.params.get("number"),
                observed=not ctx.command.aos_write,
            )
        log.trace(
            "cli.input",
            route=path,
            params=ctx.params,
            number=ctx.params.get("number"),
            head=ctx.params.get("head"),
            dry_run=preview,
        )
        return _dispatch(ctx, root, opts, path, preview)


def _dispatch(ctx, root, opts, path, preview):
    session = Session(ctx, preview, opts["trace"])
    started = time_ns()
    try:
        result = session.execute(Frame(session, ctx))
    except Refused as exc:
        result = response(str(exc), status=1)
    if (
        root.meta.get("scoped")
        and path in ("report", "watch", "board.reviews", "board.landing")
        and result["ok"]
        and isinstance(result["data"], dict)
    ):
        from contextlib import suppress

        with suppress(Exception):
            from aos.observe.hints import attach

            attach(root.obj.root, result["data"])
    if root.meta.get("scoped"):
        observation.event("cli.result", code=result["code"], exit_code=result["exit"])
        log.trace(
            "cli.output",
            route=path,
            result=result,
            code=result["code"],
            exit_code=result["exit"],
        )
    marker = observation.complete(result["exit"])
    repo_command = session.selection and path in session.selection.commands
    if repo_command and ctx.obj.history and not preview:
        from ..tracing import record

        record(
            ctx.obj,
            str(session.id),
            path,
            started // 1000000,
            result["exit"],
            (time_ns() - started) // 1000,
        )
    if not opts["json_output"] and not opts["raw_json"] and not machine_output(path):
        from ..output import render

        if preview:
            click.echo(f"Dry run · {path} ({result['execution']})")
        if preview and result["execution"] in {"skipped", "deferred"}:
            click.echo("No writes performed.")
        elif (
            result["code"] in {"completed", "failed"} or path == "setup.check"
        ) and result["data"] is not None:
            if isinstance(result["data"], dict) and result["data"].keys() == {"output"}:
                click.echo(result["data"]["output"])
            else:
                click.echo(render(path, plain(result["data"])))
        else:
            click.echo(render(path, plain(result)))
        for follow in result.get("followups", []):
            click.echo("Follow-up: " + render(path, plain(follow)))
        for note in session.notes:
            click.echo(f"[{note['source']}] {note['text']}")
        for step in session.events:
            click.echo(
                f"{step['route']}  {step['phase']}  {step['action']}  {step.get('reason', '')}".rstrip(),
                err=True,
            )
        if marker and path != "pr.report":
            click.echo(f"[aos:trace:{marker}]", err=bool(result["exit"]))
    elif (
        opts["json_output"]
        or preview
        or repo_command
        or result.get("followups")
        or getattr(ctx.command, "aos_workflow", False)
    ):
        result.update(
            cli=1,
            route=path,
            invocation=str(session.id),
            guidance=session.notes,
            effects=session.effects,
        )
        if marker:
            result["trace"] = marker
        if session.trace:
            result["steps"] = session.events
        click.echo(msgspec.json.encode(plain(result)).decode())
    else:
        if session.original:
            click.echo(session.original, nl=False)
        elif result["exit"]:
            click.echo(result["code"], err=True)
            if result.get("next", {}).get("cmd"):
                click.echo(result["next"]["cmd"], err=True)
        for note in session.notes:
            click.echo(f"[{note['source']}] {note['text']}", err=True)
        for step in session.events:
            click.echo(msgspec.json.encode(step).decode(), err=True)
    if result["exit"]:
        ctx.exit(result["exit"])
