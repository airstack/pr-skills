"""Hub service. Only its workers open projects."""

import hmac
import os
import subprocess
import sys
import threading
import time

import aos
from aos.core import claims, machines, uid
from aos.host import projects
from aos.host.cli import installed_commands
from . import SERIES, VERSION, command, encode, read, wire
from .manage import locked
from .jobs import Jobs
from .ledger import Ledger, key


class Hub:
    def __init__(self, root):
        self.root = root
        self.ledger = Ledger(root)
        self.commands = None
        self.jobs = Jobs()
        self.challenges = {}
        self.nonces = {}
        self.stopping = threading.Event()
        self.lock = threading.RLock()
        self.workers = {}
        self.sequence = read(root/"sequence.json", {})
        self.settings = dict(port=7317, commands=8, waits=32) | read(root / "settings.json", {})
        self.ledger.sweep()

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
        with self.lock:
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
                self.jobs.receive(machine, data["results"], seq)
                self.sequence[machine["id"]] = seq
                projects.save(self.root/"sequence.json", self.sequence)
                machine["contact"] = machines.contact()
                machine["gone"] = list(dict.fromkeys(machine["gone"] + data["gone"]))[-8192:]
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
        del self.challenges[ident]
        projects.save(file, auth | dict(source=source))
        if machine["boot"] != data["boot"]:
            machine["gone"] = []
        machine.update(generation=machine["generation"]+1, boot=data["boot"], contact=machines.contact(),
                       environment=data.get("environment"))
        machines.write(self.root, machine["id"], **machine)
        self.jobs.receive(machine, [], 0)
        self.sequence[ident] = 0
        projects.save(self.root/"sequence.json", self.sequence)
        return 200, common | dict(generation=machine["generation"])

    def launch(self, machine, call, ident):
        checkout = read(self.root / "projects.json")[call["project"]]
        env = {k: os.environ[k] for k in ("HOME", "PATH", "GH_TOKEN", "GITHUB_TOKEN", "GH_CONFIG_DIR", "GH_HOST")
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
            (done or self.stopping).wait(.25)

    def restart(self):
        self.stopping.set()
        with self.jobs.changed:
            self.jobs.changed.notify_all()
        for row in self.ledger.active():
            if row["mode"] == "wait":
                self.ledger.status(row["id"], action="cancel")


def tailscale():
    result = subprocess.check_output(["tailscale", "ip", "-4"], timeout=3, text=True, stderr=subprocess.DEVNULL)
    return wire.address(result.splitlines()[0])


def run(root, host=tailscale):
    hub = Hub(root)
    machines.write_server(root)
    local = wire.start(wire.Local(root / "serve.sock", hub))
    tcp = None
    try:
        while not hub.stopping.is_set():
            allowed = any(m and m["projects"] for m in machines.records(root).values())
            if allowed and not tcp:
                try:
                    tcp = wire.start(wire.TCP(host(), hub.settings["port"], hub))
                    projects.save(root / "address.json", tcp.server_address)
                except (ValueError, OSError, subprocess.SubprocessError, IndexError):
                    pass
            elif not allowed and tcp:
                tcp.shutdown()
                tcp.server_close()
                tcp = None
                (root / "address.json").unlink(missing_ok=True)
            hub.ledger.sweep()
            if aos.VERSION:
                from aos.host.installation import selected
                if selected(SERIES) != VERSION:
                    hub.restart()
                    break
            hub.stopping.wait(10)
    finally:
        for server in (local, tcp):
            if server:
                server.shutdown()
                server.server_close()
