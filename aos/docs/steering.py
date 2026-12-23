"""Resolve role steering against the active checkout. Keep display text out of facts."""

import hashlib
import json
import re
import shlex
from functools import lru_cache
from pathlib import Path

from . import reader
from .expect import identity, locate
from .roots import Refusal, Roots, check

FORMAT = dict(instructions_heading="# Instructions", references_heading="# References",
              references_hint="Read these with `aos read` when relevant to your workflow.",
              separator="---", source="<!-- aos:source {selector} -->")
LIMIT = 32768
KEYS = {"startup", "references", "format"}


def entries(value, kind):
    if isinstance(value, dict) and "replace" in value:
        if set(value) != {"replace"} or not isinstance(value["replace"], list):
            raise ValueError("expected replace array")
        value = value["replace"]
    values = value if isinstance(value, list) else [value]
    if len(values) > 16:
        raise ValueError("at most 16 entries per list")
    for item in values:
        if isinstance(item, str):
            item = {"text" if kind == "instructions" else "file": item}
        if not isinstance(item, dict) or not all(isinstance(v, str) and v for v in item.values()):
            raise ValueError("expected text or file")
        if set(item) == {"text"} and kind != "references":
            yield item
            continue
        if set(item) != {"file"} and not (
            kind == "references" and set(item) == {"file", "description"}
            and item["description"].isprintable()
        ):
            raise ValueError("invalid steering entry")
        try:
            selector = item["file"]
            check(selector)
            if selector.endswith("/") or re.fullmatch(r"[a-z][a-z0-9_-]*:", selector):
                raise ValueError("Use a single document or section")
        except Refusal as exc:
            raise ValueError(exc.code) from None
        yield item


def validate(settings, role):
    startup, fmt = settings.get("startup", {}), settings.get("format", {})
    if not isinstance(startup, dict) or startup.keys() - {"instructions", "inject"}:
        raise ValueError(f"roles.{role}.startup: invalid startup")
    if not isinstance(fmt, dict) or fmt.keys() - FORMAT.keys() or any(
        not isinstance(v, str) for v in fmt.values()
    ):
        raise ValueError(f"roles.{role}.format: invalid format")
    for kind, value in (*startup.items(), ("references", settings.get("references", []))):
        try:
            list(entries(value, kind))
        except ValueError as exc:
            key = kind if kind == "references" else f"startup.{kind}"
            raise ValueError(f"roles.{role}.{key}: {exc}") from exc


def enabled(roles):
    return "inject" in roles.get("*", {}).get("startup", {})


def effective(roles, role, sources):
    fmt = FORMAT.copy()
    groups = dict(instructions=[], inject=[], references=[])
    for key in ("*", role):
        settings = roles.get(key, {})
        fmt.update(settings.get("format", {}))
        for kind in groups:
            ref = kind == "references"
            value = (settings if ref else settings.get("startup", {})).get(kind, [])
            if isinstance(value, dict) and "replace" in value:
                groups[kind].clear()
            path = f"runtime.roles.{key}." + ("" if ref else "startup.") + kind
            source = Path(sources.get(path, "runtime.jsonc")).name
            for i, item in enumerate(entries(value, kind)):
                groups[kind].append((item, dict(kind=kind, origin=key, source=source, index=i)))
    return fmt, groups


def description(lines, metadata):
    for line in metadata:
        if line.startswith("description:"):
            return line.partition(":")[2].strip().strip("\"'")
    title = ""
    fence = comment = False
    for raw in lines[:128]:
        line = raw.strip()
        if line.startswith(("```", "~~~")):
            fence = not fence
            continue
        if fence:
            continue
        if comment or line.startswith("<!--"):
            comment = "-->" not in line
            continue
        if line.startswith("#"):
            title = title or line.lstrip("# ")
        elif line and line != "---":
            return re.split(r"(?<=[.!?])\s", line, maxsplit=1)[0]
    return title


