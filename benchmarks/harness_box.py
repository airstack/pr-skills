"""The harness container for brokered tool tasks (#199).

The harness runs in its own rootless container, apart from the offline workspace container.
It has no network device except loopback, no workspace, no host home and no login. Only three
things enter: a staged, hash-pinned copy of the CLI, the byte relay and one or two sockets. The
gateway socket reaches the host inference gateway. The tool socket, when the harness starts an
MCP server, reaches the host tool desk. The host checks the container twice before the gateway
is armed: once with docker inspect and once from inside.

Every sample container carries a private label. A run takes an exclusive lock, removes any
labeled leftovers first and requires that none remain at the end. Residue stops further launches.
"""

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile

from planning import require

LABEL = "pr-bench.tools"
HOME = "/home/h"
TASK = HOME + "/task"
CLI = "/opt/cli"
BENCH = "/opt/bench"
RUN = "/run/bench"
RELAY = Path(__file__).with_name("harness_relay.py")


class Residue(OSError):
    """Cleanup failed. Stop every further launch and report what remains."""


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def stage(folder, files):
    """Copy each pinned file into folder/cli and verify its hash after the copy. Return the folder.

    files maps a container name to (host path, expected sha256). A mismatch refuses the launch.
    """
    require(Path(folder).stat().st_mode & 0o777 == 0o700, "private staging folder required")
    cli, bench = Path(folder) / "cli", Path(folder) / "bench"
    for d in (cli, bench):
        d.mkdir(mode=0o755)
    for name, (source, digest) in files.items():
        require(name.replace("-", "").replace("_", "").isalnum(), "invalid CLI name")
        target = cli / name
        shutil.copyfile(source, target)
        require(digest and sha256(target) == digest, "CLI hash mismatch")
        target.chmod(0o555)
    shutil.copyfile(RELAY, bench / RELAY.name)
    (bench / RELAY.name).chmod(0o444)
    return Path(folder)


def client():
    """Return (base argv, docker function) for the local rootless daemon. Refuse anything else."""
    socket = Path(f"/run/user/{os.getuid()}/docker.sock")
    require(socket.is_socket() and socket.stat().st_uid == os.getuid(), "local rootless socket required")
    base = ["/usr/bin/docker", "--host", "unix://" + str(socket)]
    env = {"PATH": os.defpath, "HOME": "/nonexistent"}

    def docker(*args, timeout=60):
        return subprocess.run(
            [*base, *args], env=env, capture_output=True, text=True, timeout=timeout, check=True
        ).stdout.strip()

    info = json.loads(docker("info", "--format", "{{json .SecurityOptions}}"))
    require("name=rootless" in info, "rootless daemon required")
    return base, env, docker


def leftovers(docker):
    return docker("ps", "-aq", "--filter", "label=" + LABEL).split()


def reap(docker):
    """Remove every labeled container. Raise Residue if any remains."""
    found = leftovers(docker)
    if found:
        try:
            docker("rm", "-f", *found)
        except subprocess.SubprocessError:
            pass
    remaining = leftovers(docker)
    if remaining:
        raise Residue(f"{len(remaining)} labeled containers remain")
    return len(found)


def lock_path():
    """One lock per user, like the rootless daemon and the label it guards."""
    return Path(f"/run/user/{os.getuid()}/pr-bench-tools.lock")


