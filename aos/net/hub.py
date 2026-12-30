"""Hub service. Only its workers open projects."""

import hmac
import os
import sqlite3
import subprocess
import sys
import threading
import time

import aos
from aos.core import claims, machines, uid
from aos.host import projects
from aos.host.cli import installed_commands
from . import SERIES, VERSION, command, encode, read, wire
from .manage import GH_SETTINGS, locked
from .jobs import Jobs
from .ledger import Ledger, key


def identity_field(value):
    return isinstance(value, str) and value.isascii() and 1 <= len(value) <= 128


class Hub:
    def __init__(self, root):
        self.root = root
        self.ledger = Ledger(root)
        self.commands = None
        self.jobs = Jobs()
        self.challenges = {}
        self.nonces = {}
        self.nonce_lock = threading.Lock()
        self.refresh_sources()
        self.stopping = threading.Event()
        self.lock = threading.RLock()
        self.workers = {}
        self.sequence = read(root/"sequence.json", {})
        self.settings = dict(port=7317, commands=8, waits=32) | read(root / "settings.json", {})
        self.sweep()

    def refresh_sources(self):
        allowed = [str(ident) for ident, m in machines.records(self.root).items() if m and m["projects"]]
        self.sources = {source for ident in allowed if (source := read(self.root/ident, {}).get("source"))}
        return bool(allowed)

    def sweep(self):
        try:
            self.ledger.sweep()
        except sqlite3.Error as exc:
            print(f"aos serve ledger sweep failed · {exc}", file=sys.stderr, flush=True)

    def authenticate(self, handler, size, body=None):
        headers = handler.headers
        machine = machines.records(self.root).get(headers["Machine"])
        if not machine or not machine["projects"]:
            raise ValueError
        source = wire.address(handler.client_address[0])
        auth = read(self.root / machine["id"])
        if auth.get("source", source) != source or ("source" not in auth and handler.path != "/v1/hello"):
            raise ValueError
        secret = auth["secret"]
        nonce = headers["Nonce"]
        if not nonce or len(nonce) != 32 or headers["Protocol"] != str(wire.PROTOCOL) or headers["Series"] != SERIES:
            raise ValueError
        def expected(body):
            return wire.sign(secret, body, handler.command, handler.path, headers["Generation"], nonce,
                             SERIES, wire.PROTOCOL, headers["Version"])

        if proof := headers["Proof"]:
            if not hmac.compare_digest(proof, wire.sign(secret, b"", nonce, size, headers["Signature"],
                                                        headers["Receipts"], headers["Ended"])):
                raise ValueError
        elif not hmac.compare_digest(expected(body), headers["Signature"] or ""):
            raise ValueError
        # Call IDs, generations and sequence numbers stop a replay after a restart. Memory is enough here.
        with self.nonce_lock:
            if nonce in self.nonces:
                raise ValueError("Replay")
            self.nonces[nonce] = None
            if len(self.nonces) > 100_000:
                del self.nonces[next(iter(self.nonces))]
        return machine | dict(source=source, secret=secret), expected

    def handle(self, handler, signed, data):
        path = handler.path
        if handler.command != ("GET" if path.startswith("/v1/calls/") else "POST"):
            raise ValueError
        if not signed:
            if path != "/v1/jobs" or handler.command != "POST":
                raise ValueError
            machine = machines.records(self.root).get(data["machine"])
            last = machine and machine.get("contact")
            if not last or not machine["projects"] or last["boot"] != claims.BOOT or time.monotonic()-last["mono"] >= 30:
                return 503, dict(error="unreachable")
            return self.jobs.submit(machine, data)
        with self.lock, locked(self.root):
            machine = machines.read(self.root, signed["id"])
            file = self.root / machine["id"]
            auth = read(file)
            if (not machine["projects"] or signed["secret"] != auth["secret"]
                    or signed["source"] != auth.get("source", signed["source"])):
                raise ValueError
            if self.stopping.is_set():
                return 503, dict(error="restarting")
            if path == "/v1/hello":
                return self.hello(machine, data, file, auth, signed["source"])
            if not machine["generation"] or int(handler.headers["Generation"]) != machine["generation"]:
                return 409, dict(error="generation")
            if handler.headers["Proof"] and (ids := handler.headers["Receipts"]):
                self.ledger.confirm([key(machine["id"], ident) for ident in ids.split(",")])
            if path == "/v1/link":
                seq = data["seq"]
                if type(seq) != int or seq <= self.sequence.get(machine["id"], 0):
                    raise ValueError
                gone = data["gone"]
                if not isinstance(gone, list) or len(gone) > 512 or any(
                        not identity_field(p) for p in gone):
                    raise ValueError("Invalid process list")
                self.jobs.receive(machine, data["results"], seq)
                self.sequence[machine["id"]] = seq
                projects.save(self.root/"sequence.json", self.sequence)
                machine["contact"] = machines.contact()
                recent = filter(identity_field, machine["gone"][-2048:] + gone)
                machine["gone"] = list(dict.fromkeys(recent))[-2048:]
                machines.write(self.root, machine["id"], **machine)
            elif path == "/v1/results":
                self.jobs.receive(machine, data["results"])
                return 200, {}
            elif path == "/v1/calls":
                if data["project"] not in machine["projects"]:
                    raise ValueError
                if not self.commands:
                    self.commands = installed_commands()
                mode = command(self.commands, data)
                if handler.headers["Proof"] and handler.headers["Ended"] == "1":
                    data["ended"] = True
                ident = key(machine["id"], data["id"])
                state = self.ledger.reserve(machine["id"], data, mode, self.settings)
                if state == "unknown":
                    return 200, dict(state=state)
                if state == "reserved" and ident not in self.workers:
                    self.launch(machine, data, ident)
            elif path.startswith("/v1/calls/"):
                ident = key(machine["id"], path.split("?")[0].removeprefix("/v1/calls/"))
                action = data.get("action", "poll")
                if action not in ("ack", "cancel", "poll", "resolve"):
                    raise ValueError
                result = self.ledger.status(ident, created=data["created"], action=action)
                if action != "poll" or result["state"] not in ("running", "reserved"):
                    return 200, result
            else:
                raise ValueError
        if path == "/v1/link":
            job = self.jobs.poll(machine, seq, self.stopping)
            current = machines.read(self.root, machine["id"])
            if current["generation"] != machine["generation"] or not current["projects"]:
                return 409, dict(error="generation")
            return 200, dict(job=job, time=time.time(), generation=machine["generation"],
                             restarting=self.stopping.is_set())
        return self.answer(handler, ident)

    def hello(self, machine, data, file, auth, source):
        if data.get("project") and data["project"] not in machine["projects"]:
            return 403, dict(error="Project not allowed")
        ident = machine["id"]
        common = dict(version=VERSION, id=ident, name=machine["name"], hub=auth["hub"], time=time.time())
        if not data.get("challenge"):
            challenge = uid()
            self.challenges[ident] = challenge, time.monotonic()+10, source
            return 200, common | dict(challenge=challenge)
        challenge, end, peer = self.challenges[ident]
        if challenge != data["challenge"] or time.monotonic() > end or source != peer:
            raise ValueError
        environment = data.get("environment")
        if not identity_field(data["boot"]) or (environment is not None and not identity_field(environment)):
            raise ValueError("Invalid machine identity")
        del self.challenges[ident]
        projects.save(file, auth | dict(source=source))
        self.sources.add(source)
        if machine["boot"] != data["boot"]:
            machine["gone"] = []
        machine.update(generation=machine["generation"]+1, boot=data["boot"], contact=machines.contact(),
                       environment=environment)
        machines.write(self.root, machine["id"], **machine)
        self.jobs.receive(machine, [], 0)
        self.sequence[ident] = 0
        projects.save(self.root/"sequence.json", self.sequence)
        return 200, common | dict(generation=machine["generation"])

    def launch(self, machine, call, ident):
        checkout = read(self.root / "projects.json")[call["project"]]
        env = {k: os.environ[k] for k in ("HOME", "PATH", "GH_TOKEN", "GITHUB_TOKEN", *GH_SETTINGS)
               if k in os.environ}
        env.update(AIRSTACK_AOS_HOME=str(self.root.parents[1]), PYTHONPATH=str(aos.LIB))
        payload = encode(dict(machine=dict(id=machine["id"], name=machine["name"]), call=call))
        process = subprocess.Popen([sys.executable, "-BP", "-m", "aos.net.worker"], cwd=checkout, env=env,
                                   start_new_session=True, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                   pass_fds=aos.release_fds())
        done = self.workers[ident] = threading.Event()

        def reap():
            try:
                process.communicate(payload)
            finally:
                done.set()
                with self.lock:
                    self.workers.pop(ident, None)

        threading.Thread(target=reap, daemon=True).start()

    def answer(self, handler, ident):
        end = time.monotonic()+19.9
        while True:
            result = self.ledger.status(ident)
            if result["state"] not in ("reserved", "running"):
                return 200, result
            if wire.disconnected(handler):
                self.ledger.status(ident, action="cancel")
                return 202, result
            if self.stopping.is_set():
                return 202, result | dict(restarting=True)
            if time.monotonic() >= end:
                return 202, result
            done = self.workers.get(ident)
            if (result["state"] == "reserved" and (not done or done.is_set())
                    or handler.command == "POST" and "timeout" in result):
                return 202, result
            # A worker signals completion. Keep checking the socket without
            # taking the ledger write lock on every tick of a long poll.
            inspect = min(end, time.monotonic() + (5 if handler.command == "GET" else .25))
            while time.monotonic() < inspect:
                if (done or self.stopping).wait(min(.25, inspect-time.monotonic())):
                    break
                if self.stopping.is_set() or wire.disconnected(handler):
                    break
                if not done and (self.ledger.results / ident).exists():
                    break

    def restart(self):
        with self.lock:
            self.stopping.set()
        with self.jobs.changed:
            self.jobs.changed.notify_all()
        for row in self.ledger.active():
            if row["mode"] == "wait":
                self.ledger.status(row["id"], action="cancel")


