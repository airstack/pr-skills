"""Preserve email, inline code and fenced Markdown. Escape visible mentions."""

import re

MENTION = re.compile(rb"(?<![\w@.+-])@(?=[a-zA-Z0-9])")
FENCE = re.compile(rb" {0,3}(`{3,}|~{3,})")
INLINE = re.compile(rb"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)", re.S)


def visible(data):
    pieces = []
    start = 0
    for m in INLINE.finditer(data):
        pieces.extend((MENTION.sub("@\u200b".encode(), data[start : m.start()]), m[0]))
        start = m.end()
    pieces.append(MENTION.sub("@\u200b".encode(), data[start:]))
    return b"".join(pieces)


def render(data, destination):
    if title := destination.get("prefix"):
        data = title.encode() + b"\n\n" + data
    if not destination.get("escape_mentions"):
        return data
    output = []
    pending = []
    fence = None
    for line in data.splitlines(keepends=True):
        marker = FENCE.match(line)
        if fence:
            output.append(line)
            if (
                marker
                and marker[1].startswith(fence)
                and not line[marker.end() :].strip()
            ):
                fence = None
        elif marker:
            output.extend((visible(b"".join(pending)), line))
            pending.clear()
            fence = marker[1]
        else:
            pending.append(line)
    return b"".join(output) + visible(b"".join(pending))
