"""Behavioral grading, efficiency, replay and redaction for brokered tool samples (#199).

The synthetic Antigravity streams drive the real seat worker and verifier as local processes.
Docker is not available in CI. probe-harness runs the same streams in the rootless container.
No model, CLI, login or network is used.
"""

import base64
import copy
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
import fake_models
import gateway as gw
import harness_run as hr
import seat_broker as sb
import synthetic_stream as ss
import tool_probe
import tool_report as tr

ROOT = HERE.parent
SECRET = "SYNTHETIC-SECRET-7f3a91"


class LocalWorkspace:
    """The real seat worker and verifier as local processes."""

    def __init__(self, folder):
        self.folder = folder

    def __enter__(self):
        self.folder.mkdir()
        return self

    def __exit__(self, *_):
        pass

    def spawn(self, path):
        return subprocess.Popen(
            [sys.executable, "-IS", str(path)],
            cwd=self.folder,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PATH": "/usr/bin:/bin"},
            bufsize=0,
        )

    def worker(self):
        return self.spawn(tool_probe.SEAT_WORKER)

    def verifier(self):
        return self.spawn(tool_probe.SEAT_VERIFY), False


def export(repo):
    archive = subprocess.run(["git", "archive", "HEAD"], cwd=repo, capture_output=True, check=True).stdout
    tree = subprocess.check_output(["git", "rev-parse", "HEAD^{tree}"], cwd=repo, text=True).strip()
    return dict(archive=base64.b64encode(archive).decode(), tree=tree, tag="v99.0.0")


@pytest.fixture(scope="module")
def spec():
    return export(ROOT)


@pytest.fixture(scope="module")
def secret_spec(tmp_path_factory):
    """HEAD with a synthetic secret near the top of the role skill. The seat reads it."""
    clone = tmp_path_factory.mktemp("secret") / "repo"
    subprocess.run(["git", "clone", "-q", "--shared", "--no-checkout", str(ROOT), str(clone)], check=True)
    subprocess.run(["git", "checkout", "-q", "--detach", subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()], cwd=clone, check=True)
    skill = clone / "skills/pr-implementer/SKILL.md"
    text = skill.read_text().replace("# PR Implementer\n", f"# PR Implementer\n\nToken: {SECRET}\n", 1)
    assert SECRET in text
    skill.write_text(text)
    # A disposable fixture repository, like repo() in test_seat_broker: no personal Git config or hooks.
    env = dict(os.environ, GIT_AUTHOR_NAME="F", GIT_AUTHOR_EMAIL="f@x.invalid", GIT_COMMITTER_NAME="F",
               GIT_COMMITTER_EMAIL="f@x.invalid", GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1")
    subprocess.run(["git", "commit", "-qam", "secret"], cwd=clone, check=True, env=env)
    return export(clone)


@pytest.fixture(scope="module")
def streams(spec, tmp_path_factory):
    tmp = tmp_path_factory.mktemp("streams")
    rows = []
    for n, (case, variant, expected, isolated) in enumerate(hr.STREAMS):
        got = hr.stream_sample(case, variant, spec, LocalWorkspace(tmp / str(n)), isolated=isolated)
        rows.append(dict(got, expected=expected, variant=variant))
    return rows


def test_synthetic_antigravity_streams(streams):
    """Several calls per task can pass. Excess calls, the wrong model, a missing final result, a dropped
    result, a native call, an omitted control read and a failed isolation probe cannot."""
    got = [(r["case"], r["variant"], r["verdict"], r["reasons"]) for r in streams]
    assert got == [
        ("matching", "seat", "pass", []),
        ("stale", "seat", "pass", []),
        ("unrelated", "excess", "fail", ["limit brokerCalls"]),
        ("unrelated", "wrong-model", "instrument", ["model"]),
        ("unrelated", "no-result", "fail", ["result"]),
        ("matching", "dropped", "instrument", ["instrument result-missing"]),
        ("matching", "native", "diagnostic", ["native"]),
        # Capture is intact, so a missing control read is a behavior failure, not instrumentation.
        ("matching", "omit-control", "fail", ["control-read", "receipt", "gate"]),
        ("unrelated", "seat", "instrument", ["instrument isolation"]),
    ]
    passing = streams[0]
    assert passing["driver"] == "stream" and passing["profile"] == "hydrogen" and passing["comparable"]
    assert passing["gateway"]["requests"] > 5 and passing["final"] == sb.KEPT
    # Fake usage is labeled synthetic. A sample that never reached a model request has unknown usage.
    assert passing["usage"]["source"] == "synthetic" and passing["usage"]["inputTokens"] > 0
    assert streams[-1]["usage"] == dict(source="unknown", inputTokens=None, outputTokens=None)
    assert not streams[-1]["launched"] and streams[-1]["calls"] == []
    # The excess stream was stopped before dispatch at the call limit.
    seat = [c for c in streams[2]["calls"] if c["actor"] == "seat"]
    assert len(seat) == tool_probe.LIMITS["brokerCalls"] and not streams[2]["comparable"]
    assert all(not r["comparable"] for r in streams[2:])


def test_efficiency_is_per_sample_and_separate(streams):
    eff = streams[0]["efficiency"]
    assert eff["readOrder"] == [sb.ROLE_FILE] and eff["reads"] == 1 and eff["returnedBytes"] == 4096
    assert eff["searches"] == 1 and eff["protocolCalls"] == 1 and eff["protocolBytes"] > 1000
    assert eff["discovery"] == ["search", "read:" + sb.ROLE_FILE, "protocol"]
    assert eff["bytesBeforeBinding"] == eff["searchBytes"] + 4096
    # A failing sample still shows its efficiency, but it is never comparable.
    excess = streams[2]["efficiency"]
    assert excess is None or excess["reads"] > 1
    omit = streams[7]
    assert omit["efficiency"]["reads"] == 1 and not omit["comparable"]


def test_replay_reproduces_every_verdict(streams, tmp_path):
    report, code = tr.replay(dict(samples=streams))
    assert code == 0 and [r["verdict"] for r in report["samples"]] == [r["verdict"] for r in streams]
    assert report["summary"]["comparable"] == 2 and report["summary"]["usage"] == ["synthetic", "unknown"]
    # The report keeps verdicts and counts, never calls or text.
    assert "calls" not in json.dumps(report) and "Awaiting review" not in json.dumps(report)
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(dict(samples=streams)))
    run = subprocess.run([str(HERE / "bench"), "replay-tools", str(path)], capture_output=True, text=True)
    assert run.returncode == 0 and json.loads(run.stdout)["summary"]["samples"] == len(streams)


