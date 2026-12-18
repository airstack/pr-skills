"""Capabilities exposed to a command or hook for the lifetime of one call."""

from pathlib import Path
from time import monotonic
from uuid import uuid4

import click

from ..api import Refused
from ..extensions.manifest import allowed_env
from .values import Fields, child_params, freeze

# Even a trusted plugin must use the typed operation for these changes.
PROTECTED = {
    "publish",
    "operator",
    "force",
    "generation",
    "seat",
    "execution",
    "actor",
    "repo",
    "target",
    "pr",
    "issue",
    "issues",
    "head",
    "base",
    "plan",
    "grant",
    "scope",
    "dry_run",
    "trace",
    "json",
    "output",
    "authority",
}


class Frame:
    def __init__(self, session, ctx, parent=None):
        self._session = session
        self._ctx = ctx
        self.id = uuid4()
        self.command = ctx.command.aos_path
        self.stack = (*parent.stack, self.command) if parent else (self.command,)
        self.original_args = self.args = Fields(ctx.params)
        self._overlay = dict(parent.env) if parent else {}
        self.env = Fields(self._overlay)
        self._provider = getattr(ctx.command, "aos_provider", "bundled")
        self._phase = "handler"
        self._writes = True
        self._entry = None
        self._data = {}
        self.actor = session.actor
        self.fleet = session.fleet
        self.trace = session.id

    @property
    def dry_run(self):
        return self._session.preview

    def explicit(self, name):
        return (
            self._ctx.get_parameter_source(name)
            == click.core.ParameterSource.COMMANDLINE
        )

    def _edit(self, key, value):
        cmd = self._ctx.command
        if key in PROTECTED or key not in getattr(cmd, "aos_editable", ()):
            raise Refused("protected_option")
        field = next((p for p in cmd.params if p.name == key), None)
        if (
            not isinstance(field, click.Option)
            or field.type_cast_value(self._ctx, value) != value
        ):
            raise Refused("invalid_option_edit")
        self._ctx.params[key] = value
        self._session.record(self, "edited", field=key)

    def _set_env(self, key, value):
        if (
            key not in self._entry.env
            or not allowed_env(key)
            or not isinstance(value, str)
            or "\x00" in value
            or len(value) > 4096
        ):
            raise Refused("protected_environment")
        self._overlay[key] = value
        self._session.record(self, "environment_edit")

    def _phase_start(self, phase, entry, write):
        self._phase, self._entry, self._writes = phase, entry, write
        self._provider = (
            entry.provider
            if entry
            else getattr(self._ctx.command, "aos_provider", "bundled")
        )
        self.args = Fields(self._ctx.params, self._edit if phase == "before" else None)
        self.env = Fields(self._overlay, self._set_env if phase == "before" else None)

    def _guide(self, kind, text):
        if not isinstance(text, str) or len(text) > 2048:
            raise Refused("invalid_guidance")
        record = {"source": self._provider, "kind": kind, "text": text}
        notes = self._session.notes
        if record not in notes and len(notes) < 32:
            notes.append(record)

    def note(self, text):
        self._guide("note", text)

    def suggest(self, text):
        self._guide("suggest", text)

    def instruct(self, text):
        self._guide("instruct", text)

    def reference(self, text):
        self._guide("reference", text)

    def refuse(self, code):
        raise Refused(code)

    def plan(self, **fields):
        if not self.dry_run:
            raise Refused("preview_only")
        self._data.update(fields)
        return self._data

    @property
    def planned(self):
        return freeze(self._data)

    def run(self, path, **fields):
        if path in self.stack or len(self.stack) >= 8:
            raise Refused("command_cycle_or_depth")
        cmd = self._session.leaf(path)
        if (
            self._ctx.meta.get("standalone")
            and path not in self._session.selection.commands
        ):
            raise Refused("fleet.unenrolled")
        if cmd.aos_path != path or "force" in fields:
            raise Refused("invalid_child_route")
        if fields.get("publish") and not self.original_args.get("publish"):
            raise Refused("publication_consent_required")
        if (
            not self._writes
            and (cmd.aos_write or fields.get("publish"))
            and not self.dry_run
        ):
            raise Refused("read_only_step")
        with click.Context(cmd, parent=self._ctx, info_name=path) as ctx:
            if self.dry_run and hasattr(cmd, "entry"):
                if set(fields) - set(cmd.entry.fields):
                    raise Refused("unknown_child_argument")
                ctx.params.update(fields)
            else:
                child_params(ctx, fields)
            was_preview = self._session.preview
            try:
                if path in {
                    "pr.landing.run",
                    "pr.landing.merge",
                } and not ctx.params.get("publish"):
                    self._session.preview = True
                    from dataclasses import replace

                    ctx.obj = replace(ctx.obj, history=False)
                from aos.observe import trace

                with trace.span(path) as step:
                    result = self._session.execute(Frame(self._session, ctx, self))
                    step.set(
                        exit_code=result["exit"],
                        outcome="success" if result["ok"] else "failed",
                    )
                    return freeze(result)
            finally:
                self._session.preview = was_preview

    def api(self, operation, **fields):
        if self._ctx.meta.get("standalone"):
            raise Refused("fleet.unenrolled")
        self._session.check_budget()
        with self._ctx.obj.authority(readonly=True) as authority:
            op = authority.registry.operations.get(operation)
            if not op or op.internal:
                raise Refused("unknown_operation")
            if op.kind == "read":
                return authority.call(operation, fields)
        if self.dry_run:
            self._session.record(self, "skipped", operation=operation)
            return None
        if not self._writes:
            raise Refused("read_only_step")
        with self._ctx.obj.authority() as authority:
            result = authority.call(operation, fields)
            self._session.effects.append(
                {
                    "operation": operation,
                    "code": result.code,
                    "trace": str(result.trace),
                }
            )
            return result

    def script(self, relative, *args, write=True, timeout=30):
        """Run a reviewed package executable with a minimal environment and bounded output."""
        import os
        import subprocess
        import tempfile

        if (
            not self._entry
            or not isinstance(relative, str)
            or Path(relative).is_absolute()
        ):
            raise Refused("unapproved_script")
        path = self._entry.script(relative)
        if write and self.dry_run:
            self._session.record(self, "skipped", operation="script")
            return None
        if write and not self._writes:
            raise Refused("read_only_step")
        self._session.check_budget()
        with tempfile.TemporaryFile() as buf:
            completed = subprocess.run(
                [str(path), *args],
                cwd=self._entry.root,
                env={
                    "PATH": os.defpath,
                    **{k: v for k, v in self.env.items() if k in self._entry.env},
                },
                stdin=subprocess.DEVNULL,
                stdout=buf,
                stderr=subprocess.STDOUT,
                timeout=min(timeout, self._session.deadline - monotonic()),
                check=False,
            )
            buf.seek(0)
            data = buf.read(65537)
            if len(data) > 65536:
                raise Refused("script_output_limit")
            if write:
                self._session.effects.append(
                    {"operation": "script", "exit": completed.returncode}
                )
            return completed.returncode, data
