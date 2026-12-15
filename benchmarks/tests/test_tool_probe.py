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


@pytest.mark.parametrize("failure", ["rootful", "timeout", "invalid", "none", "assigned", "unsupported", "trace"])
def test_isolation(monkeypatch, tmp_path, failure):
    calls = []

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
        assert set(kw["env"]) == {"PATH", "HOME"}
        if cmd == "info":
            return subprocess.CompletedProcess(args, 0, '[]' if failure == "rootful" else '["name=rootless"]')
        if cmd == "run":
            assert RUN_FLAGS <= set(args)
            assert not any(s.startswith(("--mount", "-v", "--privileged")) for s in args)
            script = args[-1]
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

    text = "".join(f"skill line {i} --seat\n" for i in range(40))
    pinned = []

    def blob(sha, path):
        """Every fixture read uses the one commit pinned before the first read."""
        pinned.append(sha)
        return '{"skills":"skills"}'.encode() if path == "pr-skills.json" else text.encode() + b"  \n"

    monkeypatch.setattr(probe, "git", lambda *a: "c0ffee" if a == ("rev-parse", "--verify", "HEAD^{commit}") else "x")
    monkeypatch.setattr(probe, "blob", blob)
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
    else:
        result, code = probe.probe()
        assert {k: result[k] for k in probe.EXPECTED} == probe.EXPECTED and result["searches"] == 1
        assert [c["path"] for c in result["calls"]][4] == "outside" and result["searchBytes"] > 0
        assert "no model or broker" in result["assigned"]["coverage"]
        verdicts = {k: v["verdict"] for k, v in result["assigned"]["samples"].items()}
        expected = dict(none="pass", unsupported="unsupported", trace="instrument").get(failure)
        if failure == "assigned":
            assert verdicts == dict(matching="pass", unrelated="fail") and code == 1
            assert result["assigned"]["samples"]["unrelated"]["reasons"] == ["decision", "final"]
        else:
            assert verdicts == dict(matching=expected, unrelated=expected)
            assert code == dict(none=0, unsupported=1, trace=2)[failure]
    assert pinned == ([] if failure == "rootful" else ["c0ffee"] * 3)
    assert calls == (
        ["info"]
        if failure == "rootful"
        else ["info", "run", "ps"] + (["rm"] if failure == "timeout" else [])
        if failure in ("timeout", "invalid")
        else ["info"] + ["run", "ps"] * 3
    )
