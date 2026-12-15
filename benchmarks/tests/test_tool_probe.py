"""Scripted tool probes use no provider and need no Docker in CI."""

from pathlib import Path
import json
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
    with pytest.raises(ValueError):
        probe.plan(["hydrogen", "grok"])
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


@pytest.mark.parametrize("failure", ["rootful", "timeout", "invalid", "none"])
def test_isolation(monkeypatch, failure):
    calls = []

    def run(args, **kw):
        cmd = args[3]
        calls.append(cmd)
        assert args[:2] == ["/usr/bin/docker", "--host"] and args[2].startswith("unix:///run/user/")
        assert kw["timeout"] == 30 and set(kw["env"]) == {"PATH", "HOME"}
        if cmd == "info":
            return subprocess.CompletedProcess(args, 0, '[]' if failure == "rootful" else '["name=rootless"]')
        if cmd == "run":
            assert {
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
            } <= set(args)
            assert not any(s.startswith(("--mount", "-v", "--privileged")) for s in args)
            if failure == "timeout":
                raise subprocess.TimeoutExpired(args, 30)
            return subprocess.CompletedProcess(
                args,
                0,
                json.dumps([] if failure == "invalid" else [["role", 0, 128], ["role", 64, 128], ["protocol", 0, 64]]),
            )
        return subprocess.CompletedProcess(args, 0, "id" if failure == "timeout" else "")

    monkeypatch.setattr(probe, "git", lambda *a: '{"skills":"skills"}')
    monkeypatch.setattr(probe.subprocess, "run", run)
    monkeypatch.setattr(Path, "is_socket", lambda p: True)
    original = Path.stat
    monkeypatch.setattr(
        Path, "stat", lambda p, *a, **kw: original(Path.home()) if p.name == "docker.sock" else original(p, *a, **kw)
    )
    if failure == "none":
        assert probe.probe()["overlapBytes"] == 64
    else:
        with pytest.raises(subprocess.TimeoutExpired if failure == "timeout" else ValueError):
            probe.probe()
    assert calls == (
        ["info"] if failure == "rootful" else ["info", "run", "ps"] + (["rm"] if failure == "timeout" else [])
    )
