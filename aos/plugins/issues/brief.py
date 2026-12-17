"""One bounded read-only brief in the private fleet directory."""

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from aos.core.api import Refused
from aos.core.registry import digest

from .github import issue_row

MAX_BYTES = 256 * 1024
MAX_ITEMS = 1000


def fetch(forge, kind, number):
    if kind == "issue":
        return issue_row(forge, number)
    row = forge.api(f"repos/{forge.repo}/pulls/{number}")
    if (
        kind != "pr"
        or not isinstance(row, dict)
        or row.get("number") != number
        or str(row.get("url")).lower()
        != f"https://api.github.com/repos/{forge.repo}/pulls/{number}"
    ):
        raise Refused("issue.invalid_destination")
    return row


def brief(root, forge, kind, number):
    row = fetch(forge, kind, number)
    pr = kind == "pr"
    count = row.get("changed_files" if pr else "comments")
    if type(count) is not int or not 0 <= count <= MAX_ITEMS:
        raise Refused("issue.brief_item_limit")
    document = bytearray()

    def add(text):
        document.extend(text.encode())
        if len(document) > MAX_BYTES:
            raise Refused("issue.brief_byte_limit")

    try:
        add(f"# {kind.upper()} #{number} {row['title']}\n\nState {row['state']}\n")
        add("Labels " + ", ".join(item["name"] for item in row["labels"]) + "\n")
        if pr:
            add(
                f"Head {row['head']['ref']} @ {row['head']['sha']} into {row['base']['ref']} draft={row['draft']}\n"
            )
        add("\n## Body\n\n" + (row["body"] or "") + "\n")
        endpoint = f"pulls/{number}/files" if pr else f"issues/{number}/comments"
        seen = set()
        for start in range(0, count, 100):
            page = forge.api(
                f"repos/{forge.repo}/{endpoint}?per_page=100&page={start // 100 + 1}"
            )
            if not isinstance(page, list) or len(page) != min(count - start, 100):
                raise Refused("issue.incomplete_brief")
            for item in page:
                key = item["filename" if pr else "id"]
                if key in seen:
                    raise Refused("issue.incomplete_brief")
                seen.add(key)
                if pr:
                    add(f"\n- {item['status']} {key}")
                else:
                    add(
                        f"\n## Comment {key} by {item['user']['login']}\n\n{item['body']}\n"
                    )
        add("\n")
        current = fetch(forge, kind, number)
        fields = (
            "updated_at",
            "title",
            "state",
            "labels",
            "body",
            "comments",
            "changed_files",
            "draft",
        )
        if any(row.get(k) != current.get(k) for k in fields) or (
            pr
            and any(
                row[ref][k] != current[ref][k]
                for ref in ("head", "base")
                for k in ("ref", "sha")
                if k in row[ref]
            )
        ):
            raise Refused("issue.brief_changed")
    except (TypeError, AttributeError, KeyError) as exc:
        raise Refused("issue.incomplete_brief") from exc
    name = f"{kind}-{number}-{digest(forge.repo)}.md"
    destination = Path(root) / name
    with NamedTemporaryFile(dir=root, delete=False) as stream:
        try:
            stream.write(document)
            stream.close()
            os.replace(stream.name, destination)
        finally:
            Path(stream.name).unlink(missing_ok=True)
    return {"file": str(destination), "items": count, "bytes": len(document)}