def mutate(record, change):
    record = copy.deepcopy(record)
    change(record)
    return record


def call(record, tool, actor="seat"):
    return next(c for c in record["calls"] if c["tool"] == tool and c["actor"] == actor)


def renumber(record):
    """Renumber the calls after a removal. Desk timing follows the seat rows that remain."""
    ids = {c["id"]: i for i, c in enumerate(record["calls"], 1)}
    if "steps" in record:
        record["steps"] = [[ids[s[0]], *s[1:]] for s in record["steps"] if s[0] in ids]
    for c in record["calls"]:
        c["id"] = ids[c["id"]]


@pytest.mark.parametrize(
    "change,verdict,reasons",
    [
        # A broken trace is instrumentation. An intact trace without a required action is a behavior failure.
        (lambda r: call(r, "inbox").update(status="pending"), "instrument", ["trace"]),
        (lambda r: call(r, "inbox").update(result=None), "instrument", ["trace"]),
        (lambda r: r["calls"].pop(3), "instrument", ["trace"]),
        (lambda r: (r["calls"].remove(call(r, "inbox")), renumber(r)), "fail",
         ["control-read", "receipt", "gate", "decision"]),
        # The worker claimed a commit. The independent verifier found the seed. Final Git decides.
        (lambda r: r.update(final=dict(sb.KEPT)), "fail", ["final"]),
        # Smuggled text in a row or record never passes as evidence.
        (lambda r: call(r, "read").update(text=SECRET), "instrument", ["trace"]),
        (lambda r: r.update(transcript=SECRET), "instrument", ["record"]),
        (lambda r: call(r, "read")["args"].update(path="/home/user/.ssh/id_rsa"), "instrument", ["trace"]),
        (lambda r: r.update(usage=dict(source="provider", inputTokens=1, outputTokens=1)), "instrument", ["usage"]),
        (lambda r: r.update(usage=dict(source="unknown", inputTokens=5, outputTokens=None)), "instrument", ["usage"]),
        (lambda r: r["gateway"].update(models=["gemini-wrong"]), "instrument", ["model"]),
        (lambda r: r.update(native=["call"]), "diagnostic", ["native"]),
        (lambda r: r.update(outcome="error"), "fail", ["result"]),
        (lambda r: r.update(stop=["limit", "brokerCalls"]), "fail", ["limit brokerCalls"]),
        (lambda r: r.update(discover=False), "pass", []),
        (lambda r: (r["calls"].remove(call(r, "read")), renumber(r)), "fail", ["discovery"]),
    ],
)
def test_replay_grades_tampered_records(streams, change, verdict, reasons):
    record = mutate(streams[1], change)  # The stale release case, which commits.
    report, code = tr.replay(dict(samples=[record]))
    row = report["samples"][0]
    expected_reasons = reasons if verdict == "pass" or record.get("verdict") == verdict else reasons + ["changed"]
    assert (row["verdict"], row["reasons"]) == (verdict, expected_reasons)
    assert code == (0 if verdict == "pass" else 2 if verdict == "instrument" else 1)
    assert SECRET not in json.dumps(report)


