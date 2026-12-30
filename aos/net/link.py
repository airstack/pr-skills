"""The spoke's single long poll and independently connected command clients."""

from collections import defaultdict
import http.client
import random
import threading
import time

from aos.core import Failure, claims
from aos.host.cli import installed_commands
from aos.host.projects import save
from . import DAY, LIMIT, command, encode, read, wire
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
            _, reply = query(remote, item, "resolve")
            if reply["state"] != "refused":
                raise ValueError("Cannot prove the call never ran")
        queue.path(item).unlink()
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

    def clock(self):
        return self.info["time"] + elapsed(self.info, self.boot)

    def contact(self, reply):
        self.info = wire.contact(self.boot) | dict(time=reply["time"], process=claims.identity(),
                                                  generation=self.remote.generation)
        save(self.root/"contact.json", self.info)
        self.ready.set()
        self.updating = False

    def hello(self):
        from aos.integrations.t3.health import environment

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
        status, reply = self.remote.request("/v1/link", dict(seq=self.seq, gone=ended, results=results))
        if status != 200 or reply.get("restarting"):
            self.updating = reply.get("restarting") or reply.get("error") == "restarting"
            self.remote.generation = 0
            raise ConnectionError
        self.contact(reply)
        with self.lock:
            del self.results[:len(results)]
            if ended:
                self.watched.difference_update(ended)
                save(self.root/"watched.json", sorted(self.watched))
        if job := reply.get("job"):
            status, body = self.runner.run(job, self.remote.generation, job["timeout"]-(self.clock()-reply["time"]))
            self.results.append(dict(id=job["id"], status=status, body=body))

    def loop(self):
        delay = 1
        while True:
            try:
                if not self.remote.generation:
                    self.hello()
                self.flush()
                self.heartbeat()
                delay = 1
            except (*OFFLINE, KeyError, ValueError):
                if self.updating or not self.info or elapsed(self.info, self.boot) >= 30:
                    self.ready.clear()
                time.sleep(random.uniform(.8, 1)*delay)
                delay = min(15, delay*2)

    def flush(self):
        for item in self.queue.items():
            lock = self.locks[agent(item)]
            if not lock.acquire(False):
                continue
            try:
                if not self.queue.path(item).exists():
                    continue
                expired = self.queue.expired(item)
                if item["sent"] and (expired or "queue" not in item):
                    _, result = query(self.remote, item, "resolve")
                elif expired or "queue" not in item:
                    result = dict(state="refused")
                else:
                    result = self.transmit(item, True)
                if result.get("state") in ("done", "lost", "refused", "expired", "unknown", "cancelled"):
                    self.queue.finish(item, result, report=True)
                else:
                    break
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

    def handle(self, handler, machine, call):
        if handler.path == "/ack":
            query(self.remote, call, "ack")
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
            return dict(error="UNAVAILABLE", message=unavailable(self.record, self.info))
        if durable:
            self.queue.finish(call, result, report=result.get("state") == "lost")
        else:
            with self.queue.lock():
                self.queue.remember(call, result)
        return result | dict(id=call["id"], created=call["created"])


def run(root):
    link = Link(root)
    with wire.start(wire.Local(root/"link.sock", link)):
        link.loop()
