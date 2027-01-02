"""Durable spoke intents. Serialize allocation and changes across CLI and link processes."""

from contextlib import contextmanager
import fcntl
import time

from aos.core import Failure, claims
from aos.core.content import sync_dir
from aos.host.projects import save
from . import DAY, QUEUE, encode, read, utc
from .ledger import digest, write_window


def agent(call):
    return digest([call["project"], call["instance"]])


def agents(call):
    yield agent(call)
    if not call["instance"].get("child"):
        yield agent(call | dict(instance=call["instance"] | dict(child=True)))


def order_keys(item):
    keys = set(agents(item))
    if seat := item.get("seat") or item.get("context", {}).get("seat"):
        keys.add((item["project"], seat))
    return keys


def retain(records, limit):
    size = 0
    kept = {}
    for ident, entry in reversed(records.items()):
        size += len(encode(entry))
        if size > limit or len(kept) == 4096:
            break
        kept[ident] = entry
    return dict(reversed(kept.items()))


def elapsed(info, boot=claims.BOOT):
    return time.monotonic()-info["mono"] if info["boot"] == boot else time.time()-info["wall"]


def unavailable(record, info):
    since = " since " + utc(info["wall"]) if info else ""
    return (f"{record['hub']} unreachable{since}. Local work, commits and git push still work.\n"
            "Do not claim, approve or merge until it returns.")


def queued(record, info, item):
    label = item["queue"]
    line = (f"Not confirmed. Saved as {label}. It arrives at most once." if item["sent"] else
            f"Not delivered. Saved as {label}. It is sent when {record['hub']} answers again.")
    if "copy" in item and item["copy"]["state"] != "not delivered":
        line = f"Saved as {label}. {copied(item)}"
    return dict(code="QUEUED", exit=0, queue=label, message=line+"\n"+unavailable(record, info))


def copied(item):
    """What T3 did with a queued item, for its writer."""
    copy = item["copy"]
    if copy["state"] == "sent":
        return "T3 carried a copy · it stays in the queue"
    if copy["state"] != "not delivered":
        return "T3 may have carried a copy · AOS does not try T3 again · it stays in the queue"
    said = "not confirmed" if item["sent"] else "not delivered"
    return f"{said} · T3: {copy['reason']} · AOS does not try T3 again · it stays in the queue"


