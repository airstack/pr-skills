import sqlite3

import click

from aos.core import layout
from aos.core.api import Refused
from aos.core.context import deliver, emit
from aos.core.local_config import primary
from aos.distribution.release import file_at

from .. import assigned_role, instructions, resolve, role_name


def warning(role, seen, installed):
    page = (
        "pr-coordinator/references/queue.md"
        if role == "pr-queue"
        else f"{role}/SKILL.md"
    )
    return f"Skill update required ({seen} -> {installed}). Re-read .agents/skills/{page} in the primary checkout and run its protocol command from your assigned checkout."


def warn_stale(workspace):
    """An optional reminder must never prevent recovery or change stdout."""
    try:
        with workspace.authority(readonly=True) as auth, auth.snapshot() as view:
            prior = view.get("protocol/" + view.actor.execution) or {}
            role = assigned_role(view.get("seat/" + view.actor.seat))
        if seen := prior.get("version"):
            home = primary(workspace.root.parent)
            path = file_at(home, layout.directory(home) + "/config/pr-skills.lock")
            with path.open() as stream:
                tag = next(
                    (
                        s[4:].strip().removeprefix("v")
                        for s in stream
                        if s.startswith("tag ")
                    ),
                    None,
                )
            if tag and tag != seen:
                click.echo(warning("pr-" + role, seen, tag), err=True)
    except (Refused, ValueError, OSError, sqlite3.Error, KeyError, TypeError):
        pass


@click.command()
@click.argument("role")
@click.option(
    "--skill-version", help="Version printed in the role skill. Omit to inspect only."
)
@click.option(
    "--bind-seat",
    is_flag=True,
    hidden=True,
)
@click.pass_context
def protocol(ctx, role, skill_version, bind_seat):
    """Show supplementary instructions for ROLE after reading its SKILL.md.

    Include --skill-version to resume your assigned seat or start an
    authorized T3 director or queue. A matching version is recorded.
    Use --operator to inspect without binding or recording.

    \b
    Example
      aos --operator protocol pr-merger
    """
    workspace = ctx.obj
    name = role_name(role)
    preview = ctx.find_root().params["dry_run"]
    startup = None
    if (
        bind_seat or (workspace.managed and skill_version)
    ) and not ctx.find_root().params["operator"]:
        from ..startup import start

        if not skill_version:
            raise click.UsageError(
                "Read your role skill and include its --skill-version."
            )
        instructions(name, resolve(workspace.root, name))
        workspace, startup = start(
            workspace, name, ctx.find_root().params["repo_root"], preview
        )
    elif (
        workspace.managed
        and not workspace.receiver
        and not ctx.find_root().params["operator"]
    ):
        raise click.UsageError("Use --operator to inspect a role without binding.")
    if workspace.managed and not workspace.receiver:
        result = instructions(name, resolve(workspace.root, name))
    else:
        with workspace.authority(readonly=True) as auth:
            response = auth.call("protocol.files", {"role": name})
        if response.exit_code:
            deliver(response)
        result = response.data
    if startup:
        if not preview and name in ("director", "queue"):
            from ..startup import refresh

            refresh(workspace, startup)
        result["startup"] = startup
    version = result["version"]
    seen = skill_version.removeprefix("v") if skill_version else None
    if seen is not None and seen != version:
        result["warning"] = warning(result["role"], seen, version)
    elif seen and workspace.receiver and not preview:
        with workspace.authority() as auth:
            saved = auth.call(
                "protocol.record",
                {k: result[k] for k in ("generation", "digest", "version", "role")},
            )
        if saved.exit_code:
            result["warning"] = (
                f"Version was not recorded ({saved.code}). Re-run the skill startup command after recovery."
            )
    if workspace.managed and not workspace.receiver:
        emit(result)
    else:
        deliver(response)


protocol.aos_dry_run = True