def resolve(item, fact, roots, document, setup):
    """Return (key, text, shown line numbers, hidden line numbers). Text entries have no lines."""
    if "text" in item:
        fact["revision"] = hashlib.sha256(item["text"].encode()).hexdigest()[:16]
        return None, item["text"], (), ()
    spec = item["file"]
    sel, path = locate(roots, spec, fact)
    if sel.kind not in ("heading", "range", "file"):
        raise Refusal("invalid_selector")
    doc = document(path)
    a, b = (reader.sections(sel, doc, 0) or [(1, 0)])[0]
    metadata = []
    if sel.kind == "file" and doc.lines[:1] == ["---"] and "---" in doc.lines[1:128]:
        end = doc.lines.index("---", 1)
        metadata, a = doc.lines[1:end], end + 2
    fact.update(span=[a, b], revision=doc.revision)
    if fact["kind"] == "references":
        note = item.get("description") or description(doc.lines[a-1:min(b, a+127)], metadata)
        note = " ".join(note.split())
        note = note if len(note) <= 120 else note[:119].rstrip() + "…"
        return identity(path, sel), "- " + shlex.quote(spec) + (" — " + note if note else ""), (), ()
    shown, hidden = range(a, b + 1), ()
    if fact["kind"] == "inject" and doc.markdown() and any("<!--" in line and "aos:" in line for line in doc.lines):
        from . import when

        # Read the markers of the whole file. A section can start or end inside a part.
        problems = len(setup.problems)
        dropped, hidden, unknown = when.select(doc.lines, setup)
        setup.problems[problems:] = [f"{spec}: {p}" for p in setup.problems[problems:]]
        shown = when.kept(doc.lines, a, b, dropped, unknown)
        hidden = sorted(n for n in hidden if a <= n <= b)
        if any(doc.lines[n-1].strip() and not when.LINE.match(doc.lines[n-1]) for n in hidden):
            fact["filtered"] = True
    return identity(path, sel), "\n".join(doc.lines[n-1] for n in shown), shown, hidden


def origin(entry):
    field = entry["kind"]
    if field != "references":
        field = "startup." + field
    return f"{entry['source']} roles.{entry['origin']}.{field}[{entry['index']}]"


def labelled(template, selector, fact):
    text = re.sub(r"{(selector|path)}", lambda m: selector if m[1] == "selector" else fact["target"], template)
    if text and fact.get("filtered"):
        from .when import NOTE
        head = text.removesuffix("-->").rstrip()
        text = f"{head} · {NOTE}" + (" -->" if text.endswith("-->") else "")
    return text


def render(roles, role, sources, *, listing=False, roots=None, setup=None):
    roots = roots or Roots.current()
    if setup is None:
        from .when import Setup
        setup = Setup()
    fmt, groups = effective(roles, role, sources)
    document = lru_cache(4)(reader.Document)
    output, facts, covered = [], [], {}
    used = 0
    overflow = None
    # Hash only delivered entries. Keep provenance and presentation in
    # the ordered facts, outside the canonical identity used for comparisons.
    delivered = []

    def remember(kind, fact, content):
        if content and "error" not in fact:
            delivered.append((kind, fact.get("target", ""), fact["revision"],
                              hashlib.sha256(content.encode()).hexdigest()))

    for kind, group in groups.items():
        if listing and kind != "references":
            continue
        chunks = {}
        for item, fact in group:
            spec = item.get("file", "")
            shown = hidden = ()
            try:
                key, content, shown, hidden = resolve(item, fact, roots, document, setup)
            except (Refusal, ValueError, OSError, RuntimeError, IndexError) as exc:
                key = None
                if isinstance(exc, Refusal) and exc.code == "not_found" and exc.fields.get("prefix") == "machine:":
                    fact["state"] = "absent"
                    content = ""
                else:
                    fact["error"] = getattr(exc, "code", "unreadable")
                    content = f"{origin(fact)}: cannot read {spec}: {fact['error']}. Run aos doctor."
            if key and key in chunks and "description" not in item:
                continue
            if fact.get("filtered") and not content.strip():
                fact["state"] = "hidden"
            chunks[key or len(chunks)] = (item, fact, content, shown, hidden)
        first = True
        # Only visible entries can start a group or supply its source label.
        visible = []
        for key, (item, fact, content, shown, hidden) in chunks.items():
            facts.append(fact)
            if not content.strip():
                fact.setdefault("state", "empty")
                continue
            visible.append((key, item, fact, content, shown, hidden))
        for pos, (key, item, fact, content, shown, hidden) in enumerate(visible):
            ref = kind == "references"
            if ref and isinstance(key, tuple):
                a, b = fact["span"]
                if any(x <= a and y >= b for x, y in covered.get(key[0], [])):
                    fact["state"] = "covered"
                    continue
            prefix = []
            if first:
                if kind == "instructions":
                    prefix.append(fmt["instructions_heading"])
                elif ref:
                    prefix.extend([fmt["references_heading"], fmt["references_hint"]])
            if kind == "inject" and (pos == 0 or "file" in visible[pos-1][1]):
                if output:
                    prefix.append(fmt["separator"])
                for _, following, attribution, *_ in visible[pos:]:
                    if "file" in following:
                        if "target" in attribution and "error" not in attribution:
                            prefix.append(labelled(fmt["source"], following["file"], attribution))
                        break
            chunk = "\n".join(filter(None, [*prefix, content]))
            first = False
            raw = (("\n" if output else "") + chunk).encode()
            remaining = LIMIT - 512 - used
            if overflow is not None or len(raw) > remaining:
                if overflow is None:
                    overflow = item.get("file") or origin(fact)
                    if not ref:
                        output.append(raw[:remaining].decode(errors="ignore"))
                        fact["bytes"] = len(output[-1].encode())
                        lead = len(raw) - len(content.encode())
                        remember(kind, fact, raw[lead:remaining].decode(errors="ignore"))
                        if "span" in fact:
                            # Added markers can be outside the span.
                            resume = shown[raw[lead:remaining].count(b"\n")]
                            resume = min(max(resume, fact["span"][0]), fact["span"][1])
                            overflow = f"aos read {shlex.quote(item['file'])} --resume 1:{resume}"
                fact["state"] = "partial" if fact.get("bytes") else "omitted"
                continue
            remember(kind, fact, content)
            output.append(raw.decode())
            used += len(raw)
            fact.update(state="error" if "error" in fact else "listed" if ref else "delivered",
                        bytes=len(raw))
            if not ref and isinstance(key, tuple):
                # A hidden part was not delivered, so a reference to it stays in the list.
                start = fact["span"][0]
                for line in hidden:
                    if line > start:
                        covered.setdefault(key[0], []).append([start, line - 1])
                    start = line + 1
                covered.setdefault(key[0], []).append([start, fact["span"][1]])
    if overflow is not None:
        missed = sum(f["state"] == "omitted" for f in facts)
        output.append(f"\nSteering truncated ({missed} omitted) at " + overflow.encode()[:350].decode(errors="ignore")
                      + ". Use aos read for files or aos read --references for the library.")
    canonical = json.dumps([role, sorted(delivered)], separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode()).hexdigest()[:16]
    return "".join(output), dict(version=1, role=role, digest=digest, entries=facts)


