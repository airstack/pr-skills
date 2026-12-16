"""Lossy local diagnostics. No observer code, files, threads or child processes on the write path.

The launcher execs. Carry one invocation across that boundary, then let children
inherit its ID as parent. Only entry points with a result boundary report exits.
"""

import json
import os
import re
import stat
import sys
import time
from contextlib import contextmanager
from threading import local

MAX_BYTES = 2048
MAX_PENDING = 32
LOCAL = local()
CALL = "_AOS_SHADOW_CALL"
EXEC = "_AOS_SHADOW_EXEC"
ROLES = {
    "pr-assistant",
    "pr-coordinator",
    "pr-designer",
    "pr-director",
    "pr-implementer",
    "pr-merger",
    "pr-owner",
    "pr-protocol",
    "pr-report",
    "pr-reviewer",
    "pr-ruler",
    "pr-security-review",
    "pr-session-analyze",
    "pr-session-report",
    "pr-setup",
    "pr-setup-machine",
    "pr-skills-improve",
    "pr-work-on-issue",
}
OPS = {
    "activity": "start stop status recover read ack emit prune retire export summary",
    "board": "show sweep candidates offboard inbox ack open plan heartbeat report labels title close watch landing merge-turn main-red",
    "decisions": "ask reply status escalate close",
    "effects": "post posted prepare reconcile pending",
    "fleet": "pause resume hold release paused check",
    "message": "send inbox list ack show clear cancel status",
    "models": "pick explain approve avoid mark-failed catalog lint save-machine",
    "project": "setup sync status",
    "review": "classify status plan attest verdict verify",
    "runtime": "line harness t3 t3-worktrees thread session",
    "scheduler": "admit placement refer recover next",
    "seats": "init assign bind-pr reserve track guard inventory abandon retire end continue whoami show",
    "setup": "check",
    "events": "commit record landing confirm tag",
    "telemetry": "register health capabilities seat execution usage coverage activity lineage",
    "thread": "guard done start unpinned",
    "reports": "dir required new check has list digest last",
    "skills update": "plan run check render unrender adapter bootstrap preview merge",
}
LANDING = "show guard enqueue withdraw select ready claim activate stop confirm done renew".split()


