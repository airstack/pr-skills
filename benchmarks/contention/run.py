"""Linux process load model. JSON lines are written immediately after each trial."""

import argparse
from contextlib import closing, contextmanager
import json
import math
import random
import re
from aos.host.processes import workers as ctx
from aos.host.cli import Host
from aos.host.duties import Duties
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import subprocess
import signal
from benchmarks import check_space
import tempfile
import time
import traceback

from aos.core.store import Store
from aos.host import config, projects
from aos.host.wait import counter
from tests.test_host import fake_layers, repo, LAUNCHER

clock = time.monotonic

HOME = Path.home()
WARMUP = 30
SAMPLE = 150
IDLE_SAMPLE = 120
DURATION = WARMUP + SAMPLE


def sleep_until(at):
    time.sleep(max(0, at - clock()))


def stats(values):
    values = sorted(values)
    if values:
        return [
            round(1000 * values[math.ceil(q * len(values)) - 1], 3)
            for q in (0.5, 0.95, 0.99, 1)
        ]


def command(*args):
    return subprocess.check_output(args, text=True).strip()


def environment():
    with closing(sqlite3.connect(":memory:")) as db:
        build = [r[0] for r in db.execute("PRAGMA compile_options")]
    cgroup = (
        Path("/sys/fs/cgroup")
        / Path("/proc/self/cgroup").read_text().strip().split("::/")[-1]
    )
    return dict(
        commit=command("git", "rev-parse", "HEAD"),
        machine="<benchmark-vm>",
        storage_assumption="SSD; COMMIT informational on rotational QEMU HARDDISK",
        os=platform.platform(),
        release=platform.freedesktop_os_release()["PRETTY_NAME"],
        cpu=next(
            l.split(":")[1].strip()
            for l in Path("/proc/cpuinfo").read_text().splitlines()
            if "model name" in l
        ),
        affinity=sorted(os.sched_getaffinity(0)),
        quota=(cgroup / "cpu.max").read_text().strip(),
        memory=Path("/proc/meminfo").read_text().splitlines()[0],
        memory_limit=(cgroup / "memory.max").read_text().strip(),
        free=shutil.disk_usage(HOME).free,
        fs=command("df", "-T", str(HOME)),
        device=command("lsblk", "-ndo", "NAME,ROTA,MODEL"),
        sqlite=sqlite3.sqlite_version,
        build=build,
        python=platform.python_version(),
        machine_config=config.MACHINE,
    )


def seed(db):
    db.execute("BEGIN IMMEDIATE")
    db.executemany("INSERT INTO seats(id) VALUES(?)", [(str(i),) for i in range(64)])
    db.execute("INSERT INTO seats(id) VALUES('writer-0'),('writer-1')")
    db.executemany(
        "INSERT INTO assignments(id,status) VALUES(?,'pending')",
        [(f"claim{i}",) for i in range(3000)],
    )
    for i in range(33):
        db.execute("INSERT INTO topics(id,address) VALUES(?,?)", (f"pr:{i}", f"pr:{i}"))
        db.executemany(
            "INSERT INTO subscriptions(topic,seat,condition,baseline) VALUES(?,?,?,0)",
            [(f"pr:{i}", str(j), "fixture") for j in (0, 1)],
        )
    for i in range(3000):
        key = f"ack{i}"
        db.execute("INSERT INTO messages VALUES(?,?,?,1)", (key, -i - 1, "pr:0"))
        db.execute(
            "INSERT INTO revisions VALUES(?,1,NULL,?,?,0)", (key, key, "inbox.sent")
        )
        db.execute(
            "INSERT INTO obligations(seat,subject,rev,event,seq,acknowledged) VALUES('0',?,1,?,0,NULL)",
            (key, key),
        )
    db.executemany(
        "INSERT INTO sources VALUES(?,0,0,0)", [(str(i),) for i in range(65)]
    )
    db.commit()


@contextmanager
def setup(hooks):
    check_space(HOME)
    with tempfile.TemporaryDirectory(dir=HOME, prefix=".aos-gate-") as folder:
        cwd = Path(folder) / "clone"
        path = repo(cwd)
        local = path / "runtime.local.jsonc"
        local.write_text(json.dumps(dict(config.load(local), hooks=hooks)))
        os.environ["AIRSTACK_AOS_HOME"] = str(Path(folder) / "home")
        projects.register(cwd, "bench", "Fleet")
        root = config.home() / "projects/p7"
        projects.save(root / "config.jsonc", config.MACHINE)
        layers = fake_layers(cwd)
        with closing(Store(root, "p7")) as store:
            seed(store.db)
        yield cwd, layers, root


