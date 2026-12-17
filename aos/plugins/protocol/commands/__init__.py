import sqlite3

import click

from aos.core.api import Refused
from aos.core.context import deliver, emit
from aos.core.local_config import primary
from aos.distribution.release import LOCK, file_at

from .. import instructions, resolve, role_name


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
            role = view.actor.role
        if seen := prior.get("version"):
            path = file_at(primary(workspace.root.parent), LOCK)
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
@click.pass_context
def protocol(ctx, role, skill_version):
    """Show supplementary instructions for ROLE after reading its SKILL.md.

    Bound calls record a matching skill version automatically. An operator
    can inspect any role without enrollment.

    \b
    Example
      aos --operator protocol pr-merger
    """
    workspace = ctx.obj
    name = role_name(role)
    preview = ctx.find_root().params["dry_run"]
    if workspace.managed and not workspace.receiver:
        result = instructions(name, resolve(workspace.root, name))
    else:
        with workspace.authority(readonly=True) as auth:
            response = auth.call("protocol.files", {"role": name})
        if response.exit_code:
            deliver(response)
        result = response.data
    version = result["version"]
    seen = skill_version.removeprefix("v") if skill_version else None
    if seen is not None and seen != version:
        result["warning"] = warning(result["role"], seen, version)
    elif seen and workspace.receiver and not preview:
        with workspace.authority() as auth:
            saved = auth.call(
                "protocol.record",
                {k: result[k] for k in ("generation", "digest", "version")},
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
