"""Validate the required pages against the authenticated execution."""

from typing import get_args

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.types import Head, Number

from ..seats import Role
from .pages import Page, fingerprint, load

roles = get_args(Role)


class Files(Wire):
    role: Name


class Instructions(Wire):
    role: Name
    digest: Head
    generation: Number
    pages: tuple[Page, ...]
    command: str | None


class Completion(Wire):
    generation: Number
    digest: Head


class Confirm(Completion):
    pages: tuple[Head, ...] = ()


class Current(Wire):
    pass


class MissingReads(Refused):
    next_command = "aos protocol files pr-merger"


def role_name(value):
    role = value.removeprefix("pr-")
    if role not in roles:
        raise Refused("protocol.unknown_role")
    return role


def prepare(root, actor, params):
    role = role_name(params.role) if isinstance(params, Files) else actor.role
    if actor.role not in ("operator", role):
        raise Refused("protocol.role_mismatch")
    return load(root, role)


def show(ctx, p):
    prior = ctx.get("protocol/" + ctx.actor.execution)
    return {k: prior[k] for k in ("generation", "digest")} if prior else {}


def instructions(role, pages, actor=None, prior=None):
    if not pages:
        raise Refused("protocol.not_installed")
    coverage = [page.digest for page in pages]
    digest = fingerprint([role, actor, coverage])
    generation = prior["generation"] + (prior["digest"] != digest) if prior else 1
    command = None
    if actor:
        command = f"aos protocol complete --generation {generation} --digest {digest}"
        command += "".join(f" --page {token}" for token in coverage)
    return {
        "role": "pr-" + role,
        "digest": digest,
        "generation": generation,
        "pages": [
            {"path": page.path, "text": page.text, "digest": page.digest}
            for page in pages
        ],
        "command": command,
    }


def files(ctx, p):
    actor = ctx.actor if ctx.actor.role != "operator" else None
    return instructions(role_name(p.role), ctx.prepared, actor, show(ctx, p))


def require(ctx):
    if ctx.prepared:
        prior = ctx.get("protocol/" + ctx.actor.execution) or {}
        expected = fingerprint(
            [ctx.actor.role, ctx.actor, [page.digest for page in ctx.prepared]]
        )
        if not prior.get("verified") or prior["digest"] != expected:
            raise MissingReads("protocol.required")


def complete(ctx, p):
    key = "protocol/" + ctx.actor.execution
    prior = ctx.get(key)
    if ctx.prepared:
        current = instructions(ctx.actor.role, ctx.prepared, ctx.actor, prior)
        if p.digest != current["digest"] or p.generation != current["generation"]:
            raise Refused("protocol.stale_pages")
        if p.pages != tuple(page.digest for page in ctx.prepared):
            raise Refused("protocol.incomplete_coverage")
    if prior and prior["generation"] >= p.generation:
        if prior["generation"] == p.generation and prior["digest"] == p.digest:
            if ctx.prepared and not prior.get("verified"):
                ctx.put(key, {**prior, "verified": True})
            return show(ctx, p)
        raise Refused("protocol.stale_generation")
    current = {"digest": p.digest, "generation": p.generation}
    ctx.put(key, {**current, "verified": True} if ctx.prepared else current)
    return current


operations = (
    Operation(
        "protocol.complete",
        Confirm,
        complete,
        roles,
        "protocol.reads.completed",
        Completion,
        replay="resource",
        prepare=prepare,
    ),
    Operation(
        "protocol.current",
        Current,
        show,
        roles,
        "protocol.reads.inspected",
        Completion,
        kind="read",
    ),
    Operation(
        "protocol.files",
        Files,
        files,
        (*roles, "operator"),
        "protocol.pages.inspected",
        Instructions,
        kind="read",
        prepare=prepare,
    ),
)


def validate_merger(workspace, params):
    """Guard before workflow hooks. The authority checks again at intent time."""
    if workspace.managed and workspace.receiver:
        pages = load(workspace.root, "merger")
        if pages:
            with (
                workspace.authority(readonly=True) as authority,
                authority.snapshot() as view,
            ):
                if view.actor.role != "merger":
                    raise Refused("role_denied")
                view.prepared = pages
                require(view)