def cold(cwd):
    elapsed = []
    for _ in range(100):
        start = clock()
        result = subprocess.check_output([LAUNCHER, "config", "--json"], cwd=cwd)
        elapsed.append(clock() - start)
        assert json.loads(result)["result"]["project"]["id"] == "p7"
    return dict(offered=100, completed=len(elapsed), cold=stats(elapsed))


def waiter(layers, index, seed, pipe):
    with closing(Host(layers)) as host:
        duties = Duties(host)
        seat = str(index)
        seen = counter(host.store, seat)
        pipe.send(True)
        start, end, low, high = pipe.recv()
        wake = []
        scans = 0

        def observe(at):
            nonlocal scans
            scans += low <= at < high

        sleep_until(start + random.Random(seed * 64 + index).uniform(0, 0.25))
        while clock() < end and not pipe.poll():
            current = duties.listen(seat, seen, end, observe=observe, cancel=pipe.poll)
            detected = clock()
            if current != seen:
                wake.append((current, detected, clock() - detected))
                seen = current
        pipe.send((scans, wake))


def launch(target, *args):
    parent, child = ctx.Pipe()
    p = ctx.Process(target=target, args=(*args, child))
    p.start()
    child.close()
    return p, parent


def receive(pair, timeout=60):
    p, pipe = pair
    if not pipe.poll(timeout):
        raise TimeoutError(f"{p.name} stalled")
    return pipe.recv()


def collect(pairs):
    data = []
    for pair in pairs:
        data.append(receive(pair))
        pair[0].join(5)
        assert pair[0].exitcode == 0
    return data


def arm(layers, seed):
    waits = [launch(waiter, layers, i, seed) for i in range(64)]
    try:
        for pair in waits:
            receive(pair)
        return waits
    except BaseException:
        for process, pipe in waits:
            if process.is_alive():
                process.kill()
            process.join()
        raise


def idle(root, layers, seed):
    waits = arm(layers, seed)
    duration = WARMUP + IDLE_SAMPLE
    start = clock() + 0.25
    for p, pipe in waits:
        pipe.send((start, start + duration + 2, start + WARMUP, start + duration))
    with closing(Store(root, "p7")) as store:
        sleep_until(start + WARMUP)
        version = store.db.execute("PRAGMA data_version").fetchone()[0]
        sleep_until(start + duration)
        changed = store.db.execute("PRAGMA data_version").fetchone()[0] - version
        sleep_until(start + duration + 1)
        checkpoint = store.checkpoint()
    samples = collect(waits)
    return dict(
        reads_s=sum(n for n, w in samples) / IDLE_SAMPLE,
        changed=changed,
        unexpected_wakes=sum(len(w) for n, w in samples),
        duty_scans=0,
        checkpoint=checkpoint,
    )


def run(name, rep):
    with setup("off" not in name) as (cwd, layers, root):
        if name == "idle":
            return idle(root, layers, 7100 + rep)
        if name.startswith("cold"):
            return cold(cwd)
        from .faults import FAULTS

        if name in FAULTS:
            return FAULTS[name](root)
        from .fleet import exercise

        return exercise(name, root, layers, 7100 + rep)


def redact(line):
    return re.sub(
        r"/home/[^/]+/", "<home>/", line.replace(platform.node(), "<benchmark-vm>")
    )


def main():
    parser = argparse.ArgumentParser()
    profiles = ["cold", "cold-off", "idle", "full", "busy", "quota", "pinned"]
    for prefix in ("", "stalled-"):
        profiles.extend([prefix + "steady", prefix + "steady-off"])
        profiles.extend(f"{prefix}burst-{n}" for n in (1, 8, 32, 64))
    parser.add_argument("profiles", nargs="+", choices=profiles)
    parser.add_argument(
        "--quiet-host",
        action="store_true",
        help="require one-minute load below 4 before starting each trial",
    )
    parser.add_argument(
        "--from-rep",
        choices=(1, 2, 3),
        type=int,
        default=1,
        help="resume the first profile",
    )
    args = parser.parse_args()

    def terminate(*_):
        raise SystemExit(143)

    signal.signal(signal.SIGTERM, terminate)
    check_space(HOME)
    print(redact(json.dumps(dict(environment(), load=os.getloadavg()))), flush=True)
    for index, name in enumerate(args.profiles):
        for rep in range(args.from_rep if index == 0 else 1, 4):
            load = os.getloadavg()
            if args.quiet_host and load[0] >= 4:
                raise SystemExit(f"Host busy (load {load[0]:.2f}), trial not started")
            start = clock()
            try:
                result = run(name, rep)
            except Exception:
                result = dict(error=traceback.format_exc())
            print(
                redact(
                    json.dumps(
                        dict(
                            profile=name,
                            load=load,
                            seed=7100 + rep,
                            seconds=round(clock() - start, 3),
                            **result,
                        )
                    )
                ),
                flush=True,
            )
