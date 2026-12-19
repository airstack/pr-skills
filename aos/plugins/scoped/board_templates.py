"""Optional board display. Machine records never pass through a template."""

import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import click

from aos.core import layout
from aos.native import accounts

from . import decisions, signature
from .runtime import action, checkout

_LIMIT = 8192
_RENDER_LIMIT = 32000
_NAMES = ("issue", "decision", *sorted(set.union(*decisions._FAMILIES.values())))
_IDENTITY = (
    "agent",
    "skill",
    "model",
    "effort",
    "runtime",
    "harness",
    "machine",
    "modelSource",
    "signature",
)
_FIELDS = (
    "action",
    "scope",
    "subject",
    "id",
    "prior",
    "setter",
    "at",
    "until",
    "review_at",
    "role",
    "lane",
    "pr",
    "issues",
    "depends",
    "priority",
    "topic",
    "default",
    "decision",
    "condition",
    "user",
    "repo",
    "target",
    "head",
    "method",
    "auto",
)
_TOKEN = re.compile(r"(\\?)\{\{aos\.([^{}]*)\}\}")


def _escape(value):
    if value is None:
        return ""
    # Keep display values inert even outside the usual public token grammar.
    return re.sub(r"[&<>@*_~\[\]`#|!\\]", lambda m: f"&#{ord(m[0])};", str(value))


def _values(row, actor, config):
    owner = None
    if row.get("owner"):
        owner = signature.identity(
            config, {"agent": row["owner"], "skill": row.get("role")}, reference=True
        )
    values = {}
    for name, person in (
        ("actor", actor),
        ("decision.owner", owner),
        (
            "assignment.owner",
            owner if row.get("action") in decisions._FAMILIES["assignment"] else None,
        ),
    ):
        for field in _IDENTITY:
            value = (person or {}).get(field)
            values[f"{name}.{field}"] = (
                value.replace("@", "&#64;")
                if field == "signature" and value
                else _escape(value)
            )

    data = {k: _escape(row.get(k)) for k in _FIELDS}
    for key in ("at", "until", "review_at"):
        if key in row:
            data[key] = datetime.fromtimestamp(row[key], UTC).strftime(
                "%Y-%m-%d %H:%M:%S UTC"
            )
    for key in ("issues", "depends"):
        data[key] = ", ".join(f"#{n}" for n in row.get(key, ()))
    if "pr" in row:
        data["pr"] = f"#{row['pr']}"
    work = [
        f"{name} {data[key]}"
        for key, name in (("pr", "PR"), ("issues", "Issues"), ("lane", "Lane"))
        if data[key]
    ]
    data["work"] = " · ".join(work) or ("Fleet" if row else "")
    details = []
    if owner:
        details.append(
            f"- Owner: {values['decision.owner.signature'] or values['decision.owner.agent']}"
        )
    for key in (
        "role",
        "priority",
        "depends",
        "condition",
        "user",
        "topic",
        "default",
        "decision",
        "repo",
        "target",
        "head",
        "method",
        "auto",
        "until",
        "review_at",
    ):
        if key in row:
            details.append(f"- {key.replace('_', ' ').capitalize()}: {data[key]}")
    data["details"] = "\n".join(details)
    values.update(("decision." + k, v) for k, v in data.items())
    return values


def _expand(template, values):
    if not template.strip() or "{{aos." in _TOKEN.sub("", template):
        raise ValueError("empty template or incomplete variable")
    count = size = 0

    def substitute(match):
        nonlocal count, size
        if match[1]:
            return match[0][1:]
        key = match[2]
        if key not in values:
            raise ValueError("unknown board template variable")
        if key == "actor.signature":
            count += 1
            if count > 1:
                raise ValueError("duplicate actor signature")
        size += len(values[key])
        if size > _RENDER_LIMIT:
            raise ValueError("board output too long")
        return values[key]

    result = _TOKEN.sub(substitute, template).strip()
    if not result:
        raise ValueError("empty board display")
    if not count and values["actor.signature"]:
        result += "\n\n" + values["actor.signature"]
    if len(result) > _RENDER_LIMIT or any(s in result for s in ("<!--", "-->", "\0")):
        raise ValueError("unsafe or oversized board display")
    return result


def _render(row, actor, config, read, *, shared=False):
    values = _values(row, actor, config)
    base = "decision" if row else "issue"
    for name in [row["action"], base] if row and not shared else [base]:
        template = read(name, _LIMIT)
        if template is not None:
            return _expand(template, values)
    from .board_defaults import DEFAULTS

    return _expand(DEFAULTS[base], values)


def publication(root, marker, row=None):
    """Keep a valid marker publishable even when optional rendering fails."""
    try:
        config, read = accounts.trusted(root, with_reader=True) or (None, None)
        actor = signature.publisher(config, "board")
        if read:
            try:
                return marker + "\n\n" + _render(row or {}, actor, config, read)
            except (OSError, ValueError, subprocess.SubprocessError):
                click.echo("Invalid board override. Using bundled template.", err=True)
        return marker + "\n\n" + _render(row or {}, actor, config, lambda *_: None)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        click.echo(
            "Board display unavailable. Publishing the machine record only.", err=True
        )
        return marker


def _candidate(root):
    directory = Path(root) / layout.directory(root) / "templates" / "board"
    if directory.parent.is_symlink() or directory.is_symlink():
        raise ValueError("linked board directory")
    return lambda name, limit: layout.bounded(directory / (name + ".md"), limit)


def _sample(name, config):
    actor = signature.identity(config, {"agent": "director-1", "skill": "pr-director"})
    if name == "issue":
        return {}, actor
    fields = {"action": "assign" if name == "decision" else name, "pr": 42}
    if name in ("decision", "assign", "handoff", "ruling"):
        fields["owner"] = "reader-1"
    if name in (
        "decision",
        "assign",
        "handoff",
        "hold",
        "pause",
        "drain",
        "defer",
        "ruling",
    ):
        fields["until"] = 1800003600
    if name == "drain":
        fields["review_at"] = 1800007200
    if name == "ruling":
        fields.update(topic="release", default="hold")
    if name == "priority":
        fields["priority"] = 0
    if name in ("plan", "group"):
        fields["issues"] = [31, 32]
    if name == "queue":
        fields.update(head="a" * 40, method="merge", target="main", repo="demo/project")
    return decisions.prepare(
        dict(fields, id="sample"), [], 1800000000, "director-1"
    ), actor


def validate_templates(root, config):
    try:
        read = _candidate(root)
        for name in _NAMES:
            text = read(name, _LIMIT)
            if text is not None:
                row, actor = _sample(name, config)
                _expand(text, _values(row, actor, config))
    except (OSError, ValueError) as exc:
        raise click.ClickException(f"Invalid templates/board file ({exc})") from None


@action("board.preview", write=False)
@click.argument("name", type=click.Choice(_NAMES), default="assign")
def preview(name):
    """Preview checkout templates locally with sample public data."""
    from .config import _read

    root = checkout()
    config = _read(root)
    validate_templates(root, config)
    row, actor = _sample(name, config)
    return {
        "markdown": _render(
            row, actor, config, _candidate(root), shared=name == "decision"
        )
    }
