"""Threads on another machine. The local server gives each job to that machine's link."""
lazy import http.client
import json
lazy import socket
import time
import uuid

from aos.core import machines
from aos.sdk import SendUncertain
from . import T3Error, ThreadNotFound, identifier, left

UNREACHABLE = "machine unreachable"
FAILED = "T3 failed on the other machine"


class RemoteTransport:
    # The seat's execution for the next send. The link drops a send of an older one.
    execution = None

    def __init__(self, home, name, project):
        self.folder, self.name, self.project = machines.directory(home), name, project

    def machine(self):
        for key, record in machines.records(self.folder).items():
            if record and record["name"] == self.name and self.project in record["projects"]:
                return key

    def available(self, *, wake):
        return self.machine() is not None

    def job(self, op, timeout, **args):
        deadline = time.monotonic() + timeout
        machine = self.machine()
        if not machine:
            raise T3Error(UNREACHABLE)
        send = op == "thread_send"
        body = json.dumps(dict(id=uuid.uuid4().hex, machine=machine, op=op, args=args,
                               execution=self.execution if send else None, timeout=timeout))
        connection = http.client.HTTPConnection("localhost")
        asked = False
        try:
            connection.sock = socket.socket(socket.AF_UNIX)
            connection.sock.settimeout(left(deadline))
            connection.sock.connect(str(self.folder / "serve.sock"))
            asked = True
            connection.request("POST", "/v1/jobs", body, {"Content-Type": "application/json"})
            connection.sock.settimeout(left(deadline))
            response = connection.getresponse()
            status, answer = response.status, json.loads(response.read())
            if status == 200:
                return answer["result"]
            error = answer["error"]
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as exc:
            # The server can have passed the job on, so a send without an answer is not a refusal.
            if send and asked:
                raise SendUncertain("T3 send uncertain") from None
            raise T3Error(f"T3 {op.removeprefix('thread_')} timed out" if isinstance(exc, TimeoutError)
                          else FAILED if asked else "aos serve is down") from None
        finally:
            connection.close()
        if status == 404 and error == "thread_not_found":
            raise ThreadNotFound("thread not found")
        if status == 503:
            raise T3Error(UNREACHABLE)
        if send and status != 502:
            raise SendUncertain("T3 send uncertain")
        # Only a short, printable reason goes into the state and the output.
        raise T3Error(error[:120] if isinstance(error, str) and error.isprintable() and error else FAILED)

    def thread_status(self, thread, timeout):
        return self.job("thread_status", timeout, thread=identifier(thread))

    def thread_list(self, project, timeout):
        rows = self.job("thread_list", timeout, project=identifier(project))
        if not isinstance(rows, list):
            raise T3Error("invalid T3 thread list")
        return rows

    def thread_send(self, thread, text, timeout):
        self.job("thread_send", timeout, thread=identifier(thread), text=text)
