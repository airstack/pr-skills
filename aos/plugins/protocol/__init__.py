"""Supply role supplements. A presentation record never grants authority."""

from typing import get_args

from aos.core.api import Name, Operation, Refused, Wire
from aos.core.types import Head, Number

from ..seats import Role
from .pages import Page, fingerprint, resolve

roles = get_args(Role)


class Files(Wire):
    role: Name


class Receipt(Wire):
    generation: Number
    digest: Head
    version: Name | None = None


class Instructions(Receipt, kw_only=True):
    role: Name
    pages: tuple[Page, ...]


class Current(Wire):
    pass


def role_name(value):
    role = value.removeprefix("pr-")
    if role not in roles:
        raise Refused("protocol.unknown_role")
    return role


def prepare(root, actor, params):
    role = role_name(params.role) if isinstance(params, Files) else actor.role
    if actor.role not in ("operator", role):
        raise Refused("protocol.role_mismatch")
    return resolve(root, role)


def show(ctx, p):
    prior = ctx.get("protocol/" + ctx.actor.execution) or {}
    return {k: prior[k] for k in ("generation", "digest", "version") if k in prior}


def instructions(role, prepared, actor=None, prior=None, *, t3=True):
    if not prepared or not prepared[0]:
        raise Refused("protocol.not_installed")
    version, pages = prepared
    if not t3:
        pages = [
            page
            for page in pages
            if page.path != ".agents/skills/pr-protocol/runtime/t3.md"
        ]
    digest = fingerprint([role, actor, version, [page.digest for page in pages]])
    generation = prior["generation"] + (prior["digest"] != digest) if prior else 1
    return {
        "role": "pr-" + role,
        "version": version,
        "digest": digest,
        "generation": generation,
        "pages": [
            {"path": page.path, "text": page.text, "digest": page.digest}
            for page in pages
        ],
    }


def files(ctx, p):
    actor = ctx.actor if ctx.actor.role != "operator" else None
    route = (ctx.get("seat/" + actor.seat) or {}).get("route", "") if actor else ""
    return instructions(
        role_name(p.role),
        ctx.prepared,
        actor,
        show(ctx, p),
        t3=not actor or route.startswith("t3:"),
    )


def record(ctx, p):
    key = "protocol/" + ctx.actor.execution
    prior = ctx.get(key)
    current = {"digest": p.digest, "generation": p.generation}
    if ctx.production:
        expected = files(ctx, Files(ctx.actor.role))
        current["version"] = p.version
        if any(expected[k] != v for k, v in current.items()):
            raise Refused("protocol.stale_pages")
    if prior and prior["generation"] >= p.generation:
        if prior == current:
            return current
        raise Refused("protocol.stale_generation")
    ctx.put(key, current)
    return current


operations = (
    Operation(
        "protocol.record",
        Receipt,
        record,
        roles,
        "protocol.pages.presented",
        Receipt,
        replay="resource",
        prepare=prepare,
    ),
    Operation(
        "protocol.current",
        Current,
        show,
        roles,
        "protocol.reads.inspected",
        Receipt,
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