def tailscale():
    result = subprocess.check_output(["tailscale", "ip", "-4"], timeout=3, text=True, stderr=subprocess.DEVNULL)
    return wire.address(result.splitlines()[0])


def listen(hub, tcp, host):
    address = hub.root/"address.json"
    error = hub.root/"bind-error.json"
    target = problem = None
    if hub.refresh_sources():
        try:
            target = wire.address(host())
        except (ValueError, OSError, subprocess.SubprocessError, IndexError) as exc:
            problem = str(exc) or "No Tailscale address"
    if tcp and tcp.server_address[0] != target:
        address.unlink(missing_ok=True)
        tcp.shutdown()
        tcp.server_close()
        tcp = None
    if target and not tcp:
        try:
            tcp = wire.start(wire.TCP(target, hub.settings["port"], hub))
            projects.save(address, tcp.server_address)
        except OSError as exc:
            problem = str(exc)
    if problem:
        address.unlink(missing_ok=True)
        if read(error) != problem:
            projects.save(error, problem)
    else:
        error.unlink(missing_ok=True)
    return tcp


def run(root, host=tailscale):
    for name in ("address.json", "bind-error.json"):
        (root/name).unlink(missing_ok=True)
    hub = Hub(root)
    machines.write_server(root)
    local = wire.start(wire.Local(root / "serve.sock", hub))
    tcp = None
    update = False
    try:
        while not hub.stopping.is_set():
            tcp = listen(hub, tcp, host)
            hub.sweep()
            if aos.VERSION:
                from aos.host.installation import selected
                if selected(SERIES) != VERSION:
                    hub.restart()
                    update = True
                    break
            hub.stopping.wait(10)
    finally:
        for server in (local, tcp):
            if server:
                server.shutdown()
                server.server_close()
        (root/"address.json").unlink(missing_ok=True)
    if update:
        launcher = str(root/"aos")
        os.execv(launcher, [launcher, "serve", "run"])
