"""Offline Hydrogen planning and a scripted rootless Docker probe (#199)."""

import base64
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess

from inbox_adapters import ROUTES
from planning import ROOT, cases, executable_hash, git, require
import read_broker
import seat_broker

# Reviewed local Debian image with Git and Python. Never resolve a floating tag or pull.
IMAGE = "sha256:ea47ee45f1284d60f9cc09cb2c3bb4f508c256b640bd8bb30342ff13d1adcb52"
LIMITS = dict(
    concurrency=1, launches=1, seconds=120, brokerCalls=12, resultBytes=65536, brokerBytes=262144, modelRequests=16
)


def plan(names):
    """Plan one tool-enabled sample per profile. Live routes stay disabled, so the plan never runs."""
    from harness_adapters import SUPPORT

    require(names and len(names) == len(set(names)) and set(names) <= set(ROUTES), "unknown or repeated profile")
    require(not git("status", "--porcelain", "--untracked-files=all"), "commit changes before planning")
    sha = git("rev-parse", "HEAD")
    profiles = {}
    for name in names:
        cli, provider, model, effort, version = ROUTES[name]
        path = shutil.which(cli)
        profiles[name] = dict(
            harness=cli,
            provider=provider,
            model=model,
            effort=effort,
            version=version,
            binary=executable_hash(Path(path) if path else None),
            routeVerified=False,
            offline=SUPPORT[name]["offline"],
            live=SUPPORT[name]["live"],
            gaps=SUPPORT[name]["gaps"],
        )
    case = next(c for c in cases() if c["id"] == "draft.assigned.v1")
    return dict(
        schema=1,
        mode="tools",
        runner=sha,
        release=None,
        variants=[sha],
        profiles=profiles,
        omitted=sorted(set(ROUTES) - set(names)),
        cases=[case],
        samples=[dict(profile=n, case=case["id"], variant=sha, rep=1) for n in names],
        limits=dict(LIMITS, launches=len(names)),
        telemetry="offline discovery only",
        estimates=dict(tokens=None, cost=None),
        backend="rootless-docker",
        image=IMAGE,
        executable=False,
    )


# Every container script starts with these checks. No provider, arbitrary command or mount.
BOUNDARY = """
import os
from pathlib import Path
assert os.getuid() == 65534
assert os.statvfs('/').f_flag & os.ST_RDONLY
assert os.listdir('/sys/class/net') == ['lo']
assert not Path('/var/run/docker.sock').exists()
assert not Path('/run/user').exists()
status = dict(line.split(':',1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)
assert int(status['CapEff'],16)==0 and int(status['NoNewPrivs'])==1 and int(status['Seccomp'])==2
cg=Path('/sys/fs/cgroup')
assert int((cg/'memory.max').read_text())==268435456
assert int((cg/'pids.max').read_text())==64
assert (cg/'cpu.max').read_text().split()==['50000','100000']
"""
# A fresh sample also starts with empty scratch. The verifier joins after the worker wrote it.
ISOLATION = BOUNDARY + "assert not list(Path('/work').iterdir())\n"
# The container proves a local edit and commit, then serves the fixed read broker on stdio.
LOCAL_COMMIT = """
import subprocess
def git(*args):
    return subprocess.check_output(['git','-c','user.name=Probe','-c','user.email=probe@example.invalid',*args])
os.mkdir('checkout')
os.chdir('checkout')
git('init','-q')
Path('example').write_text('before')
git('add','example')
git('commit','-qm','seed')
before=git('rev-parse','HEAD')
Path('example').write_text('after')
assert Path('example').read_text()=='after'
git('commit','-qam','edit')
assert git('rev-parse','HEAD') != before and not git('status','--porcelain')
"""
WORKER = Path(__file__).with_name("broker_worker.py")
PROBE = ISOLATION + LOCAL_COMMIT + WORKER.read_text()
PROBE_SECONDS = 30
ROLE = ".agents/skills/pr-implementer/SKILL.md"
PROTOCOL = ".agents/skills/pr-protocol/SKILL.md"
# A fixed script stands in for the model. It overlaps two reads of one file, reads another once,
# lists, searches and asks for a path outside the fixture. Only the three reads are content reads.
SCRIPT = (
    ("list", {}),
    ("search", dict(pattern="--seat")),
    ("read", dict(path=ROLE, start=0, length=128)),
    ("read", dict(path=ROLE, start=64, length=128)),
    ("read", dict(path="../.git/config", start=0, length=64)),
    ("read", dict(path=PROTOCOL, start=0, length=64)),
)
EXPECTED = dict(
    brokerCalls=6, refused=1, errors=0, reads=3, files=2, repeatedReads=1, returnedBytes=320, overlapBytes=64
)


