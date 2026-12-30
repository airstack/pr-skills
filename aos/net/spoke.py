"""Prepare local facts without resolving or opening project state."""

from dataclasses import asdict
import http.client
import json
from pathlib import Path
import re
import socket
import sys
import time

from aos.core import Failure, uid
from aos.host import cli, config, projects
from . import LIMIT, QUEUE, directory, encode, options, pack, read, unpack
lazy from .queue import Queue, queued, unavailable


class Unix(http.client.HTTPConnection):
    def __init__(self, path, timeout=None):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(self.path))


def resolve():
    root = directory("link")
    record = read(root/"link.json")
    try:
        layers = config.checkout(Path.cwd(), warn=lambda text: print(text, file=sys.stderr))
    except config.PinError:
        raise
    except (ValueError, OSError):
        return None
    if record and layers["project"]["id"] in record["projects"]:
        projects.adapter_defaults(layers)
        projects.machine_settings(layers, None)
        layers.update(directory=str(root), machine_id=record["id"], alias=record["name"])
        return projects.Resolved(layers)


def health(layers, structured):
    from .manage import status

    info = status("link", directory("link"))
    code = int(not info["up"])
    if structured:
        print(json.dumps(dict(command="doctor", result=info, exit=code, code="UNHEALTHY" if code else "OK")))
    else:
        print("Link up" if info["up"] else "Link down · aos link status")
    return code


def replace_option(words, option, value):
    for i, word in enumerate(words):
        if word == "--":
            break
        if word == option:
            words[i+1] = value
        elif word.startswith(option+"="):
            words[i] = option+"="+value


def broker(layers, opts):
    from aos.plugins.test_broker import history, head_tree
    from aos.core.topics import repositories

    end = time.monotonic()+5
    rows, trees = [], {}
    for repo in set(repositories(layers["project"])):
        try:
            if time.monotonic() >= end:
                break
            data = history(repo, getattr(opts, "days", None) or 7, timeout=end-time.monotonic())
            for row in data:
                if not isinstance(row, dict) or str(row.get("repo")).lower() != repo:
                    continue
                head = row.get("head")
                if not isinstance(head, str) or not re.fullmatch("[0-9a-f]{40}", head):
                    continue
                if head not in trees:
                    if time.monotonic() >= end:
                        break
                    try:
                        trees[head] = head_tree(head, timeout=end-time.monotonic())
                    except Failure:
                        continue
                rows.append(row)
        except Failure:
            continue
    return dict(rows=rows, trees=trees)


def facts(layers, commands, path, words, flags, args):
    opts = options(args)
    if path == "report":
        from aos.core import mail
        mail.address(args.address)
    instance = layers.providers[commands.providers["harness"]].identify(layers["machine_id"], child=getattr(args, "child", False))
    call = dict(id=uid(), project=layers["project"]["id"], path=path, words=words.copy(), flags=flags,
                instance=asdict(instance))
    if "worktree" in layers:
        from aos.integrations.telemetry.labels import worktree
        call["worktree"] = worktree(layers, commands.checkout)
    if path in QUEUE and not flags["dry_run"]:
        from aos.core import mail

        if path == "board complete":
            call["queueable"] = True
        elif path == "inbox reply":
            mail.reference(opts.address)
            call["queueable"] = not opts.public and opts.address.startswith("m")
        else:
            target = mail.address(opts.address)
            call["queueable"] = not opts.public and target.startswith(("@", "board:", "lane:"))
            if target.startswith("@"):
                # The link can give a queued message to T3, and never reads the command words.
                call["direct"] = dict(to=target, title=opts.title)
    for field in commands.files[path]:
        if value := getattr(opts, field):
            if value == "-":
                body = sys.stdin.buffer.read((1 << 20)+1)
            else:
                with Path(value).open("rb") as file:
                    body = file.read((1 << 20)+1)
            if len(body) > 1 << 20:
                raise Failure("USAGE", message="Body exceeds 1 MB")
            call["body"] = pack(body)
            replace_option(call["words"], "--body-file", "-")
    if head := getattr(opts, "head", ""):
        from aos.plugins.workflow import resolve_head
        replace_option(call["words"], "--head", resolve_head(head))
    if not flags["dry_run"] and (getattr(opts, "verified", False) or (
            path in commands.followers and layers["runtime"]["test_broker"]["backfill"])):
        call["broker"] = broker(layers, opts)
    if path == "seat start":
        role = args.params[0] if args.protocol else args.event[1]
        text = args.protocol.partition("\n")[2] if args.protocol else args.event[4]
        call["role"] = dict(name=role, text=text, reading=args.reading, steering=args.steering)
    if path == "seat protocol":
        from aos.plugins.coordination import role_protocol
        role, roles, checkout, readings = args.params
        if not role:
            result = exchange(call | dict(id=uid(), flags=flags | dict(json=True)), "read")
            if result.get("exit") != 0:
                return result
            role = json.loads(unpack(result["out"]))["result"]
            if not role:
                raise Failure("USAGE", message="Specify a role for an unbound seat")
        text, reading, steering = role_protocol(role, roles, checkout, readings)
        call["role"] = dict(name=role, text=text, reading=reading, steering=steering)
    if len(encode(call.get("role"))) > 256 << 10 or len(encode(call)) > LIMIT-2048:
        raise Failure("USAGE", message="Role exceeds 256 KB or request exceeds 2 MB")
    return call


