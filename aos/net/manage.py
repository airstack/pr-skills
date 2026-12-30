"""Machine administration. Tokens never go through command logging."""

from contextlib import closing, contextmanager, suppress
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

import aos
from aos.arguments import argument_parser
from aos.core import Failure, claims, machines, uid
from aos.core.store import Store
from aos.host import config, projects
from . import SERIES, VERSION, directory, read, unpack, wire

DRAIN_SECONDS = 300
SOCKET_BYTES = 107  # The Linux limit for the path of a Unix socket, without its final zero byte.


@contextmanager
def locked(root):
    """Serialize changes that span a credential, a checkout and a machine record."""
    with (root/"records.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


@contextmanager
def administration(root, name):
    """One `add` or `remove` for a machine at a time. A second one ends at once."""
    machine = find(root, name)
    with (root/f"admin-{machine['name'] if machine else name}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Failure("CONFLICT", message=f"Another aos serve add or remove for {name} still runs. "
                          "Wait for its end, then repeat the command.") from None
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


def own_unit(service):
    """All homes of a user share the unit name. A trial home must not take or stop the service of the real one."""
    from aos.host import installation

    path = installation.service_file(service, SERIES)
    if path.exists() and not installation.service_enabled(service, SERIES):
        raise ValueError(f"{path} belongs to another AOS home. Run aos {service} disable with that home first.")


def ready(service, root):
    """Refuse a service that cannot start. systemd would restart it forever."""
    from aos.host import installation

    own_unit(service)
    if aos.VERSION:
        chosen = installation.selected(SERIES)
        if not chosen or installation.number(chosen) < installation.MACHINES:
            raise ValueError(f"The service runs the release that this machine selects for {SERIES}, and "
                             + (f"{chosen} has no aos {service}. " if chosen else "none is selected. ")
                             + f"Select {VERSION} with aos setup update in a checkout that pins the series.")
    if service == "serve" and len(os.fsencode(root/"serve.sock")) > SOCKET_BYTES:
        raise ValueError(f"The path of the AOS home is too long for a socket: {root/'serve.sock'}")


def install(service, root, enable):
    from aos.host import installation

    path = installation.service_file(service, SERIES)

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


def pinned(checkout, *, running=False):
    """Why the agents of a checkout do not run the selected release of the series, or None.

    A launcher that is missing for a moment does not stop a fleet that is `running`.
    """
    from aos.host import installation

    try:
        path = Path(checkout)
        pin = config.load(path/".aos/config/project.jsonc").get("aos", SERIES)
        if pin != SERIES:
            return f"the pin {pin}"
    except (OSError, ValueError):
        return None
    try:
        launcher = installation.shim_version(path)
    except (OSError, ValueError):
        return "an unknown launcher"
    if launcher != SERIES and (launcher or not running):
        return f"the launcher of {launcher}" if launcher else "no launcher"


def older(state):
    """Name each live AOS process of an older release that has this project database open."""
    from aos.host.installation import MACHINES, number

    limit = number(VERSION) if aos.VERSION else MACHINES
    release = re.compile(re.escape(str((config.home()/"cli").resolve())) + r"/([^/]+)/\.aos-release")
    found = []
    for process in Path("/proc").glob("[0-9]*"):
        # Each AOS process keeps the marker of its release open.
        names = []
        try:
            for file in (process/"fd").iterdir():
                with suppress(FileNotFoundError):
                    names.append(os.readlink(file))
            words = (process/"cmdline").read_bytes().decode(errors="replace").split("\0")
        except OSError:
            continue
        version = next((match[1] for name in names if (match := release.fullmatch(name))), None)
        if version and str(state) in names and number(version) < limit:
            # Later words can hold private text.
            words = words[words.index("-m")+1:][:3] if "-m" in words else words[:1]
            words = [word for word in words if not word.startswith("{")]
            found.append(f"PID {process.name} · AOS {version} · {' '.join(words)}")
    return found


def add(root, opts, dry):
    from .worker import eligible

    layers = projects.resolve()
    project = layers["project"]
    eligible(project)
    checkout = config.primary(Path.cwd()).parents[1]
    if why := pinned(checkout):
        raise ValueError(f"Remote calls need the series pin. This project uses {why}.")
    if found := older((Path(layers["directory"])/"state/state.sqlite").resolve()):
        raise Failure("CONFLICT", message="Older AOS processes still run in this project and do not know other machines: "
                      + "; ".join(found) + ". Stop them or wait for their end, then repeat the command.")
    if dry:
        return dict(machine=opts.machine, project=project["id"])
    with administration(root, opts.machine), locked(root):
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
        projects.save(paths, read(paths, {}) | {project["id"]: str(checkout)})
        record["projects"] = sorted(set(record["projects"]) | {project["id"]})
        machines.write(root, record["id"], **record)
        return result


def drain(ledger, machine, leaving):
    """Wait until each reserved or running write of a machine has its result."""
    end = time.monotonic()+DRAIN_SECONDS
    while True:
        rows = [row["id"] for row in ledger.active() if row["mode"] == "write"
                and row["id"].startswith(machine["id"]+"-") and row["project"] in leaving
                and ledger.status(row["id"])["state"] in ("reserved", "running")]
        if not rows:
            return
        if time.monotonic() >= end:
            raise Failure("STATE_BUSY", message=f"{len(rows)} writes of {machine['name']} did not end. Nothing was removed.",
                          next="aos serve status")
        time.sleep(.1)


def active(machine, leaving):
    """The seats of a machine that still work, with their project."""
    found = []
    for project in leaving:
        path = config.home()/"projects"/project/"state/state.sqlite"
        if path.exists():
            with closing(Store(path.parents[1], project)) as store:
                found.extend(f"{alias} ({project})" for alias in machines.active(store.db, machine["id"]))
    return found


def remove(root, opts):
    """Stop new calls, let writes end, and give up the machine only if none of its seats is active."""
    with administration(root, opts.machine):
        return give_up(root, opts)


def give_up(root, opts):
    from .ledger import Ledger

    ledger = Ledger(root)
    with locked(root):
        machine = find(root, opts.machine)
        if not machine:
            raise ValueError("Unknown machine")
        leaving = [p for p in machine["projects"] if not opts.project or p == opts.project]
        # The server refuses new calls while this process lives. So a crash or a refusal opens the machine again.
        path = root/"removing.json"
        projects.save(path, read(path, {}) | {machine["id"]: dict(projects=leaving, process=claims.identity())})
    try:
        drain(ledger, machine, leaving)
        if found := active(machine, leaving):
            raise Failure("CONFLICT", message=f"{machine['name']} still has active seats: {', '.join(found)}. "
                          "Reassign their work and run aos seat retire <alias> for each. Nothing was removed.")
        return revoke(root, machine["id"], leaving, ledger)
    finally:
        with locked(root):
            projects.save(path, {k: v for k, v in read(path, {}).items() if k != machine["id"]})


def revoke(root, ident, leaving, ledger):
    """Take away exactly the projects that were drained and checked."""
    with locked(root):
        machine = machines.read(root, ident)
        machine["projects"] = [p for p in machine["projects"] if p not in leaving]
        if not machine["projects"]:
            machine["contact"] = None
        machines.write(root, machine["id"], **machine)
        if not machine["projects"]:
            (root / machine["id"]).unlink(missing_ok=True)
    for row in ledger.active():
        if (row["mode"] != "write" and row["id"].startswith(machine["id"]+"-")
                and row["project"] in leaving):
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
                    commands=[dict(id=r["id"], mode=r["mode"], state=r["state"]) for r in active],
                    refused=machines.read_pins(root))
    from .queue import copied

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
                queue=[i.get("queue", i["id"]) for i in pending], results=history,
                voids=[item["label"] for item in read(root/"voids.json", [])],
                copies={i["queue"]: copied(i) for i in pending if "copy" in i})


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
        own_unit(service)
        if service == "link" and any((root/"pending").glob("*.json")):
            raise Failure("CONFLICT", message="The queue is not empty")
        if service == "link" and read(root/"voids.json"):
            raise Failure("CONFLICT", message="The hub does not know yet that a dropped message is void")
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
    ready(service, root)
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