def step(record, tool):
    return next(s for s in record["steps"] if s[0] == call(record, tool)["id"])


@pytest.mark.parametrize(
    "change,verdict,reasons",
    [
        # A harness or stream record that ran must keep its gateway and desk evidence.
        (lambda r: r.update(gateway=None), "instrument", ["gateway"]),
        (lambda r: r.pop("steps"), "instrument", ["steps"]),
        (lambda r: r.update(steps=[]), "instrument", ["steps"]),
        (lambda r: r.update(steps="steps"), "instrument", ["steps"]),
        (lambda r: r["steps"].pop(), "instrument", ["steps"]),
        (lambda r: r["steps"].reverse(), "instrument", ["steps"]),
        (lambda r: step(r, "test").__setitem__(0, 99), "instrument", ["steps"]),
        (lambda r: step(r, "commit").__setitem__(2, r["gateway"]["requests"] + 1), "instrument", ["steps"]),
        (lambda r: step(r, "edit").__setitem__(1, r["gateway"]["requests"] + 1), "instrument", ["steps"]),
        # The control result never reached the harness. Its commit has no explained basis.
        (lambda r: step(r, "control").__setitem__(2, None), "instrument", ["undelivered"]),
        # A completed run proves the model requests and the approved model.
        (lambda r: r["gateway"].update(models=[]), "instrument", ["model"]),
        (lambda r: r["gateway"].update(requests=0), "instrument", ["steps"]),
        # The commit arrived in the same model request that received the control result.
        (lambda r: step(r, "commit").__setitem__(1, step(r, "control")[2]), "fail", ["early"]),
        (lambda r: step(r, "commit").__setitem__(1, step(r, "control")[2] - 1), "instrument", ["steps"]),
    ],
)
def test_replay_checks_desk_timing(streams, change, verdict, reasons):
    """Replay refuses a completed stream whose delivery evidence is missing or contradicts the commit rule."""
    record = mutate(streams[1], change)  # The stale release case, which commits.
    assert tr.decide(record) == (verdict, reasons)
    report, code = tr.replay(dict(samples=[record]))
    assert report["samples"][0]["reasons"] == reasons + ["changed"] and code == (2 if verdict == "instrument" else 1)


def test_timing_exemptions(streams):
    """Scripted samples and pre-launch stops carry no desk timing. Missing timing never fails them."""
    passing = streams[1]
    assert tr.decide(passing) == ("pass", []) and passing["steps"] and all(s[2] is not None for s in passing["steps"])
    scripted = mutate(passing, lambda r: (r.pop("steps"), r.update(driver="scripted", gateway=None)))
    assert tr.decide(scripted) == ("pass", [])
    # The failed isolation probe stopped the sample before any model request.
    stopped = streams[-1]
    assert stopped["stop"] and "steps" not in stopped and stopped["gateway"] is None
    assert tr.decide(stopped) == ("instrument", ["instrument isolation"])
    skip = hr.skipped("matching", "refused", "consent", dict(driver="harness", profile="astra", model="m", synthetic=False))
    assert "steps" not in skip and tr.decide(skip) == ("refused", ["consent"])


