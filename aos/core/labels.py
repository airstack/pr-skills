"""The only translation between provider labels and board lanes."""

import re


def lane(text, board):
    match = re.fullmatch(r"lane:(?:([\w-]+)/)?([\w-]+)", text)
    if not match:
        raise ValueError("Expected lane:x or lane:board/x")
    return match[1] or board, match[2]


def lanes(project, names):
    for name in names:
        value = project["labels"].get(name, name)
        if value.startswith("lane:"):
            try:
                board, key = lane(value, project["board"])
            except ValueError:
                continue
            if key in project["boards"].get(board, {}).get("lanes", []):
                yield board, key
