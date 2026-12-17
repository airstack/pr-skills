"""Bounded, numbered excerpts from regular files inside one checkout."""

import re
from pathlib import Path

MAX_FILE = 2 * 1024 * 1024


def parse(spec):
    if not spec.isprintable() or len(spec) > 1024:
        raise ValueError
    name, mark, pattern = spec.partition(":/")
    if mark and pattern.endswith("/"):
        return name, re.compile(pattern[:-1]), 1, None
    span = re.fullmatch(r"(.+):(\d+)-(\d*)", spec)
    if not span:
        return spec, None, 1, None
    return span[1], None, int(span[2]), int(span[3]) if span[3] else None


def windows(lines, rx, context):
    groups = []
    matches = 0
    for line, text in enumerate(lines, 1):
        if not rx.search(text):
            continue
        matches += 1
        start, end = max(1, line - context), min(len(lines), line + context)
        if groups and start <= groups[-1][1] + 1:
            groups[-1] = (groups[-1][0], end)
        else:
            groups.append((start, end))
    return groups, matches


def excerpts(root, spec, context):
    name, rx, start, end = parse(spec)
    path = (root / Path(name)).resolve(strict=True)
    parts = path.relative_to(root).parts
    if (
        start < 1
        or ".git" in parts
        or not path.is_file()
        or path.stat().st_size > MAX_FILE
    ):
        raise ValueError
    with path.open("rb") as stream:
        raw = stream.read(MAX_FILE + 1)
    if b"\0" in raw or len(raw) > MAX_FILE:
        raise ValueError
    lines = raw.decode().splitlines()
    total = len(lines)
    head = f"of {total} lines"
    if rx is None:
        spans = [(start, min(end, total) if end is not None else total)]
    else:
        spans, count = windows(lines, rx, context)
        head = f"{count} matches, {head}"
    yield f"==> {spec} ({head})", spec
    for i, (first, last) in enumerate(spans):
        if i:
            yield "--", f"{name}:{first}-{last}"
        for line in range(first, last + 1):
            text = lines[line - 1]
            if len(text) > 2000:
                text = text[:2000] + " … [line cut]"
            yield f"{line:>6}\t{text}", f"{name}:{line}-{last}"


def render(root, specs, context, cap):
    output = []
    failed = False
    for index, spec in enumerate(specs):
        try:
            for text, resume in excerpts(root, spec, context):
                marker = f"TRUNCATED|next={resume}"
                if index + 1 < len(specs):
                    marker += "|then=" + " ".join(specs[index + 1 :])
                if len(text) + len(marker) + 2 > cap:
                    output.append(marker[: cap - 1])
                    return "\n".join(output), failed
                output.append(text)
                cap -= len(text) + 1
        except (ValueError, OSError, RuntimeError, re.error, OverflowError):
            failed = True
            message = f"ERROR|{index + 1}|invalid spec or unreadable checkout text"
            if len(message) + 1 > cap:
                break
            output.append(message)
            cap -= len(message) + 1
    return "\n".join(output), failed
