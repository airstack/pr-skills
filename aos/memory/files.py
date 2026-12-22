"""Managed Markdown notes. The index is expendable."""

import fcntl
import hashlib
import json
import os
import re
import stat
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from aos.core import Failure, location, uid

TYPES = ("note", "feedback", "user", "learning")
SLUG = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?")
SEAT = re.compile(r"s[0-9a-f]{32}")
MAX = 1 << 20


def timestamp():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def revision(raw):
    return hashlib.sha256(raw).hexdigest()[:16]


def workspace(root, seat, create=False, *, mounts=None):
    if not SEAT.fullmatch(seat):
        raise ValueError("Invalid workspace ID")
    if mounts is None:
        mounts = location.mounts()
    folder = root / "workspaces" / seat
    for path in (folder.parent, folder, folder / "memory"):
        location.private(path, mounts, create)
    if create:
        location.private(folder / "scratch", mounts, True)
    return folder


@contextmanager
def locked(folder, *, timeout=0.5):
    fd = os.open(folder, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
        if not os.path.samestat(os.fstat(fd), folder.lstat()):
            raise ValueError("Workspace changed")
        yield
    finally:
        os.close(fd)


def load(path):
    if path.resolve() != path:
        raise ValueError("Linked memory file")
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise ValueError("Unsafe workspace file")
        raw = file.read(MAX + 1)
    if len(raw) > MAX or b"\0" in raw:
        raise ValueError("Expected a UTF-8 file up to 1 MiB")
    return raw


def stage(path, raw):
    if path.parent.resolve() != path.parent or len(raw) > MAX:
        raise ValueError("Unsafe path or file exceeds 1 MiB")
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        try:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            os.unlink(f.name)
            raise
    return Path(f.name)


def publish(path, raw):
    stage(path, raw).replace(path)


def encode(note, body):
    lines = ["---"]
    for key in ("name", "description"):
        lines.append(f"{key}: " + json.dumps(note[key], ensure_ascii=False))
    lines.append("metadata:")
    for key, value in note["metadata"].items():
        lines.append(f"  {key}: " + json.dumps(value, ensure_ascii=False))
    return ("\n".join(lines) + "\n---\n\n" + body).encode()


def parse(raw, name, seat):
    header, sep, _ = raw[:16384].partition(b"\n---\n")
    if not sep or not header.startswith(b"---\n") or not SLUG.fullmatch(name):
        raise ValueError("Malformed frontmatter")
    note = {}
    section = note
    for line in header.decode().splitlines()[1:]:
        if line == "metadata:":
            section = note["metadata"] = {}
            continue
        key, _, value = line.strip().partition(": ")
        if not re.fullmatch("[a-zA-Z]+", key) or key in section:
            raise ValueError("Invalid key")
        section[key] = json.loads(value)
    meta = note["metadata"]
    if (note["name"] != name or meta["seat"] != seat or meta["type"] not in TYPES
            or not re.fullmatch("m[0-9a-f]{32}", meta["id"])
            or not isinstance(meta["scopes"], list)
            or not all(isinstance(v, str) for v in meta["scopes"])
            or not isinstance(note["description"], str) or not note["description"].isprintable()
            or not 1 <= len(note["description"]) <= 240):
        raise ValueError("Invalid identity or description")
    for key in ("created", "modified"):
        if not datetime.fromisoformat(meta[key]).tzinfo:
            raise ValueError("Missing timezone")
    return note


BAD = (OSError, TypeError, ValueError, KeyError, RecursionError, OverflowError)


def notes(folder):
    rows, warnings, seen = [], [], set()
    for file in sorted((folder / "memory").glob("*.md")):
        try:
            raw = load(file)
            note = parse(raw, file.stem, folder.name)
            meta = note["metadata"]
            if meta["id"] in seen:
                raise ValueError("Duplicate memory ID")
            seen.add(meta["id"])
            rows.append(dict(name=file.stem, description=note["description"],
                             revision=revision(raw), **{k: meta[k] for k in
                             ("seat", "type", "id", "scopes", "modified")}))
        except BAD:
            warnings.append(f"Repair memory/{file.name}")
    rows.sort(key=lambda r: (r["modified"], r["id"]), reverse=True)
    return rows, warnings


def index(folder):
    rows, warnings = notes(folder)
    lines = ["# Memory · recalled context, verify before use"]
    for r in rows:
        desc = re.sub(r"([\\`*_{}\[\]<>])", r"\\\1", r["description"])
        lines.append(f"- [{r['name']}](memory/{r['name']}.md) · {r['type']} · {r['modified']} · {desc}")
    raw = ("\n".join(lines) + "\n").encode()
    publish(folder / "MEMORY.md", raw)
    return lines, warnings


def prepare(folder, opts, row, scopes, instance, harness, body):
    name = opts.name
    if not SLUG.fullmatch(name):
        raise Failure("USAGE", message="Expected a lowercase slug, up to 64 characters")
    path = folder / "memory" / (name + ".md")
    raw = load(path) if os.path.lexists(path) else None
    if (revision(raw) if raw is not None else None) != opts.if_revision:
        raise Failure("CONFLICT", message="Memory changed. Reread and use --if-revision.")
    now = timestamp()
    if raw is None:
        if opts.delete or not opts.description:
            raise Failure("USAGE", message="Create with --description or specify an existing note")
        meta = dict(id="m" + uid(), type="note", seat=row["id"], role=row["role"],
                    scopes=scopes, harness=harness, created=now)
        if instance.native:
            meta["originSessionId"] = instance.native
        note = dict(name=name, metadata=meta)
    else:
        note = parse(raw, name, row["id"])
        meta = note["metadata"]
    if opts.delete:
        return path, None, meta, "delete", revision(raw)
    if opts.description is not None:
        note["description"] = opts.description
    meta.update(type=opts.type or meta["type"], modified=now, lastEditorHarness=harness)
    if instance.native:
        meta["lastEditorSessionId"] = instance.native
    else:
        meta.pop("lastEditorSessionId", None)
    data = encode(note, body)
    parse(data, name, row["id"])
    return path, stage(path, data), meta, "update" if raw else "create", revision(data)