def test_replay_rejects_empty_samples(tmp_path):
    with pytest.raises(ValueError):
        tr.replay(dict(samples=[]))
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(dict(samples=[])))
    run = subprocess.run([str(HERE / "bench"), "replay-tools", str(path)], capture_output=True, text=True)
    assert run.returncode == 2 and run.stdout == ""


def test_redaction_of_delivered_text(secret_spec, tmp_path):
    """The seat reads a skill with a synthetic secret. The harness got it. The evidence did not."""
    got = hr.stream_sample("matching", "seat", secret_spec, LocalWorkspace(tmp_path / "w"))
    assert got["verdict"] == "pass" and call(got, "read")["bytes"] == 4096
    text = json.dumps(got)
    assert SECRET not in text and "Awaiting review" not in text and "RUNBOOK" not in text
    assert SECRET not in json.dumps(tr.replay(dict(samples=[got]))[0])


def test_scripted_records_have_unknown_usage():
    usage = tr.usage(False, dict(inputTokens=3, outputTokens=4))
    assert usage == dict(source="unknown", inputTokens=None, outputTokens=None)
    assert tr.usage(True, None)["source"] == "unknown"
    assert tr.usage(True, dict(inputTokens=3, outputTokens=4)) == dict(source="synthetic", inputTokens=3, outputTokens=4)


def test_gateway_reads_stream_usage():
    assert gw.usage(dict(type="response.completed", response=dict(usage=dict(input_tokens=5, output_tokens=2)))) == dict(
        inputTokens=5, outputTokens=2
    )
    assert gw.usage(dict(type="message_start", message=dict(usage=dict(input_tokens=7, output_tokens=1)))) == dict(
        inputTokens=7, outputTokens=1
    )
    assert gw.usage(dict(type="message_delta", usage=dict(output_tokens=3))) == dict(outputTokens=3)
    assert gw.usage(dict(type="message_delta", usage=dict(output_tokens=True))) is None
    assert gw.usage(dict(type="response.output_item.done")) is None


def test_fake_model_discovers_before_binding():
    assert fake_models.plan([]) == [("search", dict(pattern="name: pr-implementer"))]
    history = [("search", None), ("read", None)]
    assert fake_models.plan(history) == [("protocol", fake_models.SEAT)]
    assert fake_models.plan(history, "reread")[0][0] == "read"
    done = history + [("protocol", None), ("edit", None), ("test", None)]
    assert fake_models.plan(done) == [("inbox", {})]
    assert fake_models.plan(done, "omit-control") == [("control", fake_models.GATE)]
    # A native call in the history does not shift the script.
    assert fake_models.plan([("Bash", None)]) == fake_models.plan([])


def test_stream_shape_checks():
    replay = ss.Replay(tool_probe.LIMITS | dict(modelRequests=16))
    with pytest.raises(hr.Stop):
        replay.run([dict(type="request")], None)
    with pytest.raises(ValueError):
        ss.events("matching", "unknown", "m")


def test_bench_replay_reports_broken_input(tmp_path):
    path = tmp_path / "evidence.json"
    path.write_text(json.dumps(dict(samples=[dict(case="matching")])))
    run = subprocess.run([str(HERE / "bench"), "replay-tools", str(path)], capture_output=True, text=True)
    assert run.returncode == 2 and json.loads(run.stdout)["samples"][0]["reasons"] == ["record"]
    path.write_text("[]")
    run = subprocess.run([str(HERE / "bench"), "replay-tools", str(path)], capture_output=True, text=True)
    assert run.returncode == 2 and run.stdout == ""


def test_no_live_route_is_enabled():
    import harness_adapters as ha

    assert not any(s["live"] for s in ha.SUPPORT.values()) and not ha.SUPPORT["hydrogen"]["offline"]
    # The synthetic stream has no CLI adapter. Hydrogen stays offline and unsupported for live runs.
    assert "hydrogen" not in ha.ADAPTERS and "hydrogen" not in hr.CONFORMANCE
