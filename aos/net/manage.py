"""Machine administration. Tokens never go through command logging."""

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from aos.arguments import argument_parser
from aos.core import Failure, claims, machines, uid
from aos.host import config, projects
from . import SERIES, VERSION, directory, read, unpack, wire


@contextmanager
def locked(root):
    """Serialize changes that span a credential, a checkout and a machine record."""
    with (root/"records.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def find(root, name):
    return next((m for m in machines.records(root).values() if m and name in (m["name"], m["id"])), None)


def parse(words):
    service = words[0]
    parser = argument_parser(prog="aos "+service, allow_abbrev=False)
    commands = parser.add_subparsers(dest="action", required=True)
    enable = commands.add_parser("enable")
    for action in ("disable", "run", "status"):
        commands.add_parser(action)
    if service == "serve":
        enable.add_argument("--port", type=int)
        add = commands.add_parser("add")
        add.add_argument("machine", type=config.label)
        add.add_argument("--new-token", action="store_true")
        remove = commands.add_parser("remove")
        remove.add_argument("machine", type=config.label)
        remove.add_argument("--project", type=config.label)
    else:
        enable.add_argument("url")
        enable.add_argument("--token", required=True, choices=["-"])
        commands.add_parser("drop").add_argument("item")
    return parser.parse_args(words[1:])


GH_SETTINGS = ("GH_CONFIG_DIR", "GH_HOST", "XDG_CONFIG_HOME")


def unit(service, root):
    def quote(value):
        return json.dumps(str(value).replace("%", "%%"), ensure_ascii=False)

    settings = "".join(f"Environment={quote(k+'='+os.environ[k])}\n" for k in GH_SETTINGS if k in os.environ)
    return f"""[Unit]
Description=AOS {service} {SERIES}
StartLimitIntervalSec=0
[Service]
Environment={quote('PATH='+os.environ['PATH'])}
Environment={quote('AIRSTACK_AOS_HOME='+str(config.home()))}
{settings}ExecStart={quote(":"+str(root / "aos"))} {service} run
Restart=always
RestartSec=1
RestartSteps=5
RestartMaxDelaySec=30
KillMode=process
OOMPolicy=continue
CPUWeight=10
[Install]
WantedBy=default.target
"""


def install(service, root, enable):
    from aos.host import installation

    path = Path(os.environ.get("XDG_CONFIG_HOME", Path.home()/".config")) / "systemd/user" / f"aos-{service}-{SERIES}.service"

    def systemctl(*args):
        if subprocess.run(["systemctl", "--user", *args], timeout=30).returncode:
            raise ValueError("systemctl --user failed")

    if enable:
        path.parent.mkdir(parents=True, exist_ok=True)
        installation.write(root/"aos", installation.shim(SERIES, root, VERSION), 0o700)
        installation.write(path, unit(service, root), 0o600)
        systemctl("daemon-reload")
        systemctl("enable", path.name)
        systemctl("restart", path.name)
    else:
        if path.exists():
            systemctl("disable", "--now", path.name)
            path.unlink()
            systemctl("daemon-reload")


def checks():
    warnings = [f"{name} is missing" for name in ("gh", "t3") if not shutil.which(name)]
    try:
        if subprocess.check_output(["loginctl", "show-user", str(os.getuid()), "-p", "Linger", "--value"],
                                   stderr=subprocess.DEVNULL, text=True, timeout=3).strip() == "yes":
            return warnings
    except (OSError, subprocess.SubprocessError):
        pass
    return warnings + ["User lingering is off or unavailable"]


def add(root, opts, dry):
    from .worker import eligible

    layers = projects.resolve()
    project = layers["project"]
    eligible(project)
    if dry:
        return dict(machine=opts.machine, project=project["id"])
    with locked(root):
        (root / "machines").mkdir(mode=0o700, exist_ok=True)
        record = find(root, opts.machine)
        if not record:
            record = machines.NEW | dict(name=opts.machine, id=uid())
        if record["name"] != opts.machine:
            raise ValueError("Name conflicts with machine ID")
        result = dict(id=record["id"], machine=opts.machine, project=project["id"])
        file = root / record["id"]
        if not file.exists() or opts.new_token or not record["projects"]:
            secret = os.urandom(32).hex()
            projects.save(file, dict(secret=secret, hub=layers["alias"]))
            result["token"] = record["id"] + "." + secret
            record["contact"] = None
        paths = root / "projects.json"
        projects.save(paths, read(paths, {}) | {project["id"]: str(config.primary(Path.cwd()).parents[1])})
        record["projects"] = sorted(set(record["projects"]) | {project["id"]})
        machines.write(root, record["id"], **record)
        return result


def remove(root, opts):
    from .ledger import Ledger

    ledger = Ledger(root)
    with locked(root):
        machine = find(root, opts.machine)
        if not machine:
            raise ValueError("Unknown machine")
        machine["projects"] = [p for p in machine["projects"] if opts.project and p != opts.project]
        if not machine["projects"]:
            machine["contact"] = None
        machines.write(root, machine["id"], **machine)
        if not machine["projects"]:
            (root / machine["id"]).unlink(missing_ok=True)
    for row in ledger.active():
        if (row["mode"] != "write" and row["id"].startswith(machine["id"]+"-")
                and row["project"] not in machine["projects"]):
            ledger.status(row["id"], action="cancel")
    return machine


def link(root, opts, dry, warnings):
    project = config.checkout(Path.cwd(), warn=warnings.append)["project"]["id"]
    if project in projects.read_registry(config.home()/"projects.json"):
        raise ValueError("Project is already registered on this machine")
    token = sys.stdin.readline().strip()
    remote = wire.Remote(opts.url, token)
    try:
        status, hello = remote.request("/v1/hello", dict(project=project))
    finally:
        remote.close()
    if status != 200:
        raise ValueError(hello["error"])
    if hello["version"] != VERSION:
        warnings.append("Hub version " + hello["version"] + " differs from " + VERSION)
    current = read(root/"link.json", {})
    if current and (current["id"] != hello["id"] or current["url"] != opts.url):
        raise ValueError("Disable the existing link first")
    data = dict(id=hello["id"], name=hello["name"], url=opts.url, hub=hello["hub"],
                projects=sorted(set(current.get("projects", [])) | {project}))
    if not dry:
        projects.save(root/"token", token)
        projects.save(root/"link.json", data)
    return data


def status(service, root):
    if service == "serve":
        from .ledger import Ledger
        active = Ledger(root, initialize=False).active() if (root/"calls.sqlite").exists() else []
        record = machines.read_server(root)
        running = bool(record and not claims.gone(record["process"]))
        return dict(version=VERSION, running=running, bind_error=read(root/"bind-error.json") if running else None,
                    address=read(root/"address.json") if running else None, machines=list(machines.records(root).values()),
                    commands=[dict(id=r["id"], mode=r["mode"], state=r["state"]) for r in active])
    info = read(root/"contact.json", {})
    contact = info.get("boot") == claims.BOOT and time.monotonic()-info["mono"] < 30
    pending = [item for p in sorted((root/"pending").glob("*.json")) if (item := read(p))]
    history = read(root/"results.json", {})
    for result in history.values():
        for key in ("context", "agent", "notify"):
            result.pop(key, None)
        for key in ("out", "err"):
            if key in result:
                result[key] = unpack(result[key]).decode(errors="replace")
    return dict(version=VERSION, link=read(root/"link.json"), contact=info,
                up=bool(contact and not claims.gone(info["process"])),
                queue=[i.get("queue", i["id"]) for i in pending], results=history)


def command(words, dry):
    opts = parse(words)
    action, service = opts.action, words[0]
    root = directory(service)
    if dry and action not in ("enable", "add"):
        raise ValueError("Use --dry-run with enable or add")
    if action == "status":
        return status(service, root), []
    if not dry:
        os.umask(0o077)
        root.mkdir(parents=True, mode=0o700, exist_ok=True)
    if action == "run":
        with (root/"run.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if service == "serve":
                from .hub import run
            else:
                from .link import run
            run(root)
        return "", []
    if action == "add":
        return add(root, opts, dry), []
    if action == "remove":
        return remove(root, opts), []
    if action == "drop":
        from .link import drop
        return drop(root, opts.item), []
    if action == "disable":
        if service == "link" and any((root/"pending").glob("*.json")):
            raise Failure("CONFLICT", message="The queue is not empty")
        install(service, root, False)
        if service == "serve" and (root/"calls.sqlite").exists():
            from .ledger import Ledger
            ledger = Ledger(root, initialize=False)
            for row in ledger.active():
                if row["mode"] != "write":
                    ledger.status(row["id"], action="cancel")
        for name in ("token", "link.json", "contact.json") if service == "link" else ():
            (root/name).unlink(missing_ok=True)
        return "Disabled", []
    warnings = checks()
    if service == "link":
        result = link(root, opts, dry, warnings)
    else:
        result = dict(port=7317) | read(root/"settings.json", {})
        if opts.port is not None:
            result["port"] = opts.port
        if not 1 <= result["port"] <= 65535:
            raise ValueError("Invalid port")
        if not dry:
            projects.save(root/"settings.json", result)
    if not dry:
        install(service, root, True)
    return result | dict(unit=unit(service, root)), warnings