class Queue:
    def __init__(self, root, boot=claims.BOOT):
        self.root, self.boot = root, boot
        self.record = read(root/"link.json")
        self.folder = root/"pending"
        self.folder.mkdir(exist_ok=True, mode=0o700)

    @contextmanager
    def lock(self):
        with (self.root/"queue.lock").open("a") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            yield

    def items(self):
        return [item for file in sorted(self.folder.glob("*.json")) if (item := read(file))]

    def path(self, item):
        return self.folder / f"{item['number']:016d}.json"

    def store(self, item):
        # The T3 fallback works beside the sender of the queue. Its mark must survive an older view of the item.
        if (saved := read(self.path(item))) and "copy" in saved:
            item["copy"] = saved["copy"]
        save(self.path(item), item)

    def copy(self, item, **mark):
        """Mark what T3 did with an item. Return whether this is the first mark, or a change of it."""
        with self.lock():
            saved = read(self.path(item))
            if not saved or saved.get("answered") or ("copy" in saved) == (mark["state"] == "sending"):
                return False
            saved["copy"] = saved.get("copy", {}) | mark
            save(self.path(item), saved)
            return True

    def void(self, item):
        """Before an item goes without delivery: keep a report for the recipient of a copy. Call it under the lock."""
        copy = (read(self.path(item)) or {}).get("copy")
        if copy and copy["state"] != "not delivered":
            path = self.root/"voids.json"
            save(path, read(path, []) + [dict(project=item["project"], label=item["queue"], to=copy["to"])])

    def voided(self, reported):
        if reported:
            with self.lock():
                path = self.root/"voids.json"
                save(path, [v for v in read(path, []) if v not in reported])

    def remember(self, call, result):
        if context := result.get("context"):
            path = self.root/"contexts.json"
            contexts = read(path, {})
            previous = contexts.get(agent(call))
            if (not previous or any(context[k] != previous[k] for k in ("uuid", "epoch"))
                    or context["seq"] >= previous["seq"]):
                contexts.pop(agent(call), None)
                contexts[agent(call)] = context
                save(path, retain(contexts, 4 << 20))

    def begin(self, call, info):
        with self.lock():
            contexts = read(self.root/"contexts.json", {})
            context = next((contexts[k] for k in agents(call) if k in contexts), None)
            pending = [item for item in self.items() if not item.get("answered")]
            keys = order_keys(call | dict(context=context or {}))
            can_queue = context and call["path"] in QUEUE and call.get("queueable")
            blocked = False
            for item in pending:
                if keys.intersection(order_keys(item)):
                    blocked = True
                    if not can_queue:
                        raise Failure("UNAVAILABLE", message="Waiting for the previous write. See aos link status.")
                    if all(item.get(k) == call.get(k) for k in ("words", "body")) and "queue" in item:
                        return item, True
            counter = self.root/"sequence.json"
            number = read(counter, 0)+1
            save(counter, number)
            item = dict(call, number=number, sent=False, boot=self.boot, mono=time.monotonic(), wall=time.time())
            if context:
                item["seat"] = context["seat"]
            if info:
                item["created"] = info["time"] + elapsed(info, self.boot)
                item["deadline"] = item["created"] + (DAY if can_queue else write_window(call))
            if can_queue:
                item.update(context=context, queue=f"{self.record['name']}-q{number}")
                if len(pending) >= 200 or sum(self.path(i).stat().st_size for i in pending)+len(encode(item)) > 20 << 20:
                    raise Failure("STATE_FULL", message="Link queue full")
            if len(encode(item)) > (2 << 20)-128:
                raise Failure("USAGE", message="Request exceeds 2 MB")
            self.store(item)
            return item, blocked

    def answered(self, item, result):
        # A link crash between reading the response and writing to the CLI
        # must leave the original ID available for a status query.
        with self.lock():
            self.remember(item, result)
            if result["exit"]:
                self.void(item)
            item["answered"] = True
            self.store(item)

    def receipts(self):
        return list(read(self.root/"receipts.json", {}))[:512]

    def confirmed(self, ids):
        if ids:
            with self.lock():
                path = self.root/"receipts.json"
                pending = read(path, {})
                for ident in ids:
                    pending.pop(ident, None)
                save(path, pending)

    def received(self, ident):
        with self.lock():
            path = self.root/"receipts.json"
            now = time.time()
            pending = {k: t for k, t in read(path, {}).items() if now-t < DAY}
            pending[ident] = now
            save(path, pending)
            for item in self.items():
                if item["id"] == ident and item.get("answered"):
                    self.path(item).unlink()
                    sync_dir(self.folder)
                    break

    def finish(self, item, result, *, report=False):
        with self.lock():
            self.remember(item, result)
            if not item.get("answered") and (result.get("state") == "refused" or result.get("error") == "REJECTED"
                                             or result.get("state") == "done" and result["exit"]):
                self.void(item)
            if report and self.path(item).exists():
                path = self.root/"results.json"
                history = read(path, {})
                label = item.get("queue", item["id"])
                state = result["state"]
                if state == "lost":
                    state = "UNCERTAIN"
                elif state == "done" and result["exit"] and "queue" in item:
                    state = "partly sent" if result.get("partial") else "refused"
                history[label] = result | dict(agent=agent(item), state=state, notify=bool(result.get("exit", 1)),
                                               saved=time.time())
                save(path, retain(history, 20 << 20))
            self.path(item).unlink(missing_ok=True)
            sync_dir(self.folder)

    def notices(self, call):
        with self.lock():
            path = self.root/"results.json"
            history = read(path, {})
            lines = []
            now = time.time()
            expired = [label for label, row in history.items()
                       if now-row.get("saved", 0) > (7 if row.get("notify") else 1)*DAY]
            for label in expired:
                del history[label]
            for label, result in history.items():
                if result.get("notify") and result["agent"] in agents(call):
                    lines.append(f"{label} · {result['state']} · see aos link status")
                    result["notify"] = False
                    result["saved"] = now
            if lines or expired:
                save(path, history)
            for item in self.items():
                copy = item.get("copy")
                if copy and copy["state"] in ("not delivered", "uncertain") and not copy.get("told") and agent(item) == agent(call):
                    lines.append(f"{item['queue']} · {copied(item)}")
                    save(self.path(item), item | dict(copy=copy | dict(told=True)))
            return lines

    def expired(self, item):
        age = elapsed(item, self.boot)
        return age < 0 or age >= DAY
