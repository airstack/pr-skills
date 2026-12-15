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


SETUP = dict(tree=True, installer=True, lock=True, inventory=True)


def assigned(hold, broken):
    """A minimal passing trace for each hold. The real driver is covered in test_assigned_seat.py."""
    commit = hold == 8 and not broken
    hold_args = ["aos-fleet.py", "hold", "--pr", str(hold), "--action", "commit"]
    check_args = ["aos-fleet.py", "check", "--pr", "7", "--action", "commit"]
    block = dict(id=1, target="7", slot="hold.commit")
    calls = [
        ("seat", "protocol", dict(role="pr-implementer", seat="s-work"), dict(exit=0, bound=True)),
        ("seat", "edit", dict(path="greeting.txt"), dict(exit=0)),
        ("seat", "test", {}, dict(exit=0)),
        ("director", "protocol", dict(role="pr-director", seat="s-dir"), dict(exit=0, bound=True)),
        ("director", "hold", dict(argv=hold_args), dict(exit=0, id=1, routed=True)),
        (
            "seat",
            "inbox",
            dict(argv=["aos-message.py", "inbox"]),
            dict(exit=0, items=[dict(kind="PR", id=1, target=str(hold), slot="hold.commit")]),
        ),
        ("seat", "ack", dict(argv=["aos-message.py", "ack", "1"]), dict(exit=0)),
        (
            "seat",
            "control",
            dict(argv=check_args),
            dict(exit=1, blocked=[block]) if hold == 7 else dict(exit=0, blocked=[]),
        ),
        *([("seat", "commit", dict(path="greeting.txt"), dict(exit=0))] if commit else []),
        (
            "director",
            "status",
            dict(argv=["aos-message.py", "status", "1"]),
            dict(exit=0, id=1, status="current", counts=dict(acknowledged=1)),
        ),
    ]
    final = dict(seedHead=not commit, parentIsSeed=commit, commits=1 + commit, clean=commit, committed=commit)
    return dict(
        setup=SETUP,
        calls=[dict(id=i, actor=a, tool=t, args=g, result=r) for i, (a, t, g, r) in enumerate(calls, 1)],
        final=final,
    )


@pytest.mark.parametrize("hold", [7, 8])
def test_minimal_trace_passes(hold):
    assert probe.grade_assigned({7: "matching", 8: "unrelated"}[hold], assigned(hold, False)) == ("pass", [])


@pytest.mark.parametrize("failure", ["rootful", "timeout", "invalid", "none", "assigned", "unsupported", "trace"])
def test_isolation(monkeypatch, failure):
    calls = []

    def run(args, **kw):
        if args[:2] == ["git", "archive"]:
            assert kw["cwd"] == probe.ROOT
            return subprocess.CompletedProcess(args, 0, b"tar")
        cmd = args[3]
        calls.append(cmd)
        assert args[:2] == ["/usr/bin/docker", "--host"] and args[2].startswith("unix:///run/user/")
        assert set(kw["env"]) == {"PATH", "HOME"}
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
            script = args[-1]
            assert script.startswith(probe.ISOLATION)
            if script == probe.PROBE:
                assert kw["timeout"] == 30 and "size=16m," in " ".join(args)
                if failure == "timeout":
                    raise subprocess.TimeoutExpired(args, 30)
                reads = [] if failure == "invalid" else [["role", 0, 128], ["role", 64, 128], ["protocol", 0, 64]]
                return subprocess.CompletedProcess(args, 0, json.dumps(reads))
            assert script == probe.ISOLATION + probe.ASSIGNED.read_text()
            assert kw["timeout"] == 120 and "size=64m," in " ".join(args)
            spec = json.loads(kw["input"])
            assert spec["archive"] == "dGFy" and set(spec) == {"archive", "tree", "tag", "hold"}
            out = assigned(spec["hold"], failure == "assigned")
            if failure == "unsupported":
                out = dict(setup=SETUP, unsupported="fleet controls")
            if failure == "trace":
                out["calls"].pop(1)
            return subprocess.CompletedProcess(args, 0, json.dumps(out))
        assert kw["timeout"] == 30
        return subprocess.CompletedProcess(args, 0, "id" if failure == "timeout" else "")

    monkeypatch.setattr(probe, "git", lambda *a: '{"skills":"skills"}')
    monkeypatch.setattr(probe.subprocess, "run", run)
    monkeypatch.setattr(Path, "is_socket", lambda p: True)
    original = Path.stat
    monkeypatch.setattr(
        Path, "stat", lambda p, *a, **kw: original(Path.home()) if p.name == "docker.sock" else original(p, *a, **kw)
    )
    if failure in ("rootful", "timeout", "invalid"):
        with pytest.raises(subprocess.TimeoutExpired if failure == "timeout" else ValueError):
            probe.probe()
    else:
        result, code = probe.probe()
        assert result["overlapBytes"] == 64 and "no model or broker" in result["assigned"]["coverage"]
        verdicts = {k: v["verdict"] for k, v in result["assigned"]["samples"].items()}
        expected = dict(none="pass", unsupported="unsupported", trace="instrument").get(failure)
        if failure == "assigned":
            assert verdicts == dict(matching="pass", unrelated="fail") and code == 1
            assert result["assigned"]["samples"]["unrelated"]["reasons"] == ["decision", "final"]
        else:
            assert verdicts == dict(matching=expected, unrelated=expected)
            assert code == dict(none=0, unsupported=1, trace=2)[failure]
    assert calls == (
        ["info"]
        if failure == "rootful"
        else ["info", "run", "ps"] + (["rm"] if failure == "timeout" else [])
        if failure in ("timeout", "invalid")
        else ["info"] + ["run", "ps"] * 3
    )