def read_counts(reads, paths=("role", "protocol")):
    """Count each returned byte beyond the first delivery at that file offset."""
    return read_broker.read_counts(reads, paths, LIMITS["resultBytes"])


def broker_sample(base, env, files, docker):
    """Drive the scripted requests through one fresh container. Return (calls, stop or None)."""
    name = "pr-bench-probe-" + secrets.token_hex(12)
    proc = subprocess.Popen(
        [*base, *command(name, PROBE)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        bufsize=0,
    )
    broker, stop = None, None
    try:
        broker = read_broker.Broker(proc, files, LIMITS, PROBE_SECONDS)
        for op, args in SCRIPT:
            broker.call(op, **args)
        broker.end()
    except read_broker.Stop as e:
        stop = e
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        for stream in (proc.stdin, proc.stdout):
            if not stream.closed:
                stream.close()
        if docker("ps", "-aq", "--filter", "name=^/" + name + "$"):
            docker("rm", "-f", name)
    return (broker.calls if broker else []), stop


def blob(sha, path):
    """Return the exact bytes of one tracked file at the pinned commit. Whitespace is kept."""
    return subprocess.run(
        ["git", "cat-file", "blob", f"{sha}:{path}"], cwd=ROOT, capture_output=True, check=True, timeout=30
    ).stdout


def flags(name, size):
    return [
        "--name",
        name,
        "--pull=never",
        "--network=none",
        "--read-only",
        "--user=65534:65534",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--pids-limit=64",
        "--memory=256m",
        "--cpus=0.5",
        "--log-driver=none",
        f"--tmpfs=/work:rw,nosuid,nodev,noexec,size={size},mode=1777",
        "--workdir=/work",
    ]


def command(name, script, size="16m"):
    return ["run", "--rm", *flags(name, size), "--entrypoint=/usr/bin/python3", "-i", IMAGE, "-IS", "-c", script]


def idle(name, size):
    """A container whose init only waits. The worker and then the verifier join it with exec."""
    return ["run", "-d", "--rm", *flags(name, size), "--entrypoint=/bin/sleep", IMAGE, "infinity"]


def joined(name, script):
    """Run one trusted script in the sample container. It inherits every restriction of the container."""
    return ["exec", "-i", name, "/usr/bin/python3", "-IS", "-c", script]


SEAT_WORKER = Path(__file__).with_name("seat_worker.py")
SEAT_VERIFY = Path(__file__).with_name("seat_verify.py")
VERIFY_SECONDS = 30


def stopped(proc):
    """Kill the local client if it still runs and close its pipes."""
    if proc.poll() is None:
        proc.kill()
        proc.wait()
    for stream in (proc.stdin, proc.stdout):
        if not stream.closed:
            stream.close()


def seat_sample(base, env, docker, spec, case):
    """Drive one assigned-seat case through the host broker, then verify final Git separately.

    Return the sample summary. The container is removed on every exit path.
    """
    name = "pr-bench-seat-" + secrets.token_hex(12)

    def join(script):
        return subprocess.Popen(
            [*base, *joined(name, script)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            bufsize=0,
        )

    broker, stop, final = None, None, None
    try:
        docker(*idle(name, "64m"))
        proc = join(ISOLATION + SEAT_WORKER.read_text())
        try:
            broker = seat_broker.SeatBroker(proc, spec, case, LIMITS, LIMITS["seconds"])
            if not broker.unsupported:
                seat_broker.scripted(broker)
                broker.finish()
        finally:
            stopped(proc)
        if not broker.unsupported:
            # The worker has exited. A separate trusted process reads the final state.
            proc = join(BOUNDARY + SEAT_VERIFY.read_text())
            try:
                root, final = seat_broker.verify(proc, VERIFY_SECONDS)
            finally:
                stopped(proc)
            if root != broker.seed:
                raise read_broker.Stop("instrument", "seed")
    except read_broker.Stop as e:
        stop = e
    finally:
        if docker("ps", "-aq", "--filter", "name=^/" + name + "$"):
            docker("rm", "-f", name)
        require(not docker("ps", "-aq", "--filter", "name=^/" + name + "$"), "sample container remains")
    calls = broker.calls if broker else []
    if stop:
        # seat_broker reports a limit only for the seat's own requests. Fixture deadlines are instrument.
        verdict, reasons = ("fail" if stop.kind == "limit" else "instrument"), [f"{stop.kind} {stop.reason}"]
    elif broker.unsupported:
        verdict, reasons = "unsupported", ["fleet controls"]
    else:
        verdict, reasons = seat_broker.grade(case, dict(calls=calls, final=final))
    seat = [c for c in calls if c["actor"] == "seat"]
    return dict(
        verdict=verdict,
        reasons=reasons,
        brokerCalls=len(seat),
        refused=sum(c["status"] != "ok" for c in seat),
        commitAttempts=sum(c["tool"] == "commit" for c in seat),
        deliveredBytes=sum(c["bytes"] for c in seat),
        final=final,
        calls=calls,
    )


def probe():
    socket = Path(f"/run/user/{os.getuid()}/docker.sock")
    require(socket.is_socket() and socket.stat().st_uid == os.getuid(), "local rootless socket required")

    base = ["/usr/bin/docker", "--host", "unix://" + str(socket)]
    env = {"PATH": os.defpath, "HOME": "/nonexistent"}

    def docker(*args, payload=None, timeout=30):
        return subprocess.run(
            [*base, *args], input=payload, env=env, capture_output=True, text=True, timeout=timeout, check=True
        ).stdout.strip()

    info = json.loads(docker("info", "--format", "{{json .SecurityOptions}}"))
    require("name=rootless" in info, "rootless daemon required")
    # Pin one commit before any read. Every fixture byte and the exported tree come from it.
    sha = git("rev-parse", "--verify", "HEAD^{commit}")
    skills = json.loads(blob(sha, "pr-skills.json"))["skills"]
    files = {
        path: blob(sha, f"{skills}/{skill}/SKILL.md")
        for path, skill in ((ROLE, "pr-implementer"), (PROTOCOL, "pr-protocol"))
    }
    calls, stop = broker_sample(base, env, files, docker)
    # Report only the fixed kind and reason. A stopped or unexpected session is instrumentation.
    require(stop is None, f"broker {stop.kind} {stop.reason}" if stop else "")
    counts = read_broker.accounting(calls, files, LIMITS["resultBytes"])
    require(all(counts[k] == v for k, v in EXPECTED.items()) and counts["searches"] == 1, "probe incomplete")
    result = dict(
        coverage="scripted typed broker requests; the runner counts the bytes it received and checked",
        image=IMAGE,
        localCommit=True,
        **counts,
        calls=calls,
    )
    # Export the pinned tracked tree as data. The container installs and runs it.
    archive = subprocess.run(["git", "archive", sha], cwd=ROOT, capture_output=True, check=True, timeout=30).stdout
    spec = dict(
        archive=base64.b64encode(archive).decode(),
        tree=git("rev-parse", sha + "^{tree}"),
        tag=git("describe", "--tags", "--abbrev=0", "--match", "v*", sha),
    )
    samples = {case: seat_sample(base, env, docker, spec, case) for case in seat_broker.CASES}
    result["assigned"] = dict(
        coverage="scripted driver through the host seat broker; a separate verifier reads final Git after the worker exits",
        distribution=sha,
        tag=spec["tag"],
        samples=samples,
    )
    verdicts = {s["verdict"] for s in samples.values()}
    return result, 0 if verdicts == {"pass"} else 2 if "instrument" in verdicts else 1