def exchange(call, mode):
    root = directory("link")
    conn = Unix(root/"link.sock")
    try:
        try:
            conn.connect()
        except OSError:
            info = read(root/"contact.json")
            if call.get("queueable"):
                queue = Queue(root)
                item, _ = queue.begin(call, info)
                if "queue" in item:
                    return queued(queue.record, info, item)
                queue.finish(item, {})
            return dict(error="UNAVAILABLE", message=unavailable(read(root/"link.json"), info))
        conn.request("POST", "/call", encode(call))
        return json.loads(conn.getresponse().read())
    except (OSError, http.client.HTTPException, ValueError):
        return dict(error="UNCERTAIN" if mode == "write" else "UNAVAILABLE")
    finally:
        conn.close()


def forward(layers, commands, words, flags):
    from aos.docs import when

    when.spoke_name = layers["alias"]
    path, args = cli.parse(commands, words)
    if not path:
        print(args)
        return 0
    if commands.places[path] != "hub":
        raise Failure("USAGE", message=f"{path} needs local hub data. Run it on the hub.")
    call = facts(layers, commands, path, words, flags, args)
    mode = "read" if flags["dry_run"] else commands.commands[path][1]
    if "state" in call or "error" in call:
        result = call
    else:
        end = time.monotonic() + ((options(args).timeout or 600) if mode == "wait" else 0)
        down = False
        while True:
            result = exchange(call, mode)
            retry = result.get("state") in ("cancelled", "lost") and mode != "write"
            if not retry and not (mode == "wait" and result.get("error") == "UNAVAILABLE"):
                if down:
                    print("Link restored.", file=sys.stderr)
                break
            if mode != "wait":
                result = exchange(call | dict(id=uid()), mode)
                break
            if result.get("updating"):
                import random
                time.sleep(random.uniform(0, min(10, max(0, end-time.monotonic()))))
            if not down:
                print("Link down. Reconnecting.", file=sys.stderr, flush=True)
                down = True
            if time.monotonic() >= end:
                raise Failure("UNAVAILABLE", message="Wait ended while the link was down")
            time.sleep(max(0, min(.25, end-time.monotonic())))
            call["id"] = uid()
            call["words"] = [*words, "--timeout", str(max(.01, end-time.monotonic()))]
    for line in result.get("notices", []):
        print(line, file=sys.stderr)
    if result.get("code") == "QUEUED":
        print(json.dumps(result) if flags["json"] else result["message"])
        return 0
    state = result.get("state")
    if state != "done":
        if state == "expired":
            raise Failure("UNAVAILABLE", message="It ran. The output is no longer saved.")
        code = "UNCERTAIN" if state in ("lost", "unknown") else result.get("error", "UNAVAILABLE")
        raise Failure(code, message=result.get("message", code), next="aos link status")
    for stream, field in ((sys.stdout, "out"), (sys.stderr, "err")):
        stream.buffer.write(unpack(result[field]))
        stream.flush()
    try:
        conn = Unix(directory("link")/"link.sock", 2)
        conn.request("POST", "/ack", encode(dict(id=result["id"], created=result["created"])))
        conn.getresponse().read()
    except (OSError, http.client.HTTPException):
        pass
    finally:
        conn.close()
    return result["exit"]
