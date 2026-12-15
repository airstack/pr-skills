"""Installed interfaces for scoped inboxes and protected controls."""

import argparse
import json
from pathlib import Path

import aos_inbox
import aos_mail_store
from aos_state import Refused

ACTIONS = ("commit", "push", "ready", "merge")


class Once(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest, None) is not None:
            parser.error(f"repeated {option_string}")
        setattr(namespace, self.dest, self.const if self.nargs == 0 else values)


def positive(value):
    n = int(value)
    if not 0 < n < 2**63:
        raise argparse.ArgumentTypeError("expected positive integer")
    return n


def selector(p, tree=False):
    g = p.add_mutually_exclusive_group(required=True)
    if tree:
        g.add_argument("--tree", action="store_true")
    g.add_argument("--fleet", action=Once, nargs=0, const="*")
    for k in ("pr", "issue", "lane", "seat"):
        g.add_argument("--" + k, type=positive if k in ("pr", "issue") else str, action=Once)


def target(a):
    for k in ("fleet", "pr", "issue", "lane", "seat"):
        if (v := getattr(a, k, None)) is not None:
            return k, str(v)
    return None


def content(p):
    p.add_argument("body", nargs="?")
    p.add_argument("--body-file", type=Path)


def body(a):
    if (a.body is None) == (a.body_file is None):
        raise ValueError("supply text or --body-file")
    if a.body_file:
        with a.body_file.open("rb") as stream:
            return stream.read(16385).decode()
    return a.body


def parse(fleet):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add(name):
        p = sub.add_parser(name, allow_abbrev=False)
        p.add_argument("--json", action="store_true")
        return p

    if fleet:
        for name in ("pause", "resume", "hold", "release"):
            p = add(name)
            selector(p)
            if name in ("hold", "release"):
                p.add_argument("--action", choices=ACTIONS, required=True, action=Once)
            if name in ("pause", "hold"):
                content(p)
            else:
                p.add_argument("--id", type=positive, required=True, action=Once)
                if name == "resume":
                    p.add_argument("--owner-confirmed", action="store_true")
        add("paused").add_argument(
            "--sources", action="store_true", help="show legacy flag and fleet pause ID (bound director only)"
        )
        p = add("check")
        p.add_argument("--pr", type=positive, action=Once)
        p.add_argument("--issue", type=positive, action="append", default=[])
        p.add_argument("--action", choices=ACTIONS, action="append", default=[])
    else:
        p = add("send")
        selector(p)
        content(p)
        p.add_argument("--key", action=Once)
        p.add_argument("--replace", type=positive, action=Once)
        p.add_argument("--reply-to", type=positive)
        p.add_argument("--notify-ack", action="store_true")
        p = add("inbox")
        p.add_argument("--seat")
        p.add_argument("--all", action="store_true")
        p.add_argument("--after", type=positive, nargs=2)
        p = add("list")
        selector(p, True)
        p.add_argument("--after", type=positive, default=0)
        p = add("ack")
        p.add_argument("ids", nargs="+", type=positive)
        for name in ("show", "clear", "cancel"):
            add(name).add_argument("id", type=positive)
        p = add("status")
        g = p.add_mutually_exclusive_group(required=True)
        g.add_argument("id", nargs="?", type=positive)
        g.add_argument("--children", action="store_true")
        p.add_argument("--pending", action="store_true")
    return parser.parse_args()


