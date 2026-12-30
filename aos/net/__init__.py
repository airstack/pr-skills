"""Machine services. Imported only by a linked checkout or a service command."""

import base64
import json
import time

import aos
from aos.host.pin import home, series

VERSION = aos.VERSION or "0.10.0-dev"
SERIES = series(VERSION)
LIMIT = 2 << 20
DAY = 86400
QUEUE = {"inbox send", "inbox ask", "inbox reply", "board complete"}
PAGES = {"inbox", "inbox list", "inbox --wait", "seat start"}


def directory(service):
    if service == "serve":
        from aos.core import machines
        return machines.directory(home())
    return home() / service / SERIES


def read(path, default=None):
    try:
        return json.loads(path.read_bytes())
    except FileNotFoundError:
        return default


def encode(data):
    return json.dumps(data, separators=(",", ":"), allow_nan=False).encode()


def pack(data):
    return base64.b64encode(data).decode()


def unpack(data):
    return base64.b64decode(data, validate=True)


def utc(stamp):
    return time.strftime("%H:%M UTC", time.gmtime(stamp))


def options(args):
    prepare = getattr(args, "prepare", None)
    return prepare.args[-1] if getattr(prepare, "args", ()) else args


def command(registry, call):
    words = call["words"]
    if not isinstance(words, list) or not all(isinstance(w, str) for w in words):
        raise ValueError("Invalid words")
    path = registry.command_path(words)
    if not path or registry.places[path] != "hub" or path != call["path"] or "--help" in words or "-h" in words:
        raise ValueError("Command requires local access")
    flags = call["flags"]
    if flags.keys() != {"operator", "override", "dry_run", "json"} or any(type(v) != bool for v in flags.values()):
        raise ValueError("Invalid flags")
    if "context" in call and (path not in QUEUE or not call["context"] or flags["dry_run"]):
        raise ValueError("Cannot queue this command")
    return "read" if flags["dry_run"] else registry.commands[path][1]
