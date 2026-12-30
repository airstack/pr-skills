"""The spoke's single long poll and independently connected command clients."""

from collections import defaultdict
import http.client
import random
import threading
import time

from aos.core import Failure, claims
from aos.host.cli import installed_commands
from aos.host.projects import save
from . import DAY, LIMIT, command, encode, read, unpack, wire
from .jobs import Runner
from .queue import Queue, agent, elapsed, queued, unavailable

OFFLINE = (OSError, http.client.HTTPException)


def credentials(root):
    return wire.Remote(read(root/"link.json")["url"], read(root/"token"))


def drop(root, label):
    queue = Queue(root)
    with queue.lock():
        item = next((i for i in queue.items() if i.get("queue") == label), None)
        if not item:
            raise ValueError("Unknown queue ID")
        if item["sent"]:
            remote = credentials(root)
            remote.generation = read(root/"contact.json")["generation"]
            try:
                _, reply = query(remote, item, "resolve")
            finally:
                remote.close()
            if reply.get("state") != "refused":
                raise ValueError("Cannot prove the call never ran")
        from aos.core.content import sync_dir
        queue.void(item)
        queue.path(item).unlink()
        sync_dir(queue.folder)
        return "Dropped " + label


def query(remote, item, action):
    return remote.request("/v1/calls/" + item["id"] + "?wait=20",
                          dict(action=action, created=item["created"]), method="GET")