def library(opts, structured):
    import aos
    from aos.core import Failure, seats
    from aos.host import config, projects
    from aos.host.cli import Host

    layers = config.checkout(Path.cwd())
    role = opts.role
    if not role:
        host = Host(projects.resolve())
        try:
            alias = opts.seat
            if not alias:
                instance = host.providers[host.registry.providers["harness"]].identify(host.layers["machine_id"])
                alias = seats.shared_parent(host.store.db, instance)
            if alias:
                row = seats.lookup(host.store.db, alias)
                role = row["role"]
                if aos.trace and not opts.seat:
                    aos.trace.seat = row["id"]
                    aos.trace.select(role)
        finally:
            host.close()
    if not role:
        raise Failure("USAGE", message="No current role. Use aos read --references --role ROLE.")
    roles = layers["runtime"]["roles"]
    from aos.plugins.coordination import protocol_parts
    protocol_parts(role, set(roles) | set(layers["project"]["routing"].values()),
                   Roots.current().checkout, legacy=False)
    text, facts = render(roles, role, layers["sources"], listing=True)
    facts["listing"] = True
    if aos.trace:
        if aos.trace.mode != "dry-run":
            aos.trace.steering = facts
        aos.trace.read = dict(selectors=0, toc=False, resume=False, context=3, max_chars=25000, chars=len(text))
        aos.trace.reads = [dict(i=1, sel="references", form="path")]
    return (dict(text=text, **facts) if structured else text), 0, "OK"


def migration(folder):
    """Propose only affected keys. Never rewrite JSONC or guess optionality."""
    from aos.host.config import load

    changes = {}
    for name in ("project.jsonc", "runtime.jsonc", "runtime.local.jsonc"):
        file = folder / name
        if file.is_symlink():
            raise ValueError("Linked config")
        data = load(file) if file.exists() else {}
        if name == "project.jsonc":
            if "protocol" not in data.get("docAliases", {}):
                changes[name] = dict(docAliases=dict(protocol="pr:protocol.md"))
            continue
        roles = data.get("roles", {})
        patch = {}
        if name == "runtime.jsonc" and not enabled(roles):
            patch["*"] = dict(startup=dict(inject=["@protocol"]))
        for role, settings in roles.items():
            if "reads" not in settings:
                continue
            patch[role] = dict(remove="reads", append_to_startup_inject=settings["reads"])
        if patch:
            changes[name] = dict(roles=patch)
    return dict(preview=True, changes=changes,
                guidance="Review as one change. Move optional selectors to references. Keep local overrides local.")