def dispatch(a):
    pair = target(a)
    if a.cmd == "paused":
        # The scheduled switch has no binding. Reveal only the fleet-wide stop bit.
        from aos_binding import legacy_paused, resolve

        with aos_mail_store.locked() as data, aos_mail_store.database(data) as db:
            if a.sources:
                seat, _ = resolve(data, write=True)
                if seat["skill"] != "pr-director":
                    raise Refused("pause sources require the director")
            row = (
                None
                if db is None
                else db.execute("SELECT id FROM live WHERE op='control' AND slot='pause' AND scope='fleet'").fetchone()
            )
            legacy = legacy_paused()
            result = dict(paused=legacy or row is not None)
            if a.sources:
                result.update(legacy=legacy, fleet=row["id"] if row is not None else None)
            return result
    if a.cmd == "check":
        aos_mail_store.check(a.action, pr=a.pr, issues=a.issue)
        return {}
    if a.cmd == "send":
        text = body(a)
        return aos_inbox.operate(
            lambda b: b.publish(pair, a.key or "", text, a.replace, a.notify_ack, reply=a.reply_to), create=True
        )
    if a.cmd in ("pause", "resume", "hold", "release"):
        key = "pause" if a.cmd in ("pause", "resume") else "hold." + a.action
        if a.cmd in ("pause", "hold"):
            text = body(a)
            return aos_inbox.operate(lambda b: b.publish(pair, key, text, control=True), create=True)
        verb = "released" if a.cmd == "release" else "resumed"
        return aos_inbox.operate(lambda b: b.remove(a.id, verb, pair, key, getattr(a, "owner_confirmed", False)))
    if a.cmd == "list":
        return aos_inbox.operate(lambda b: b.listing(pair, a.after))
    if a.cmd == "inbox":
        return aos_inbox.operate(lambda b: b.inbox(a.seat, a.all, tuple(a.after) if a.after else None))
    if a.cmd == "ack":
        return aos_inbox.operate(lambda b: b.ack(a.ids))
    if a.cmd == "status":
        return aos_inbox.operate(lambda b: b.children(a.pending) if a.children else b.summary(a.id))
    if a.cmd == "show":
        return aos_inbox.operate(lambda b: dict(items=[dict(b.find(a.id))]))
    return aos_inbox.operate(lambda b: b.remove(a.id, "cleared" if a.cmd == "clear" else "cancelled"))


def render(result):
    if "paused" in result:
        line = "PAUSED|yes" if result["paused"] else "PAUSED|no"
        if "legacy" in result:
            line += f"|legacy={'yes' if result['legacy'] else 'no'}|fleet={result['fleet'] or '-'}"
        print(line)
    if "event" in result:
        print(f"{result['event']}|{result['id']}")
        for seat in result["verify"] + result["pending"]:
            kind = "VERIFY" if seat["route"] == "unique" else "PENDING"
            receipts = "|status=" + ",".join(map(str, seat["receipts"])) if seat.get("receipts") else ""
            print(f"{kind}|{seat['seat']}|{seat['execution'] or '-'}{receipts}")
    for m in result.get("items", []):
        kind = m["op"].upper() if m["op"] in aos_inbox.REMOVED else m["scope"].upper()
        print(
            f"{kind}|{m['id']}|{m['target']}|{m['slot'] or '-'}|from={m['sender']}"
            + (f"|scope={m['scope']}" if m["op"] in aos_inbox.REMOVED else "")
            + (f"|prior={m['prior']}" if m["prior"] else "")
        )
        for line in m["body"].splitlines():
            print("  " + line)
    if "more" in result:
        more = result["more"]
        print("MORE|--after " + (" ".join(map(str, more)) if isinstance(more, tuple) else str(more)))
    if "status" in result:
        print(
            f"STATUS|{result['id']}|{result['status']}|{int(result['age'])}s|"
            + "|".join(f"{k}={v}" for k, v in result["counts"].items())
        )
        for r in result["recipients"]:
            if r["status"] in ("pending", "read") and result["status"] == "current":
                print(f"{r['status']}|{r['seat']}|{r['execution'] or '-'}")
    for r in result.get("children", []):
        print(f"{r['seat']}|pending={r['pending']}|{int(r['age'])}s")


def main(fleet=False):
    try:
        a = parse(fleet)
        result = dispatch(a)
        if a.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            render(result)
        return 0
    except Refused as exc:
        print("REFUSED|" + str(exc))
        return 1
    except (ValueError, OSError, KeyError, TypeError, TimeoutError) as exc:
        print("INSTRUMENT|" + str(exc))
        return 2
