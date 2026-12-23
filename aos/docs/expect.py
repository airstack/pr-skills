"""Resolve advisory role reads without rendering document contents."""

import hashlib
import json
import shlex
from functools import cache
from urllib.parse import unquote

from . import reader
from .check import references
from .roots import Refusal, Roots


def locate(roots, spec, fact):
    direct = roots.expand(spec, fact)
    prefix, rest = roots.split(direct, fact)
    if not rest or rest.endswith("/"):
        raise Refusal("invalid_selector")
    _, sel, path = reader.locate(roots, prefix, rest)
    if path.is_dir():
        raise Refusal("invalid_selector")
    fact["target"] = roots.target(path)
    if sel.kind == "heading":
        fact["target"] += "#" + reader.slug(unquote(sel.fragment))[:128]
    if not path.exists():
        raise Refusal("not_found", prefix=prefix)
    return sel, path


def identity(path, sel):
    if sel.kind == "range":
        return path, sel.start, sel.end
    if sel.kind == "heading":
        return path, reader.slug(unquote(sel.fragment))
    return (path,)


def citations(roots, texts):
    cited = set()
    for lines in texts:
        for _, kind, spec in references(lines, False, content_only=True):
            if kind != "read":
                continue
            try:
                sel, path = locate(roots, spec, {})
                cited.add(identity(path, sel))
            except (Refusal, OSError, ValueError, IndexError):
                continue
    return cited


def targets(roots, reads, texts, document):
    cited = citations(roots, texts)
    for i, spec in enumerate(reads, 1):
        fact = dict(i=i, form="path", at="start")
        try:
            sel, path = locate(roots, spec, fact)
            doc = document(path)
            span = reader.sections(sel, doc, 0)
            if sel.kind == "heading":
                fact["target"] = roots.target(path) + "#" + sel.fragment
            fact.update(revision=doc.revision, lines=doc.total, span=list(span[0]) if span else [1, 0])
            if identity(path, sel) in cited or (sel.kind == "heading" and (path,) in cited):
                fact["at"] = "skill"
        except Refusal as exc:
            fact["error"] = exc.code
        except (OSError, ValueError, IndexError):
            fact["error"] = "unreadable"
        yield fact


def reading(role, reads, source, text, delegated):
    roots = Roots.current()
    facts = list(targets(roots, reads, [text.splitlines()], cache(reader.Document)))
    effective = [[s, roots.aliases.get(s[1:])] if s.startswith("@") else s for s in reads]
    digest = hashlib.sha256(json.dumps(effective, separators=(",", ":")).encode()).hexdigest()[:16]
    expect = dict(role=role, source=source, delegated=delegated, digest=digest, targets=facts)
    pending = [s for s, fact in zip(reads, facts) if fact["at"] == "start"]
    command = ""
    if pending:
        command = f"Repo reading for {role} ({source} roles.{role}.reads):\naos read " + shlex.join(pending)
    return command, expect