def optional(fn):
    """Observation failures must never replace the operation's result or exception."""

    def attempt(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception:
            return None

    return attempt


def token(value):
    if isinstance(value, str) and 0 < len(value) <= 128:
        import hashlib

        return hashlib.sha256(value.encode()).hexdigest()[:16]


def number(value):
    if type(value) is int and 0 <= value < 2**63:
        return value


def revision(value):
    if isinstance(value, str) and re.fullmatch("[0-9a-f]{40}", value):
        return value


def inherited():
    value = os.environ.get(CALL, "")
    return value if re.fullmatch("[0-9a-f]{24}", value) else None


@optional
def send(record):
    """One nonblocking datagram, zero retries. Never open a sink for writing."""
    if getattr(LOCAL, "sending", False) or getattr(LOCAL, "locks", None):
        return
    LOCAL.sending = True
    try:
        directory = os.environ.get("AOS_CLI_SHADOW", "")
        if not os.path.isabs(directory) or os.name != "posix":
            return
        address = os.path.join(directory, "cli.sock")
        if len(os.fsencode(address)) >= 104:
            return
        info = os.lstat(directory)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            return
        raw = json.dumps(dict(schema=1, lost=getattr(LOCAL, "lost", 0), **record), separators=(",", ":")).encode()
        if len(raw) > MAX_BYTES:
            LOCAL.lost = getattr(LOCAL, "lost", 0) + 1
            return
        import socket

        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.setblocking(False)
            sock.sendto(raw, address)
        LOCAL.lost = 0
    except Exception:
        LOCAL.lost = getattr(LOCAL, "lost", 0) + 1
    finally:
        LOCAL.sending = False


@optional
def installed_version():
    # Read only a bounded header of the checkout's default lock. Never probe Git or fleet state.
    path = os.path.join(os.path.dirname(__file__), "../../../../.aos-pr-skills/config/pr-skills.lock")
    if os.name == "posix" and stat.S_ISREG(os.lstat(path).st_mode):
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            match = re.search(rb"^tag (v[0-9.]{1,30})$", os.read(fd, 1024), re.M)
            return match[1].decode() if match else None
        finally:
            os.close(fd)


@optional
def start(route, args, launcher=False):
    now = time.monotonic_ns()
    parent = inherited()
    # An interpreter shim can run several processes before starting the target.
    # Consume the launcher's marker once. Later children inherit only the parent ID.
    marker = os.environ.pop(EXEC, "").split(":")
    if not launcher and parent and len(marker) == 3 and marker[1] == route and marker[0] == parent:
        return parent, int(marker[2])
    ident = os.urandom(12).hex()
    os.environ[CALL] = ident
    if launcher:
        os.environ[EXEC] = f"{ident}:{route}:{now}"
    op = args[0] if args and args[0] in OPS.get(route, "").split() else None
    if route == "board" and len(args) > 1:
        choices = {
            "landing": LANDING,
            "merge-turn": ("take", "wait", "release", "show", "leave", "yield", "beat"),
            "main-red": ("set", "clear", "show"),
        }
        if args[1] in choices.get(op, ()):
            op += " " + args[1]
    import aos_runtime

    role = os.environ.get("AOS_SKILL", "")
    scope = None
    if route in ("message", "fleet", "board", "seats", "decisions", "review", "scheduler"):
        scope = next((name for name in ("fleet", "seat", "lane", "pr", "issue") if "--" + name in args[:16]), None)
    send(
        dict(
            kind="start",
            at_ns=time.time_ns(),
            id=ident,
            parent=parent,
            entry="launcher" if launcher else "direct",
            route=route,
            op=op,
            version=installed_version(),
            seat=token(os.environ.get("AOS_AGENT")),
            execution=token(os.environ.get("AOS_EXECUTION")),
            role=role if role in ROLES else None,
            scope=scope,
            harness=aos_runtime.harness(),
            machine_alias=token(os.environ.get("AOS_MACHINE_ALIAS")),
            exit=None,
        )
    )
    return ident, now


@optional
def finish(call, code):
    if call:
        ident, began = call
        send(
            dict(
                kind="end",
                id=ident,
                duration_ns=time.monotonic_ns() - began,
                exit=code if type(code) is int and 0 <= code <= 255 else None,
            )
        )


@contextmanager
def invocation(route):
    call = start(route, sys.argv[1:])
    try:
        yield
    except SystemExit as exc:
        finish(call, 0 if exc.code is None else exc.code)
        raise
    except BaseException:
        finish(call, None)
        raise
    else:
        finish(call, 0)


@optional
def acquired(name, began):
    if not getattr(LOCAL, "locks", None):
        LOCAL.locks = []
        LOCAL.pending = []
    now = time.monotonic_ns()
    LOCAL.locks.append((name, now, now - began, len(LOCAL.pending)))


@optional
def released():
    name, began, wait, offset = LOCAL.locks.pop()
    hold = time.monotonic_ns() - began
    for record in LOCAL.pending[offset:]:
        record["locks"][name] = dict(wait_ns=wait, hold_ns=hold)
    if not LOCAL.locks:
        pending, LOCAL.pending = LOCAL.pending, []
        for record in pending:
            send(record)


def change(source, **fields):
    """Stamp source order at commit, not at delivery. An outer lock can delay delivery."""
    record = dict(kind="change", source=source, order_ns=time.monotonic_ns(), id=inherited(), locks={}, **fields)
    if not getattr(LOCAL, "locks", None):
        send(record)
    elif len(LOCAL.pending) < MAX_PENDING:
        LOCAL.pending.append(record)
    else:
        LOCAL.lost = getattr(LOCAL, "lost", 0) + 1


@optional
def summary(data):
    counts = {
        key: len(data.get(key, {}))
        for key in ("seats", "requests", "assignments", "roots", "reviews", "decisions", "effects", "classifications")
    }
    landing = data.get("landing", {})
    lease = landing.get("lease") or {}
    phase = lease.get("phase")
    counts.update(
        queued=len(landing.get("queue", [])),
        revision=number(landing.get("revision")),
        phase=phase if phase in ("offered", "launching", "active", "stopping") else None,
        pr=number(lease.get("pr")),
        head=revision(lease.get("head")),
    )
    return counts


@optional
def written(stream):
    # Position of the already flushed state writer. No second encoding or observer file.
    return stream.tell()


@optional
def fleet(data, size, before):
    after = summary(data)
    change(
        "fleet",
        bytes=size,
        machine_id=token(data.get("machine")),
        fleet=token(data.get("fleet")),
        before=before,
        after=after,
        partial=True,
    )


@optional
def inbox(rows, details):
    if rows:
        change("inbox", rows=rows, bytes=details.get("bytes"), messages=details.get("messages", []), partial=True)


@optional
def message(details, mid, op, pair, body="", prior=None):
    details["bytes"] = details.get("bytes", 0) + len(body.encode())
    items = details.setdefault("messages", [])
    if len(items) < 8 and op in (
        "event",
        "control",
        "keyed",
        "cleared",
        "resumed",
        "cancelled",
        "released",
        "read",
        "ack",
    ):
        scope, target = pair
        if scope in ("seat", "lane", "fleet", "pr", "issue"):
            items.append(dict(id=number(mid), op=op, scope=scope, target=token(target), prior=number(prior)))


@optional
def board(path, text=None):
    name = path.name
    for source in ("state", "land", "landed"):
        if name.startswith(source + "-"):
            name = source
            break
    if name not in (
        "state",
        "land",
        "landed",
        "merge-turn.json",
        "merge-queue.json",
        "active-board",
        "main-red.json",
        "director-alive",
    ):
        return
    fields = dict(
        store=name,
        key=token(path.name),
        action="delete" if text is None else "replace",
        bytes=len(text) if text is not None else 0,  # Board writers emit ASCII JSON, IDs or ISO timestamps.
    )
    if text is not None and len(text) <= 8192:
        data = json.loads(text) if name != "director-alive" else None
        if isinstance(data, (list, dict)):
            fields.update(count=len(data))
        if name == "land":
            fields.update(done=number(data.get("done")))
        if name == "active-board":
            fields.update(board=number(data))
    change("board", **fields)


@optional
def board_issue(action, issue, body=""):
    if action in ("create", "close", "comment", "edit"):
        change(
            "forge",
            op=action,
            board=number(int(issue)),
            bytes=len(body.encode()) if len(body) <= 65536 else None,
            outcome="accepted",
        )


@optional
def landing(args):
    if args.op in LANDING:
        pr, head = getattr(args, "observed", None) or (args.pr, args.head)
        result = "MERGED" if args.op == "done" else getattr(args, "forge_state", None)
        change(
            "landing",
            op=args.op,
            pr=number(pr),
            head=revision(head),
            revision=revision(args.revision),
            outcome=result if result in ("OPEN", "MERGED", "CLOSED") else None,
        )


@optional
def review(pr, head, plan, reviewer, verdict, changed):
    if verdict in ("LGTM", "NON-BLOCKING", "BLOCKS"):
        change(
            "review",
            op="attest",
            pr=number(pr),
            head=revision(head),
            plan=token(plan),
            reviewer=token(reviewer),
            verdict=verdict,
            changed=bool(changed),
        )


@optional
def verified(kind, n, first, second, *rest):
    if kind == "landing":
        change("forge", op="merged", pr=number(int(n)), sha=revision(first), head=revision(second))
    elif kind == "tag":
        from aos_activity import ACTIONS

        head, related, lane = rest
        change(
            "forge",
            op="tag",
            target=number(int(n)),
            comment=number(int(second)),
            action=first if first in ACTIONS else None,
            head=revision(head),
            related_pr=number(int(related)) if re.fullmatch(r"[0-9]{1,19}", related) else None,
            target_lane=token(lane),
        )