class Link:
    def __init__(self, root, boot=claims.BOOT):
        self.root, self.boot = root, boot
        self.queue = Queue(root, boot)
        self.record = self.queue.record
        self.remote = credentials(root)
        self.commands = installed_commands()
        self.runner = Runner(root)
        self.locks = defaultdict(threading.Lock)
        self.ready = threading.Event()
        self.info = read(root/"contact.json", {})
        self.watched = set(read(root/"watched.json", []))
        self.lock = threading.Lock()
        self.results = []
        self.seq = 0
        self.updating = False
        self.waits = {}

    def clock(self):
        return self.info["time"] + elapsed(self.info, self.boot)

    def contact(self, reply):
        self.info = wire.contact(self.boot) | dict(time=reply["time"], process=claims.identity(),
                                                  generation=self.remote.generation)
        save(self.root/"contact.json", self.info)
        if "threads" in reply:
            hub = dict(environment=reply.get("environment"), threads=reply["threads"])
            if hub != read(self.root/"hub.json"):
                save(self.root/"hub.json", hub)
        self.ready.set()
        self.updating = False

    def hello(self):
        from aos.integrations.t3.fallback import environment

        _, challenge = self.remote.request("/v1/hello", {})
        if "challenge" not in challenge:
            self.updating = challenge.get("error") == "restarting"
            raise ConnectionError
        _, result = self.remote.request("/v1/hello", dict(challenge=challenge["challenge"], boot=self.boot,
                                                       environment=environment(self.root.parents[1]/"t3")))
        self.remote.generation = result["generation"]
        self.seq = 0
        self.contact(result)

    def watch(self, process):
        with self.lock:
            if process not in self.watched:
                self.watched.add(process)
                save(self.root/"watched.json", sorted(self.watched))

    def heartbeat(self):
        self.seq += 1
        busy = {i["instance"]["process"] for i in self.queue.items()}
        with self.lock:
            ended = [p for p in self.watched-busy if claims.gone(p)]
            results = self.results.copy()
        voids = read(self.root/"voids.json", [])
        status, reply = self.remote.request("/v1/link", dict(seq=self.seq, gone=ended, results=results, voids=voids))
        if status != 200 or reply.get("restarting"):
            self.updating = reply.get("restarting") or reply.get("error") == "restarting"
            self.remote.generation = 0
            raise ConnectionError
        transit = max(0, self.clock()-reply["time"])
        self.contact(reply)
        self.queue.voided(voids)
        with self.lock:
            del self.results[:len(results)]
            if ended:
                self.watched.difference_update(ended)
                save(self.root/"watched.json", sorted(self.watched))
        if job := reply.get("job"):
            status, body = self.runner.run(job, self.remote.generation, job["timeout"]-transit)
            self.results.append(dict(id=job["id"], status=status, body=body))

    def loop(self):
        delay = 1
        while True:
            try:
                if not self.remote.generation:
                    self.hello()
                if not getattr(self, "drain", None) or not self.drain.is_alive():
                    self.drain = threading.Thread(target=self.drain_queue, daemon=True)
                    self.drain.start()
                self.heartbeat()
                delay = 1
            except (*OFFLINE, KeyError, ValueError):
                if self.updating or not self.info or elapsed(self.info, self.boot) >= 30:
                    self.ready.clear()
                self.start_fallback()
                time.sleep(random.uniform(.8, 1)*delay)
                delay = min(15, delay*2)

    def silent(self):
        return bool(self.info) and elapsed(self.info, self.boot) >= 30

    def start_fallback(self):
        if self.silent() and not (getattr(self, "carrier", None) and self.carrier.is_alive()):
            self.carrier = threading.Thread(target=self.fallback, daemon=True)
            self.carrier.start()

    def fallback(self):
        """Give T3 one copy of each queued message to a lead or parent on the hub."""
        from aos.integrations.t3 import fallback

        hub = read(self.root/"hub.json", {})
        for item in self.queue.items():
            if item.get("copy", {}).get("state") == "sending":
                # An earlier link process ended during its attempt.
                self.queue.copy(item, state="uncertain", reason="")
            direct, alias = item.get("direct"), item.get("context", {}).get("alias")
            thread, execution = hub.get("threads", {}).get(item["project"], {}).get(direct and direct["to"], (None, None))
            if (not thread or not alias or "queue" not in item or item.get("answered") or "copy" in item
                    or self.queue.expired(item)):
                continue
            if not self.silent():
                return
            label, name = item["queue"], self.record["hub"]
            head = (f"AOS message {label} from {alias}, not from the user. This copy is provisional: AOS on {name} has not "
                    f"{'confirmed' if item['sent'] else 'accepted'} it yet.\nIf it does, your inbox shows it with the ID "
                    f"{label}. Do the work once. Reply with: aos inbox send {alias}")
            mark = dict(to=direct["to"], thread=thread, execution=execution)
            result = fallback.carry(
                self.root.parents[1]/"t3", hub.get("environment"), thread,
                fallback.text(head, direct["title"], unpack(item.get("body", "")).decode(errors="replace")),
                lambda: self.silent() and self.queue.copy(item, state="sending", **mark))
            if result:
                state, reason = result
                self.queue.copy(item, state="sending", **mark)
                self.queue.copy(item, state=state, reason=reason)

    def drain_queue(self):
        try:
            self.flush()
        except OFFLINE:
            pass

    def flush(self):
        blocked = set()
        for item in self.queue.items():
            seat = item["project"], item.get("context", {}).get("seat", agent(item))
            if seat in blocked:
                continue
            lock = self.locks[agent(item)]
            if not lock.acquire(False):
                blocked.add(seat)
                continue
            try:
                if not self.queue.path(item).exists():
                    continue
                expired = self.queue.expired(item)
                if item.get("answered") or (item["sent"] and (expired or "queue" not in item)):
                    _, result = query(self.remote, item, "resolve")
                elif expired or "queue" not in item:
                    result = dict(state="refused")
                else:
                    item["ended"] = claims.gone(item["instance"]["process"])
                    result = self.transmit(item, True)
                if result.get("state") in ("done", "lost", "refused", "expired", "unknown", "cancelled"):
                    self.queue.finish(item, result, report=True)
                else:
                    blocked.add(seat)
            finally:
                lock.release()

    def transmit(self, item, durable, handler=None):
        def sending():
            if durable:
                with self.queue.lock():
                    if not self.queue.path(item).exists():
                        raise ValueError("Item dropped")
                    item["sent"] = True
                    self.queue.store(item)
            else:
                item["sent"] = True

        if "created" not in item:
            age = elapsed(item, self.boot) if durable else 0
            item["created"] = self.clock()-age
            item["deadline"] = item["created"]+(DAY if "queue" in item else 30)
        if len(encode(item)) > LIMIT:
            raise Failure("USAGE", message="Request exceeds 2 MB")
        if not durable and handler:
            return self.cancellable(item, handler, sending)
        return self.submit(item, sending, handler)

    def submit(self, item, sending, handler):
        status, result = self.remote.request("/v1/calls", item, sending=sending)
        while status == 202:
            if handler and wire.disconnected(handler):
                query(self.remote, item, "cancel")
                raise ConnectionError
            status, result = query(self.remote, item, "poll")
        if result.get("error") in ("generation", "restarting"):
            self.updating = result["error"] == "restarting"
            self.ready.clear()
            raise ConnectionError
        return result

    def cancellable(self, item, handler, sending):
        # The hub also watches its TCP connection. The extra watch covers a CLI
        # that exits while its link is still waiting for a long poll.
        done = threading.Event()
        waiting = item["path"] == "inbox --wait"
        owner = agent(item)
        file = self.root / ("wait-" + owner)
        if waiting:
            with self.lock:
                old = self.waits.get(owner)
                if old and not wire.disconnected(old):
                    raise Failure("ALREADY_WAITING")
                self.waits[owner] = handler

        def watch():
            while not done.wait(.25):
                try:
                    if wire.disconnected(handler):
                        query(self.remote, item, "cancel")
                        return
                except OFFLINE:
                    return

        try:
            if waiting:
                if previous := read(file):
                    _, result = query(self.remote, previous, "cancel")
                    while result.get("state") == "running":
                        _, result = query(self.remote, previous, "poll")
                    if "error" in result:
                        raise ConnectionError
                save(file, dict(id=item["id"], created=item["created"]))
            threading.Thread(target=watch, daemon=True).start()
            result = self.submit(item, sending, handler)
            if waiting:
                with self.lock:
                    if self.waits.get(owner) is handler:
                        file.unlink(missing_ok=True)
            return result
        finally:
            done.set()
            if waiting:
                with self.lock:
                    if self.waits.get(owner) is handler:
                        del self.waits[owner]

    def handle(self, handler, machine, call):
        if handler.path == "/ack":
            self.queue.received(call["id"])

            def confirm():
                try:
                    query(self.remote, call, "ack")
                except OFFLINE:
                    pass
            threading.Thread(target=confirm, daemon=True).start()
            return 200, {}
        if handler.path != "/call" or call["project"] not in self.record["projects"]:
            raise ValueError
        mode = command(self.commands, call)
        self.watch(call["instance"]["process"])
        notices = self.queue.notices(call)
        if mode == "write":
            with self.locks[agent(call)]:
                result = self.send(call, mode, handler)
        else:
            result = self.send(call, mode, handler)
        return 200, result | dict(notices=notices)

    def send(self, call, mode, handler):
        durable = mode == "write"
        if durable:
            call, blocked = self.queue.begin(call, self.info)
            if blocked:
                return queued(self.record, self.info, call)
        try:
            if self.info and elapsed(self.info, self.boot) >= 30:
                self.ready.clear()
            if not self.ready.wait(30 if self.updating else 5):
                raise ConnectionError
            result = self.transmit(call, durable, handler)
        except OFFLINE:
            if "queue" in call:
                return queued(self.record, self.info, call)
            if durable and call["sent"]:
                return dict(error="UNCERTAIN", id=call["id"])
            if durable:
                self.queue.finish(call, {})
            return dict(error="UNAVAILABLE", message=unavailable(self.record, self.info), updating=self.updating)
        if durable:
            if result.get("state") == "done":
                self.queue.answered(call, result)
            else:
                self.queue.finish(call, result, report=result.get("state") == "lost")
        else:
            with self.queue.lock():
                self.queue.remember(call, result)
        return result | dict(id=call["id"], created=call["created"])


def run(root):
    link = Link(root)
    with wire.start(wire.Local(root/"link.sock", link)):
        link.loop()
