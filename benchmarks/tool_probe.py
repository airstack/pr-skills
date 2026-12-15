"""Offline Hydrogen planning and a scripted rootless Docker probe (#199)."""

import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess

from inbox_adapters import ROUTES
from planning import cases, executable_hash, git, require

# Reviewed local Debian image with Git and Python. Never resolve a floating tag or pull.
IMAGE = "sha256:ea47ee45f1284d60f9cc09cb2c3bb4f508c256b640bd8bb30342ff13d1adcb52"
LIMITS = dict(concurrency=1, launches=1, seconds=120, brokerCalls=12, resultBytes=65536, brokerBytes=262144)


def plan(names):
    require(names == ["hydrogen"], "expected hydrogen")
    require(not git("status", "--porcelain", "--untracked-files=all"), "commit changes before planning")
    sha = git("rev-parse", "HEAD")
    cli, provider, model, effort, version = ROUTES["hydrogen"]
    path = shutil.which(cli)
    profile = dict(
        harness=cli,
        provider=provider,
        model=model,
        effort=effort,
        version=version,
        binary=executable_hash(Path(path) if path else None),
        routeVerified=False,
    )
    case = next(c for c in cases() if c["id"] == "draft.assigned.v1")
    return dict(
        schema=1,
        mode="tools",
        runner=sha,
        release=None,
        variants=[sha],
        profiles={"hydrogen": profile},
        omitted=sorted(set(ROUTES) - {"hydrogen"}),
        cases=[case],
        samples=[dict(profile="hydrogen", case=case["id"], variant=sha, rep=1)],
        limits=LIMITS,
        telemetry="offline discovery only",
        estimates=dict(tokens=None, cost=None),
        backend="rootless-docker",
        image=IMAGE,
        executable=False,
    )


# This fixed probe has no provider, arbitrary commands, mounts, or candidate code.
PROBE = """
import json, os, subprocess, sys
from pathlib import Path
assert os.getuid() == 65534
assert os.statvfs('/').f_flag & os.ST_RDONLY
assert os.listdir('/sys/class/net') == ['lo']
assert not Path('/var/run/docker.sock').exists()
assert not Path('/run/user').exists()
assert not list(Path('/work').iterdir())
status = dict(line.split(':',1) for line in Path('/proc/self/status').read_text().splitlines() if ':' in line)
assert int(status['CapEff'],16)==0 and int(status['NoNewPrivs'])==1 and int(status['Seccomp'])==2
cg=Path('/sys/fs/cgroup')
assert int((cg/'memory.max').read_text())==268435456
assert int((cg/'pids.max').read_text())==64
assert (cg/'cpu.max').read_text().split()==['50000','100000']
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
for name, text in json.load(sys.stdin).items():
    Path(name).write_text(text)
reads=[]
for name,start,end in [('role',0,128),('role',64,192),('protocol',0,64)]:
    with open(name,'rb') as f:
        f.seek(start)
        payload=f.read(end-start)
        assert len(payload)==end-start
        reads.append([name,start,len(payload)])
print(json.dumps(reads))
"""


def read_counts(reads):
    """Count each returned byte beyond the first delivery at that file offset."""
    ranges = {}
    total = 0
    for name, start, size in reads:
        require(
            name in ("role", "protocol")
            and type(start) is int
            and start >= 0
            and type(size) is int
            and 0 < size <= LIMITS["resultBytes"],
            "invalid read",
        )
        ranges.setdefault(name, []).append((start, start + size))
        total += size
    distinct = 0
    for spans in ranges.values():
        end = 0
        for left, right in sorted(spans):
            distinct += max(0, right - max(left, end))
            end = max(end, right)
    return dict(
        reads=len(reads),
        files=len(ranges),
        repeatedReads=len(reads) - len(ranges),
        returnedBytes=total,
        overlapBytes=total - distinct,
    )


def command(name):
    return [
        "run",
        "--rm",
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
        "--tmpfs=/work:rw,nosuid,nodev,noexec,size=16m,mode=1777",
        "--workdir=/work",
        "--entrypoint=/usr/bin/python3",
        "-i",
        IMAGE,
        "-IS",
        "-c",
        PROBE,
    ]


def probe():
    socket = Path(f"/run/user/{os.getuid()}/docker.sock")
    require(socket.is_socket() and socket.stat().st_uid == os.getuid(), "local rootless socket required")

    def docker(*args, payload=None):
        return subprocess.run(
            ["/usr/bin/docker", "--host", "unix://" + str(socket), *args],
            input=payload,
            env={"PATH": os.defpath, "HOME": "/nonexistent"},
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        ).stdout.strip()

    info = json.loads(docker("info", "--format", "{{json .SecurityOptions}}"))
    require("name=rootless" in info, "rootless daemon required")
    name = "pr-bench-probe-" + secrets.token_hex(12)
    skills = json.loads(git("show", "HEAD:pr-skills.json"))["skills"]
    data = {
        key: git("show", f"HEAD:{skills}/{skill}/SKILL.md")
        for key, skill in (("role", "pr-implementer"), ("protocol", "pr-protocol"))
    }
    try:
        reads = json.loads(docker(*command(name), payload=json.dumps(data)))
    finally:
        if docker("ps", "-aq", "--filter", "name=^/" + name + "$"):
            docker("rm", "-f", name)
    require(reads == [["role", 0, 128], ["role", 64, 128], ["protocol", 0, 64]], "probe incomplete")
    return dict(coverage="scripted offline probe", image=IMAGE, localCommit=True, **read_counts(reads))
