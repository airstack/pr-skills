"""Record which settings a session ran with, without their private text.

A definition holds the effective settings. Its hash names it. Instruction text and other free text become
a digest and a size. Identities, paths and the version pin are left out, so equal settings on two machines
or in two projects have one hash.
"""

import fcntl
import hashlib
import json
import os
import re
import stat
import time
from collections.abc import Mapping
from pathlib import Path

from aos.core import location, scrub

FOLDER = "config-snapshots"
VERSION = 1
HASH = re.compile(r"[0-9a-f]{16}")
KEY = re.compile(r"[A-Za-z0-9*_][A-Za-z0-9*_.-]{0,79}")
# Too short for a token and without a separator, so there is nothing to scrub. The scrubber is slow.
SHORT = re.compile(r"(?!.*(?:gh[pousr]_|github_pat_))[A-Za-z0-9*@_-]{1,19}", re.I)
SECRET = re.compile(r"token|secret|password|passphrase|credential|authorization|private.?key|api.?key", re.I)
AMOUNT = {"max", "min", "limit", "budget", "count", "window"}
# A model name, a level or another single word. A slash can only separate two words.
CHOICE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._:+@\[\]-]|(?<=[A-Za-z0-9])/(?=[A-Za-z0-9])){0,127}")
# An absolute path can follow a separator, as in --file=/x.
ABSOLUTE = re.compile(r"(?:^|[^A-Za-z0-9_.-])[/~\\]")
LOCAL_KEYS = 32
# The export sends a definition inside one row of a page. Larger settings have a hash and no file.
LIMIT = 128 << 10
FILE = re.compile(r"[0-9a-f]{16}\.json|\.[0-9a-f]{16}\.[0-9]+")
# Who and where, not how a session behaves. Boards and lanes change with the work.
LEFT_OUT = {
    ("project", "id"), ("project", "aos"), ("project", "account"), ("project", "bots"),
    ("project", "board"), ("project", "boards"), ("project", "labels"),
    ("runtime", "telemetry", "tag"), ("runtime", "roles", "*", "account"),
}
ROLE = ("runtime", "roles", "*")
# Text that names a choice, and text that selects a document in the repository. All other text becomes a digest.
CHOICES = {
    ("project", "routing", "*"), ("project", "visibility", "*"), ("project", "adapters", "*"),
    ("runtime", "log", "level"), ("runtime", "wake"), ("runtime", "t3", "mcp"), ("runtime", "model_groups", "*"),
    (*ROLE, "model"), (*ROLE, "effort"), (*ROLE, "models"), (*ROLE, "log", "level"),
}
DOCUMENTS = {
    ("project", "docs", "*"), ("project", "docAliases", "*"), (*ROLE, "reads"),
    *((*ROLE, *kind, *form) for kind in (("startup", "inject"), ("references",))
      for form in ((), ("replace",), ("file",), ("replace", "file"))),
    (*ROLE, "startup", "instructions", "file"), (*ROLE, "startup", "instructions", "replace", "file"),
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


def named(key):
    return key if KEY.fullmatch(key) and unchanged(key) else "key:" + digest(key)["sha"]


def secret(key, value=None):
    """`max_tokens` with a number is a setting. All other values of a secret-like name are hidden."""
    if not SECRET.search(key):
        return False
    words = {w.lower() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+", key)}
    amount = type(value) in (int, float) and words & AMOUNT and not SECRET.search(re.sub("token", "", key, flags=re.I))
    return not amount


def plain(text, path):
    if path in CHOICES:
        return bool(CHOICE.fullmatch(text)) and "://" not in text and unchanged(text)
    return (path in DOCUMENTS and len(text) <= 256 and text.isprintable() and "://" not in text
            and not ABSOLUTE.search(text) and unchanged(text))


def clean(value, path=()):
    if isinstance(value, Mapping):
        result = {}
        for key, item in value.items():
            at = (*path, "*" if path in NAMED else key)
            if at in LEFT_OUT:
                continue
            result[named(key)] = "[redacted]" if path not in NAMED and secret(key, item) else clean(item, at)
        return result
    if isinstance(value, (list, tuple)):
        return [clean(item, path) for item in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        return value if plain(value, path) else digest(value)
    return value


def definition(layers):
    return {"v": VERSION} | {name: clean(layers[name], (name,)) for name in ("project", "runtime", "machine")}


def fingerprint(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def local_name(name):
    parts = name.split(".")
    if parts[0] == "roles" and parts[2:3] == ["options"]:
        # The names below a credential can be logins. Stop at the credential.
        end = next((i for i in range(3, len(parts)) if secret(parts[i], 0)), len(parts))
        parts = parts[:end + 1]
    name = ".".join(parts)
    return name if len(name) <= 160 and all(KEY.fullmatch(p) and unchanged(p) for p in parts) else "…"


def local_keys(layers):
    """Name the settings that this machine's local file sets. Git has no copy of them."""
    names = sorted({local_name(name.removeprefix("runtime.")) for name, source in layers["sources"].items()
                    if name.startswith("runtime.") and Path(source).name == "runtime.local.jsonc"})
    return {"local": names[:LOCAL_KEYS]} | ({"local_more": len(names) - LOCAL_KEYS} if len(names) > LOCAL_KEYS else {})


def describe(layers, role, steering=None, *, start=True):
    """The fact that a seat start records. None when it cannot be made. A start never depends on it."""
    try:
        fact = {"v": VERSION, "hash": fingerprint(canonical(definition(layers))), "role": role and named(role)} | local_keys(layers)
        if start:
            fact["startup"] = "steering" if steering else "legacy"
        if steering:
            fact["steering"] = steering["digest"]
        return fact
    except Exception:
        return None


def opened(root, create=False):
    """Open the private folder itself. Later calls use the descriptor, so a replaced folder cannot redirect them."""
    folder = Path(root) / FOLDER
    if create:
        location.private(folder, location.mounts(), True)
    handle = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    info = os.fstat(handle)
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        os.close(handle)
        raise ValueError(f"Unsafe storage: {folder}")
    return handle


def private_file(info):
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077 and info.st_nlink == 1


def write(handle, name, raw):
    draft = f".{name[:16]}.{os.getpid()}"
    try:
        flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW
        with os.fdopen(os.open(draft, flags, 0o600, dir_fd=handle), "wb") as out:
            out.write(raw)
        os.replace(draft, name, src_dir_fd=handle, dst_dir_fd=handle)
    except OSError:
        try:
            os.unlink(draft, dir_fd=handle)
        except FileNotFoundError:
            pass
        raise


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
        name, raw = f"{key}.json", text.encode()
        if len(raw) > LIMIT:
            return key
        try:
            handle = opened(layers["directory"])
        except FileNotFoundError:
            handle = opened(layers["directory"], create=True)
        try:
            # The sweep holds this lock while it deletes, so it cannot remove a file that is renewed here.
            # Never wait for it. The next command stores the file again.
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            try:
                if not private_file(os.stat(name, dir_fd=handle, follow_symlinks=False)):
                    return key
                os.utime(name, dir_fd=handle, follow_symlinks=False)
            except FileNotFoundError:
                write(handle, name, raw)
        finally:
            os.close(handle)
    except (OSError, ValueError, KeyError, StopIteration):
        pass
    return key


def load(root, key):
    """Return a stored definition only if its content still matches its name."""
    try:
        handle = opened(root)
        try:
            with os.fdopen(os.open(f"{key}.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=handle), "rb") as stream:
                raw = stream.read(LIMIT + 1) if private_file(os.fstat(stream.fileno())) else b""
        finally:
            os.close(handle)
        if len(raw) <= LIMIT and fingerprint(text := raw.decode()) == key:
            return json.loads(text)
    except (OSError, ValueError):
        pass
    return None


def prune(root, days, now=None):
    """Delete only definitions and interrupted drafts that no session used for this time."""
    try:
        handle = opened(root)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for name in filter(FILE.fullmatch, os.listdir(handle)):
                info = os.stat(name, dir_fd=handle, follow_symlinks=False)
                if stat.S_ISREG(info.st_mode) and info.st_mtime <= (now or time.time()) - days * 86400:
                    os.unlink(name, dir_fd=handle)
        finally:
            os.close(handle)
    except (OSError, ValueError):
        pass


def public(fact):
    """Copy only known fields with the expected form to the export."""
    if not isinstance(fact, dict) or not isinstance(fact.get("hash"), str) or not HASH.fullmatch(fact["hash"]):
        return {}
    result = {"hash": fact["hash"]}
    if isinstance(fact.get("role"), str):
        role = fact["role"]
        result["role"] = role if re.fullmatch("key:" + HASH.pattern, role) else named(role)
    for key, pattern in (("startup", "steering|legacy"),
                         ("steering", HASH.pattern)):
        if isinstance(fact.get(key), str) and re.fullmatch(pattern, fact[key]):
            result[key] = fact[key]
    for key in ("v", "local_more"):
        if type(fact.get(key)) is int and 0 <= fact[key] < 1 << 31:
            result[key] = fact[key]
    if isinstance(fact.get("local"), list):
        result["local"] = [local_name(k) for k in fact["local"][:LOCAL_KEYS] if isinstance(k, str)]
    return result