@contextmanager
def exclusive(docker, wait=False, path=None):
    """One tool run at a time for this user's daemon. Reap leftovers before and after.

    Yield the number of leftovers removed. Without wait, a held lock refuses the run.
    """
    with open(path or lock_path(), "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
        except BlockingIOError:
            raise ValueError("another tool run holds the lock") from None
        found = reap(docker)
        try:
            yield found
        finally:
            reap(docker)


def limits_flags(limits):
    return [f"--pids-limit={limits['pids']}", f"--memory={limits['memory']}", f"--cpus={limits['cpus']}"]


def run_flags(name, image, limits, staged, sockets):
    """docker run flags for the idle harness container. No network, no workspace, no host home."""
    mounts = [
        f"--mount=type=bind,src={staged / 'cli'},dst={CLI},readonly",
        f"--mount=type=bind,src={staged / 'bench'},dst={BENCH},readonly",
    ]
    for kind, path in sorted(sockets.items()):
        require(kind in ("gateway", "tools"), "unknown socket")
        mounts.append(f"--mount=type=bind,src={path},dst={RUN}/{kind}.sock")
    return [
        "run",
        "-d",
        "--rm",
        "--name",
        name,
        "--label",
        LABEL,
        "--pull=never",
        "--network=none",
        "--read-only",
        "--user=65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        *limits_flags(limits),
        "--log-driver=none",
        f"--tmpfs={HOME}:rw,nosuid,nodev,noexec,size={limits['home']},mode=1777",
        f"--tmpfs=/tmp:rw,nosuid,nodev,noexec,size={limits['home']},mode=1777",
        *mounts,
        "--workdir=/",
        "--entrypoint=/bin/sleep",
        image,
        "infinity",
    ]


def inspected(docker, name, image, limits, staged, sockets):
    """Check the daemon's own record of the container. Return a refusal word or None."""
    data = json.loads(docker("inspect", name))[0]
    host, config = data["HostConfig"], data["Config"]
    memory = int(limits["memory"].rstrip("m")) * 1024 * 1024
    want = {
        (str(staged / "cli"), CLI, False),
        (str(staged / "bench"), BENCH, False),
        *((str(p), f"{RUN}/{k}.sock", True) for k, p in sockets.items()),
    }
    got = {(m["Source"], m["Destination"], m["RW"]) for m in data["Mounts"]}
    checks = dict(
        image=data["Image"] == image,
        network=host["NetworkMode"] == "none",
        privileged=host["Privileged"] is False,
        rootfs=host["ReadonlyRootfs"] is True,
        caps=host["CapDrop"] == ["ALL"] and not host["CapAdd"],
        privs="no-new-privileges" in host["SecurityOpt"],
        user=config["User"] == "65534:65534",
        limits=host["Memory"] == memory and host["PidsLimit"] == limits["pids"],
        mounts=got == want and set(host["Tmpfs"]) == {HOME, "/tmp"},
        devices=not host["Devices"],
        namespaces=host["PidMode"] == "" and host["IpcMode"] in ("private", "") and host["UTSMode"] == "",
    )
    return next((k for k, ok in checks.items() if not ok), None)


# Runs inside the harness container before the gateway is armed. Prints one word.
CHECK = """
import json, os, socket, sys
from pathlib import Path
want = json.loads(sys.argv[1])
def fail(word):
    print(word); sys.exit(1)
if os.getuid() != 65534: fail('user')
if not os.statvfs('/').f_flag & os.ST_RDONLY: fail('rootfs')
if os.listdir('/sys/class/net') != ['lo']: fail('network')
status = dict(l.split(':', 1) for l in Path('/proc/self/status').read_text().splitlines() if ':' in l)
if int(status['CapEff'], 16) or int(status['NoNewPrivs']) != 1 or int(status['Seccomp']) != 2: fail('privileges')
cg = Path('/sys/fs/cgroup')
if int((cg/'memory.max').read_text()) != want['memory'] or int((cg/'pids.max').read_text()) != want['pids']: fail('limits')
if (cg/'cpu.max').read_text().split()[0] != str(want['quota']): fail('limits')
for p in ('/var/run/docker.sock', '/run/docker.sock', '/run/user', '/work', '/root/.ssh'):
    if os.path.lexists(p): fail('host')
if os.listdir('/home/h') or os.listdir('/tmp'): fail('home')
allowed = {'/', '/home/h', '/tmp', '/opt/cli', '/opt/bench', '/etc/hosts', '/etc/hostname', '/etc/resolv.conf'}
allowed |= {'/run/bench/' + k + '.sock' for k in want['sockets']}
for line in Path('/proc/self/mountinfo').read_text().splitlines():
    point = line.split()[4]
    if not (point in allowed or point.startswith(('/proc', '/dev', '/sys'))): fail('mount')
for k in want['sockets']:
    if not Path('/run/bench/' + k + '.sock').is_socket(): fail('socket')
for host in (('1.1.1.1', 443), ('8.8.8.8', 53)):
    try:
        socket.create_connection(host, timeout=2).close()
        fail('egress')
    except OSError:
        pass
try:
    socket.getaddrinfo('example.com', 443)
    fail('dns')
except OSError:
    pass
print('ok')
"""


class Harness:
    """One idle harness container. The adapter execs the CLI in it after both checks pass."""

    def __init__(self, base, env, docker, image, limits, staged, sockets):
        self.base, self.env, self.docker = base, env, docker
        self.image, self.limits, self.staged, self.sockets = image, limits, Path(staged), dict(sockets)
        self.name = "pr-bench-harness-" + secrets.token_hex(12)
        self.started = False

    def start(self):
        self.docker(*run_flags(self.name, self.image, self.limits, self.staged, self.sockets))
        self.started = True
        refused = inspected(self.docker, self.name, self.image, self.limits, self.staged, self.sockets)
        require(refused is None, f"harness isolation {refused}")
        want = dict(
            memory=int(self.limits["memory"].rstrip("m")) * 1024 * 1024,
            pids=self.limits["pids"],
            quota=int(float(self.limits["cpus"]) * 100000),
            sockets=sorted(self.sockets),
        )
        try:
            out = self.docker("exec", self.name, "/usr/bin/python3", "-IS", "-c", CHECK, json.dumps(want))
        except subprocess.CalledProcessError as e:
            out = e.stdout.strip()
        require(out == "ok", f"harness isolation {out or 'check'}")

    def write(self, files):
        """Write small setup files under the container home. Paths are fixed by the adapter."""
        for rel, text in files.items():
            require(not rel.startswith("/") and ".." not in rel.split("/"), "invalid setup path")
        script = (
            "import json,sys,os\nfrom pathlib import Path\n"
            "for rel,text in json.load(sys.stdin).items():\n"
            f" p=Path('{HOME}')/rel; p.parent.mkdir(parents=True,exist_ok=True,mode=0o700); p.write_text(text)\n"
            f"os.makedirs('{TASK}',mode=0o700,exist_ok=True)\n"
        )
        subprocess.run(
            [*self.base, "exec", "-i", self.name, "/usr/bin/python3", "-IS", "-c", script],
            input=json.dumps(files),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )

    def launch(self, argv, environ, port):
        """Start the CLI behind the relay. Return the local docker exec client with piped stdio."""
        flags = [f"--env={k}={v}" for k, v in sorted(environ.items())]
        command = [
            *self.base,
            "exec",
            "-i",
            "--workdir",
            TASK,
            *flags,
            self.name,
            "/usr/bin/python3",
            "-IS",
            f"{BENCH}/{RELAY.name}",
            "gateway",
            str(port),
            "--",
            *argv,
        ]
        return subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=self.env,
            bufsize=0,
        )

    def remove(self):
        if self.started:
            try:
                self.docker("rm", "-f", self.name)
            except subprocess.SubprocessError:
                pass
            if self.docker("ps", "-aq", "--filter", "name=^/" + self.name + "$"):
                raise Residue("harness container remains")


@contextmanager
def private_folder():
    """A private staging folder. Its sockets and CLI copies never outlive the sample.

    The folder stays 0700, so no other host user can reach the sockets inside by name. The
    daemon binds each child and socket into the container directly, so the container user never
    traverses this folder. A failed removal raises Residue.
    """
    folder = Path(tempfile.mkdtemp(prefix="pr-bench-harness-"))
    require(folder.stat().st_mode & 0o777 == 0o700, "private staging folder required")
    try:
        yield folder
    finally:
        try:
            shutil.rmtree(folder)
        except OSError as e:
            raise Residue("staging folder remains") from e
