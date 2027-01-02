"""One isolated process per command. No native or administrative entry points."""

import io
import json
import re
import signal
import sys
import time

import aos
from aos.core import Failure, machines
from aos.sdk import Instance
from . import LIMIT, QUEUE, command, directory, encode, options, pack, unpack, utc
from .ledger import Ledger, key


def eligible(project):
    from . import SERIES, VERSION

    if project.get("aos", SERIES) != SERIES or "-fork." in VERSION:
        raise ValueError("Remote calls require a series pin and an unforked release")


def context(db, instance):
    from aos.core import seats

    token = seats.previous(db, instance)
    if token:
        token.check(db)
        bound, = db.execute("SELECT instance FROM executions WHERE id=?", (token.execution,)).fetchone()
        uuid, epoch, seq = db.execute("SELECT database_uuid,epoch,seq FROM project").fetchone()
        claims = dict(db.execute("SELECT id,event FROM assignments WHERE status='claimed' AND claimant=?", (token.seat,)))
        alias, = db.execute("SELECT alias FROM seats WHERE id=?", (token.seat,)).fetchone()
        return dict(instance=bound, uuid=uuid, epoch=epoch, seq=seq, claims=claims, alias=alias, **vars(token))


class Worker:
    def __init__(self, machine, call, age=0):
        self.call = call
        self.context = call.get("context") if age > 30 else None
        self.answer = None
        self.partial = False  # A command that saved only some of its messages.
        self.cancelled = False
        fields = call["instance"].copy()
        fields.update(machine=machine["id"], remote=True, thread_provider="", wake_hint="")
        if thread := fields.get("thread"):
            from aos.integrations.t3.threads import Threads
            from aos.integrations.t3.transport import identifier

            fields.update(thread_provider=machines.provider(machine["name"]), wake_hint=Threads.hint(identifier(thread)))
        self.instance = Instance(**fields)
        if not all(isinstance(v, str) for k, v in fields.items() if k not in ("child", "remote")) or type(self.instance.child) != bool or not (
                machines.process_id(self.instance.process)):
            raise ValueError("Invalid agent identity")

    def watch(self, duties, ticket):
        self.ledger.armed(self.ident, ticket.deadline-ticket.started)
        tick = duties.tick

        def check():
            if self.cancelled:
                raise InterruptedError
            tick()

        duties.tick = check

    def cancel(self, *args):
        # Exit only between scans. A page committed by the final scan must
        # reach its result file even if the caller has gone away.
        self.cancelled = True

    def check(self, registry):
        command(registry, self.call)

    def verify(self, layers):
        eligible(layers["project"])
        if layers["project"]["id"] != self.call["project"]:
            raise ValueError("Project changed")

    def validate(self, registry, path, args):
        opts = options(args)
        for field in registry.files[path]:
            if getattr(opts, field) not in (None, "-"):
                raise Failure("USAGE", message="Remote file paths are forbidden")
        if head := getattr(opts, "head", ""):
            if not re.fullmatch("[0-9a-f]{40}", head):
                raise Failure("USAGE", message="Send a full SHA")
        if self.context and not re.fullmatch(r"[A-Za-z0-9_-]+-q[0-9]+", self.call.get("queue", "")):
            raise Failure("USAGE", message="Invalid queue ID")
        if self.context and path in QUEUE and path != "board complete":
            if opts.public or opts.address.startswith(("pr:", "issue:")):
                raise Failure("REJECTED", message="Cannot queue public mail")

    def role(self, role):
        fact = self.call["role"]
        if role != fact["name"] or len(encode(fact)) > 256 << 10:
            raise Failure("USAGE", message="Invalid role text")
        if aos.trace:
            aos.trace.steering = fact["steering"]
        return fact["text"], fact["reading"], fact["steering"]

    def evidence(self, head):
        facts = self.call.get("broker", {})
        tree = facts.get("trees", {}).get(head)
        if not tree or not re.fullmatch("[0-9a-f]{40}", tree):
            raise Failure("UNAVAILABLE", message=f"No spoke evidence for {head}")
        return tree, facts["rows"]

    def snapshot(self, store):
        try:
            with store.read() as db:
                self.answer = context(db, self.instance)
        except Failure:
            pass

    def guard(self, db, path, request):
        current = context(db, self.instance)
        if not current or any(current[k] != self.context.get(k) for k in
                              ("uuid", "epoch", "instance", "seat", "execution", "generation")):
            raise Failure("FENCED", message="Queued command belongs to a previous execution")
        if path == "board complete":
            assignment = request.event[1]
            event = current["claims"].get(assignment)
            if not event or event != self.context["claims"].get(assignment):
                raise Failure("FENCED", message="The assignment claim changed")

    def refused(self, store):
        from aos.core import mail, seats

        def warn(tx):
            seat = self.context["seat"]
            if tx.db.execute("SELECT 1 FROM seats WHERE id=?", (seat,)).fetchone():
                mail.notice(tx, seats.supervisor(tx, seat), self.label()+(
                    " partly sent" if self.partial else " refused")+" · agent process ended")

        try:
            store.write(warn)
        except Failure:
            pass

    def label(self):
        created = self.call["created"]
        return self.call["queue"] + (" · " + utc(created) if time.time()-created > 60 else "")


def recover(stamp, result, structured):
    title = "Recovered page from " + utc(stamp)
    text = unpack(result["out"]).decode(errors="replace")
    try:
        data = json.loads(text)
        if isinstance(data, dict) and "recovered" in data:
            text = data["recovered"]
        elif "command" in data and "result" in data:
            text = data["result"]
    except (ValueError, TypeError):
        pass
    if structured:
        text = json.dumps(dict(code="OK", exit=0, recovered=text, warnings=[]))
    else:
        text = title + "\n" + (text if isinstance(text, str) else json.dumps(text))
    return result | dict(out=pack((text.rstrip("\n")+"\n").encode()), err="")


def run():
    aos.release_fds()
    data = json.loads(sys.stdin.buffer.read(LIMIT + 4096))
    machine, call = data["machine"], data["call"]
    ledger = Ledger(directory("serve"), initialize=False)
    ident = key(machine["id"], call["id"])
    row = ledger.claim(ident)
    if not row:
        return
    if saved := ledger.page(row, machine["id"], call["instance"]):
        ledger.finish(ident, recover(*saved, call["flags"]["json"]))
        return

    from aos.host import cli
    worker = aos.remote = Worker(machine, call, row["age"])
    if row["mode"] == "wait":
        worker.ledger, worker.ident = ledger, ident
        signal.signal(signal.SIGTERM, worker.cancel)
    sys.stdin = io.TextIOWrapper(io.BytesIO(unpack(call.get("body", ""))))
    sys.stdout = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", write_through=True)
    sys.stderr = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", write_through=True)
    argv = ["--" + k.replace("_", "-") for k, v in call["flags"].items() if v] + call["words"]
    try:
        status = cli.execute(argv, worker=worker)
    except SystemExit as exc:
        status = exc.code
    if worker.cancelled and status:
        return
    ledger.finish(ident, dict(exit=status, out=pack(sys.stdout.buffer.getvalue()),
                              err=pack(sys.stderr.buffer.getvalue()), context=worker.answer,
                              **(dict(partial=True) if worker.partial else {})))


if __name__ == "__main__":
    run()
