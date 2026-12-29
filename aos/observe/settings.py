"""Record which settings a session ran with, without their private text.

A definition holds the effective settings. Its hash names it. Instruction text and other free text become
a digest and a size. Identities, paths and the version pin are left out, so equal settings on two machines
or in two projects have one hash.
"""

import hashlib
import json
import os
import re
import time
from collections.abc import Mapping
from pathlib import Path

from aos.core import location, scrub

FOLDER = "config-snapshots"
VERSION = 1
HASH = re.compile(r"[0-9a-f]{16}")
KEY = re.compile(r"[A-Za-z0-9*_.-]{1,80}")
# Too short for a token and without a separator, so there is nothing to scrub. The scrubber is slow.
SHORT = re.compile(r"[A-Za-z0-9*@_-]{1,19}")
SECRET = re.compile(r"token|secret|password|passphrase|credential|authorization|private.?key|api.?key", re.I)
LOCAL_KEYS = 32
# Who and where, not how a session behaves. Boards and lanes change with the work.
LEFT_OUT = {
    ("project", "id"), ("project", "aos"), ("project", "account"), ("project", "bots"),
    ("project", "board"), ("project", "boards"), ("project", "labels"),
    ("runtime", "telemetry", "tag"), ("runtime", "roles", "*", "account"),
}
# Text that is a name, a choice or a document in the repository. All other text becomes a digest.
PLAIN = {
    ("project", "docs", "*"), ("project", "docAliases", "*"), ("project", "routing", "*"),
    ("project", "visibility", "*"), ("project", "adapters", "*"),
    ("runtime", "log", "level"), ("runtime", "wake"), ("runtime", "t3", "mcp"),
    ("runtime", "model_groups", "*"),
    *(("runtime", "roles", "*", *key) for key in (
        ("model",), ("effort",), ("models",), ("reads",), ("log", "level"),
        ("startup", "inject"), ("startup", "inject", "replace"), ("startup", "inject", "file"),
        ("startup", "inject", "replace", "file"), ("startup", "instructions", "file"),
        ("startup", "instructions", "replace", "file"),
        ("references",), ("references", "replace"), ("references", "file"), ("references", "replace", "file"),
    )),
}
# The names below these keys are chosen by the user.
NAMED = {("project", "docs"), ("project", "docAliases"), ("project", "routing"), ("project", "visibility"),
         ("project", "adapters"), ("runtime", "model_groups"), ("runtime", "roles")}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(text):
    raw = text.encode()
    return {"sha": hashlib.sha256(raw).hexdigest()[:16], "bytes": len(raw)}


def unchanged(text):
    return bool(SHORT.fullmatch(text)) or scrub(text) == text


def plain(text):
    return bool(SHORT.fullmatch(text)) or (len(text) <= 256 and text.isprintable() and not text.startswith(("/", "~", "\\")) and "://" not in text
            and not re.match(r"[A-Za-z]:[\\/]", text) and scrub(text) == text)


def clean(value, path=()):
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            at = (*path, "*" if path in NAMED else key)
            if at in LEFT_OUT:
                continue
            name = key if KEY.fullmatch(key) and unchanged(key) else "key:" + digest(key)["sha"]
            result[name] = "[redacted]" if SECRET.search(key) else clean(item, at)
        return result
    if isinstance(value, (list, tuple)):
        return [clean(item, path) for item in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        return value if path in PLAIN and plain(value) else digest(value)
    return value


def definition(layers):
    return {"v": VERSION} | {name: clean(layers[name], (name,)) for name in ("project", "runtime", "machine")}


def fingerprint(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def local_keys(layers):
    """Name the settings that this machine's local file sets. Git has no copy of them."""
    names = sorted(name.removeprefix("runtime.") for name, source in layers["sources"].items()
                   if name.startswith("runtime.") and Path(source).name == "runtime.local.jsonc")
    shown = ["…" if len(n) > 160 or not re.fullmatch(r"[A-Za-z0-9*_.-]+", n) or not unchanged(n) else n
             for n in names[:LOCAL_KEYS]]
    return {"local": shown} | ({"local_more": len(names) - LOCAL_KEYS} if len(names) > LOCAL_KEYS else {})


def describe(layers, role, steering=None, *, start=True):
    """The fact that a seat start records. None when it cannot be made. A start never depends on it."""
    try:
        fact = {"v": VERSION, "hash": fingerprint(canonical(definition(layers))), "role": role} | local_keys(layers)
        if start:
            fact["startup"] = "steering" if steering else "legacy"
        if steering:
            fact["steering"] = steering["digest"]
        return fact
    except Exception:
        return None


def remember(layers):
    """Store the definition once for each hash and return the hash. Later uses only renew its time."""
    if "machine" not in layers:
        return None  # Some commands read only the repository settings.
    try:
        text = canonical(definition(layers))
        key = fingerprint(text)
    except Exception:
        return None
    try:
        folder = Path(layers["directory"]) / FOLDER
        path = folder / f"{key}.json"
        try:
            os.utime(path, follow_symlinks=False)
        except FileNotFoundError:
            table = location.mounts()
            location.private(folder, table, True)
            draft = folder / f".{key}.{os.getpid()}"
            try:
                with os.fdopen(os.open(draft, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600), "w") as out:
                    out.write(text)
                os.replace(draft, path)
            finally:
                draft.unlink(missing_ok=True)
    except (OSError, ValueError, KeyError, StopIteration):
        pass
    return key


def load(root, key):
    """Return a stored definition only if its content still matches its name."""
    try:
        path = Path(root) / FOLDER / f"{key}.json"
        location.check(path, location.mounts())
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW)) as stream:
            text = stream.read((1 << 18) + 1)
        if len(text) <= 1 << 18 and fingerprint(text) == key:
            return json.loads(text)
    except (OSError, ValueError, StopIteration):
        pass
    return None


def prune(root, days, now=None):
    try:
        for path in (Path(root) / FOLDER).iterdir():
            if path.lstat().st_mtime <= (now or time.time()) - days * 86400:
                path.unlink(missing_ok=True)
    except OSError:
        pass


def public(fact):
    """Copy only known fields with the expected form to the export."""
    if not isinstance(fact, dict) or not isinstance(fact.get("hash"), str) or not HASH.fullmatch(fact["hash"]):
        return {}
    result = {"hash": fact["hash"]}
    for key, pattern in (("role", r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}"), ("startup", "steering|legacy"),
                         ("steering", HASH.pattern)):
        if isinstance(fact.get(key), str) and re.fullmatch(pattern, fact[key]):
            result[key] = fact[key]
    for key in ("v", "local_more"):
        if type(fact.get(key)) is int and 0 <= fact[key] < 1 << 31:
            result[key] = fact[key]
    if isinstance(fact.get("local"), list):
        result["local"] = [k for k in fact["local"][:LOCAL_KEYS]
                           if isinstance(k, str) and re.fullmatch(r"…|[A-Za-z0-9*_.-]{1,160}", k)]
    return result
