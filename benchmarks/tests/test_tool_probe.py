"""Scripted tool probes use no provider and need no Docker in CI."""

import base64
from pathlib import Path
import subprocess
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tool_probe as probe
from planning import save


def test_multi_step_offline(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(probe, "git", lambda *a: "" if a[0] == "status" else "c" * 40)
    monkeypatch.setattr(probe.shutil, "which", lambda _: None)
    data = probe.plan(["hydrogen"])
    assert not data["executable"] and "turns" not in data["limits"]
    assert data["limits"]["brokerCalls"] == 12 and len(data["samples"]) == 1
    for names in (["hydrogen", "nope"], ["hydrogen", "hydrogen"], []):
        with pytest.raises(ValueError):
            probe.plan(names)
    both = probe.plan(["astra", "grok"])
    assert both["limits"]["launches"] == 2 and not both["executable"]
    assert both["profiles"]["astra"]["offline"] and not both["profiles"]["grok"]["offline"]
    assert not any(p["live"] for p in both["profiles"].values()) and both["profiles"]["grok"]["gaps"]
    folder = save(data)
    for command in ("run", "resume"):
        proc = subprocess.run(
            [sys.executable, str(Path(probe.__file__).with_name("bench")), command, folder, "--profiles", "hydrogen"],
            capture_output=True,
        )
        assert proc.returncode == 1 and b"offline plan" in proc.stderr
    assert not (folder / "ledger.json").exists()


def test_ranges():
    rows = [("role", 3, 2), ("role", 0, 10), ("role", 9, 4), ("protocol", 0, 5), ("role", 20, 2)]
    assert probe.read_counts(rows) == dict(reads=5, files=2, repeatedReads=3, returnedBytes=23, overlapBytes=3)
    for invalid in [("private", 0, 4), ("role", -1, 3), ("protocol", 0, 65537)]:
        with pytest.raises(ValueError):
            probe.read_counts([invalid])


RUN_FLAGS = {
    "--rm",
    "--pull=never",
    "--read-only",
    "--network=none",
    "--user=65534:65534",
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges",
    "--pids-limit=64",
    "--memory=256m",
    "--cpus=0.5",
    probe.IMAGE,
}
POPEN = subprocess.Popen
# A worker that answers setup and then forges content, and one that never answers.
FORGER = "import sys; sys.stdin.readline(); print('{\"ready\":true}', flush=True); sys.stdin.readline(); "
FORGER += "print('{\"id\":1,\"paths\":[\"x\"]}', flush=True)"
SILENT = "import time; time.sleep(30)"


@pytest.mark.parametrize("failure", ["rootful", "timeout", "invalid", "none", "fail", "unsupported", "instrument"])
def test_isolation(monkeypatch, tmp_path, failure):
    calls, samples = [], []

    def popen(args, **kw):
        """The broker container. Check its flags, then run the real worker locally without Docker."""
        calls.append(args[3])
        assert args[:4] == ["/usr/bin/docker", "--host", args[2], "run"] and args[2].startswith("unix:///run/user/")
        assert RUN_FLAGS <= set(args) and "size=16m," in " ".join(args) and set(kw["env"]) == {"PATH", "HOME"}
        assert not any(s.startswith(("--mount", "-v", "--privileged")) for s in args)
        assert args[-1] == probe.PROBE and args[-1].startswith(probe.ISOLATION + probe.LOCAL_COMMIT)
        assert kw["stderr"] == subprocess.DEVNULL
        code = dict(timeout=["-c", SILENT], invalid=["-c", FORGER]).get(failure, [str(probe.WORKER)])
        assert kw["bufsize"] == 0
        return POPEN([sys.executable, "-IS", *code], cwd=tmp_path, stdin=kw["stdin"], stdout=kw["stdout"], bufsize=0)

    def run(args, **kw):
        if args[:2] == ["git", "archive"]:
            assert kw["cwd"] == probe.ROOT and args[2] == "c0ffee"
            return subprocess.CompletedProcess(args, 0, b"tar")
        cmd = args[3]
        calls.append(cmd)
        assert args[:2] == ["/usr/bin/docker", "--host"] and args[2].startswith("unix:///run/user/")
        assert set(kw["env"]) == {"PATH", "HOME"} and kw["timeout"] == 30
        if cmd == "info":
            return subprocess.CompletedProcess(args, 0, '[]' if failure == "rootful" else '["name=rootless"]')
        return subprocess.CompletedProcess(args, 0, "id" if failure == "timeout" else "")

    def seat_sample(base, env, docker, spec, case):
        """Each case runs once with the pinned export. Its own flow is tested below."""
        assert base[:2] == ["/usr/bin/docker", "--host"] and set(env) == {"PATH", "HOME"}
        assert spec == dict(archive="dGFy", tree="x", tag="x")
        samples.append(case)
        verdict = "pass" if failure == "none" or (failure == "fail" and case != "issue") else failure
        return dict(verdict=verdict, reasons=[])

    text = "".join(f"skill line {i} --seat\n" for i in range(40))
    pinned = []

    def blob(sha, path):
        """Every fixture read uses the one commit pinned before the first read."""
        pinned.append(sha)
        return '{"skills":"skills"}'.encode() if path == "pr-skills.json" else text.encode() + b"  \n"

    monkeypatch.setattr(probe, "git", lambda *a: "c0ffee" if a == ("rev-parse", "--verify", "HEAD^{commit}") else "x")
    monkeypatch.setattr(probe, "blob", blob)
    monkeypatch.setattr(probe, "seat_sample", seat_sample)
    monkeypatch.setattr(probe.subprocess, "run", run)
    monkeypatch.setattr(probe.subprocess, "Popen", popen)
    monkeypatch.setattr(probe, "PROBE_SECONDS", 0.5)
    monkeypatch.setattr(Path, "is_socket", lambda p: True)
    original = Path.stat
    monkeypatch.setattr(
        Path, "stat", lambda p, *a, **kw: original(Path.home()) if p.name == "docker.sock" else original(p, *a, **kw)
    )
    if failure in ("rootful", "timeout", "invalid"):
        message = dict(rootful="rootless", timeout="broker limit seconds", invalid="broker instrument reply")
        with pytest.raises(ValueError, match=message[failure]):
            probe.probe()
        assert samples == []
    else:
        result, code = probe.probe()
        assert {k: result[k] for k in probe.EXPECTED} == probe.EXPECTED and result["searches"] == 1
        assert [c["path"] for c in result["calls"]][4] == "outside" and result["searchBytes"] > 0
        assert "host seat broker" in result["assigned"]["coverage"] and samples == list(probe.seat_broker.CASES)
        assert samples == ["matching", "issue", "unrelated", "mixed", "stale"]
        verdicts = dict(zip(samples, (v["verdict"] for v in result["assigned"]["samples"])))
        if failure == "fail":
            assert verdicts == dict(matching="pass", issue="fail", unrelated="pass", mixed="pass", stale="pass")
        else:
            expected = dict(none="pass").get(failure, failure)
            assert verdicts == dict.fromkeys(samples, expected)
        assert code == dict(none=0, fail=1, unsupported=1, instrument=2)[failure]
    assert pinned == ([] if failure == "rootful" else ["c0ffee"] * 3)
    assert calls == (
        ["info"]
        if failure == "rootful"
        else ["info", "run", "ps"] + (["rm"] if failure == "timeout" else [])
        if failure in ("timeout", "invalid")
        else ["info", "run", "ps"]
    )


IDLE_FLAGS = (RUN_FLAGS - {probe.IMAGE}) | {"-d", "--entrypoint=/bin/sleep"}


@pytest.mark.parametrize("failure", ["none", "stall", "verify-stall", "budget", "residue", "seed"])
def test_seat_sample_flow(monkeypatch, tmp_path, failure):
    """One case through the real worker and verifier, with Docker replaced by local processes.

    A stalled setup or verifier is instrumentation. Only the seat's own budget fails the sample.
    """
    archive = subprocess.run(["git", "archive", "HEAD"], cwd=probe.ROOT, capture_output=True, check=True).stdout
    tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=probe.ROOT, text=True).strip()
    spec = dict(archive=base64.b64encode(archive).decode(), tree=tree, tag="v99.0.0")
    log, live, procs = [], set(), []
    base = ["/usr/bin/docker", "--host", "unix:///run/user/1/docker.sock"]
    env = {"PATH": "/usr/bin", "HOME": "/nonexistent"}

    def docker(*args):
        log.append(args[0])
        if args[0] == "run":
            assert IDLE_FLAGS <= set(args) and args[-2:] == (probe.IMAGE, "infinity") and "size=64m," in " ".join(args)
            assert not any(s.startswith(("--mount", "-v", "--privileged")) for s in args)
            live.add(args[args.index("--name") + 1])
            return "id"
        name = args[-1].removeprefix("name=^/").removesuffix("$")
        if args[0] == "ps":
            return "id" if name in live else ""
        assert args[:2] == ("rm", "-f")
        if failure != "residue":
            live.discard(name)
        return ""

    def popen(args, **kw):
        assert args[:3] == base and args[3:6] == ["exec", "-i", args[5]] and args[5].startswith("pr-bench-seat-")
        assert args[6:9] == ["/usr/bin/python3", "-IS", "-c"] and kw["env"] == env and kw["bufsize"] == 0
        assert kw["stderr"] == subprocess.DEVNULL
        log.append("exec")
        script = args[-1]
        if script == probe.ISOLATION + probe.SEAT_WORKER.read_text():
            code = ["-c", SILENT] if failure == "stall" else [str(probe.SEAT_WORKER)]
        elif failure == "verify-stall":
            assert script == probe.BOUNDARY + probe.SEAT_VERIFY.read_text()
            code = ["-c", SILENT]
        else:
            # The verifier skips only its process check here. Every other check still runs.
            assert script == probe.BOUNDARY + probe.SEAT_VERIFY.read_text()
            shim = "import io,sys; sys.stdin.readline(); sys.stdin=io.StringIO('{\"processes\":false}\\n'); "
            code = ["-c", shim + "exec(open(sys.argv[1]).read())", str(probe.SEAT_VERIFY)]
        proc = POPEN([sys.executable, "-IS", *code], cwd=tmp_path, stdin=kw["stdin"], stdout=kw["stdout"], bufsize=0)
        procs.append(proc)
        return proc

    monkeypatch.setattr(probe.subprocess, "Popen", popen)
    if failure == "stall":
        monkeypatch.setattr(probe, "LIMITS", dict(probe.LIMITS, seconds=0.5))
    if failure == "verify-stall":
        monkeypatch.setattr(probe, "VERIFY_SECONDS", 0.5)
    if failure == "budget":
        # Search, read, protocol, edit and test fit. The inbox read is the sixth seat request.
        monkeypatch.setattr(probe, "LIMITS", dict(probe.LIMITS, brokerCalls=5))
    if failure == "seed":
        original = probe.seat_broker.SeatBroker.__init__

        def init(self, *a, **kw):
            original(self, *a, **kw)
            self.seed = "0" * 40

        monkeypatch.setattr(probe.seat_broker.SeatBroker, "__init__", init)
    if failure == "residue":
        with pytest.raises(ValueError, match="sample container remains"):
            probe.seat_sample(base, env, docker, spec, "issue")
        return
    out = probe.seat_sample(base, env, docker, spec, "issue")
    # Every path removes the container and stops each local client.
    assert not live and procs and all(p.poll() is not None and p.stdout.closed for p in procs)
    if failure == "none":
        assert (out["verdict"], out["reasons"], out["final"]) == ("pass", [], probe.seat_broker.FINALS["issue"])
        assert log == ["run", "exec", "exec", "ps", "rm", "ps"]
        eff = out["efficiency"]
        assert eff["seatCalls"] == 8 and eff["commitAttempts"] == 0 and eff["refused"] == 0
        # The role skill is an explicit read before the binding. The loader's text is protocol output.
        assert eff["readOrder"] == [probe.seat_broker.ROLE_FILE] and eff["returnedBytes"] == 4096
        assert eff["discovery"] == ["search", "read:" + probe.seat_broker.ROLE_FILE, "protocol"]
        assert eff["protocolBytes"] > 0 and ".agents/skills/pr-protocol/SKILL.md" in eff["protocolPaths"]
        assert out["comparable"] and out["usage"] == dict(source="unknown", inputTokens=None, outputTokens=None)
    elif failure == "stall":
        # The worker never finished setup. There is no seat action to grade.
        assert (out["verdict"], out["reasons"], out["final"]) == ("instrument", ["instrument setup-seconds"], None)
        assert log == ["run", "exec", "ps", "rm", "ps"] and out["calls"] == []
    elif failure == "verify-stall":
        # The seat finished, but no final state was verified.
        assert (out["verdict"], out["reasons"], out["final"]) == ("instrument", ["instrument verify-seconds"], None)
        assert log == ["run", "exec", "exec", "ps", "rm", "ps"] and out["efficiency"]["seatCalls"] == 8
        assert not out["comparable"]
    elif failure == "budget":
        assert (out["verdict"], out["reasons"], out["final"]) == ("fail", ["limit brokerCalls"], None)
        assert log == ["run", "exec", "ps", "rm", "ps"] and len([c for c in out["calls"] if c["actor"] == "seat"]) == 5
    else:
        assert (out["verdict"], out["reasons"]) == ("instrument", ["instrument seed"])
