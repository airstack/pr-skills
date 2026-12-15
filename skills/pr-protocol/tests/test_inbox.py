"""Exercise the installed CLIs in a disposable multi-seat fleet."""

import json
import os
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

S = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(S))
import aos_state
import aos_binding


@pytest.fixture
def fleet(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("AOS_DIR", str(tmp_path))
    monkeypatch.setenv("AOS_RUNTIME", "unknown")
    monkeypatch.setenv("AOS_T3", "1")
    aos_state.init("example/example", "test")
    actors = {}
    with aos_state.transaction() as d:
        for sid, role, parent, lane, prs, issues in [
            ("d", "director", None, None, [], []),
            ("c", "coordinator", "d", "web", [7, 8], [7, 9]),
            ("i", "implementer", "c", "web", [7], [9]),
            ("r", "review-owner", "d", "ops", [7], []),
            ("m", "coordinator", "d", "ops", [7], []),
        ]:
            seat = dict(
                id=sid,
                parent=parent,
                skill="pr-" + role,
                lane=lane,
                mode="board" if role == "coordinator" else "role",
                scope={},
                prs=prs,
                issues=issues,
                status="active",
                fleet=d["fleet"],
                executions=[],
            )
            d["seats"][sid] = seat
            run = aos_binding.start(d, seat, aos_binding.runtime(os.environ), {})
            actors[sid] = dict(AOS_AGENT=sid, AOS_SKILL=seat["skill"], AOS_EXECUTION=run["id"])

    def call(actor, *args, rc=0, script=None, **env):
        cmd = script or (
            "aos-fleet.py" if args[0] in ("pause", "resume", "hold", "release", "check") else "aos-message.py"
        )
        p = subprocess.run(
            [sys.executable, S / cmd, *map(str, args)],
            env={**os.environ, **actors[actor], **env},
            capture_output=True,
            text=True,
        )
        if rc is None:
            return p.returncode
        assert p.returncode == rc, (args, p.stdout, p.stderr)
        return p.stdout + p.stderr

    call.actors = actors
    return call


def test_replacement_and_observation(fleet):
    f = fleet
    assert not f("i", "inbox")
    assert "SENT|1" in f("c", "send", "--seat", "i", "--key", "brief", "old")
    assert "old" in f("c", "inbox", "--seat", "i")
    assert "pending" in f("c", "status", 1)
    f("i", "ack", 1, rc=1)
    assert "old" in f("i", "inbox")
    assert "read" in f("c", "status", 1)

    def replace(body):
        return f("c", "send", "--seat", "i", "--key", "brief", "--replace", 1, body, rc=None)

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(replace, ["fresh 1", "fresh 2"])) == [0, 1]
    f("i", "ack", 1, rc=1)
    assert "superseded" in f("c", "status", 1)
    inbox = f("i", "inbox")
    assert "fresh" in inbox and "old" not in inbox
    f("i", "ack", 2)
    f("i", "ack", 2)
    assert not f("i", "inbox")
    assert "fresh" in f("i", "inbox", "--all")
    f("c", "clear", 1, rc=1)
    f("c", "clear", 2)
    assert "CLEARED|3" in f("i", "inbox")


def test_scoped_controls(fleet):
    f = fleet
    f("c", "pause", "--pr", 7, "stop")
    f("c", "guard", "--monitor", script="aos_seats.py")
    f("c", "check", "--pr", 8, "--issue", 7)
    f("c", "check", "--pr", 7, rc=1)

    def assign(pr, rc):
        f(
            "c",
            "assign",
            "pr-implementer",
            "--pr",
            pr,
            "--parent",
            "c",
            "--request",
            "r" + str(pr),
            script="aos_seats.py",
            rc=rc,
        )

    assign(7, 1)
    assign(8, 0)
    f("c", "clear", 1, rc=1)
    f("m", "resume", "--pr", 7, "--id", 1, rc=1)
    f("c", "resume", "--pr", 7, "--id", 1)
    f("c", "hold", "--issue", 9, "--action", "commit", "wait")
    f("c", "check", "--pr", 8, "--issue", 7, "--action", "commit")
    f("c", "check", "--pr", 8, "--action", "commit", rc=1)
    f("i", "check", "--action", "commit", rc=1)
    f("i", "check", "--action", "push")
    f("d", "pause", "--fleet", "quota")
    f("d", "resume", "--fleet", "--id", 4, rc=1)
    f("i", "check", "--action", "push", rc=1)
    f("d", "resume", "--fleet", "--id", 4, "--owner-confirmed")
    f("i", "check", "--action", "commit", rc=1)
    f("d", "release", "--issue", 9, "--action", "commit", "--id", 3)
    f("i", "check", "--action", "commit")


@pytest.mark.parametrize("action", ["pause", "commit", "push", "merge"])
def test_land(fleet, tmp_path, land, action):
    args = ("pause",) if action == "pause" else ("hold", "--action", action)
    fleet("d", *args, "--issue", 41, "stop")

    def run(**kw):
        p, out, calls, _ = land(guard_env=dict(**fleet.actors["d"], GH_REPO="example/example"), cwd=tmp_path, **kw)
        assert p.returncode == 1 and "blocked|1" in out, out
        assert not any("pr merge " in line for line in calls)
        return sum("pr update-branch " in line for line in calls)

    if action == "merge":
        assert run(links=[[42], [41]]) == 1
    else:
        assert run() == 0
        assert run(body="Closes #41 and fixes #42", links=[[42]]) == 0
        assert run(body="", links=[[42], [41]], update=[{"rc": 1, "out": "network"}]) == 1


def test_commit(fleet, tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], text=True)

    git("init", "-q")
    git("config", "user.email", "test@example.org")
    git("config", "user.name", "Test")
    (tmp_path / "hello").write_text("hello")
    git("add", "hello")
    fleet("c", "hold", "--pr", 7, "--action", "commit", "wait")

    def commit(rc):
        return fleet("i", "commit", 7, "-m", "hello", script="aos_events.py", AOS_TELEMETRY="shadow", rc=rc)

    assert "blocked|1" in commit(1)
    assert git("diff", "--cached", "--name-only").strip() == "hello"
    fleet("c", "release", "--pr", 7, "--id", 1, "--action", "commit")
    commit(0)
    assert "AOS-Seat-Session" in git("log", "-1", "--format=%B")


def test_continuation(fleet):
    f = fleet
    f("c", "send", "--seat", "i", "--key", "brief", "persistent")
    f("c", "send", "--seat", "i", "--notify-ack", "done")
    f("i", "inbox")
    assert "WAKE|c|" in f("i", "ack", 1, 2)
    assert "WAKE|" not in f("i", "ack", 2)
    f("c", "send", "--seat", "i", "unseen")
    old = f.actors["i"]["AOS_EXECUTION"]
    f("i", "continue", "--seat", "i", "--execution", old, "--routing-verified", script="aos_seats.py")
    f("i", "inbox", rc=1)
    f.actors["i"]["AOS_EXECUTION"] = aos_binding.active(aos_state.read()["seats"]["i"])["id"]
    f("i", "ack", 1, rc=1)
    f("d", "pause", "--lane", "web", "stop")
    out = f("i", "pr-implementer", "--seat", "i", "--recover", script="aos-read-protocol.py")
    assert "persistent" in out and "unseen" in out and "  done" not in out and "LANE|4" in out
    f("i", "ack", 1, 3, 4)
    assert not f("i", "inbox")
    f("c", "guard", "--monitor", script="aos_seats.py", rc=1)
    assert "LANE|4" in f("i", "inbox", "--all")


def test_late_join_and_visibility(fleet):
    f = fleet
    f("c", "send", "--pr", 7, "--key", "brief", "PR")
    f("c", "send", "--issue", 7, "--key", "brief", "Issue")
    f("m", "send", "--pr", 7, "--key", "brief", "--replace", 1, "bad", rc=1)
    f("m", "inbox", "--seat", "i", rc=1)
    f("i", "send", "--seat", "r", "bad", rc=1)
    f("c", "send", "--fleet", "bad", rc=1)
    f("c", "send", "--pr", 7, "--key", "pause", "bad", rc=1)
    f("d", "pause", "--fleet", "--fleet", "bad", rc=2)
    f("d", "send", "--pr", 7, "--lane", "web", "bad", rc=2)
    f("c", "send", "--lane", "web", "transient")
    f("c", "assign", "pr-implementer", "--parent", "c", "--request", "join", "--pr", 7, script="aos_seats.py")
    new = aos_state.read()["requests"]["join"]["id"]
    observed = f("c", "inbox", "--seat", new)
    assert "PR|1" in observed and "Issue" not in observed and "transient" not in observed
    assert new in f("c", "status", "--children", "--pending")
    f("i", "send", "--seat", "c", "question")
    f("d", "list", "--tree")
    assert "pending" in f("i", "status", 4)
    f("i", "end", "--seat", "i", script="aos_seats.py")
    assert "ended" in f("c", "status", 1)
    f("c", "send", "--seat", "i", "bad", rc=1)


def test_cancel_and_paging(fleet, tmp_path):
    f = fleet
    body = "a\r\nSENT|123\nline\n"
    path = tmp_path / "msg"
    path.write_bytes(body.encode())
    f("c", "send", "--seat", "i", "--body-file", path)
    assert json.loads(f("i", "inbox", "--json"))["items"][0]["body"] == body
    assert "\n  SENT|123" in f("i", "inbox")
    f("c", "cancel", 1)
    assert "CANCELLED|2" in f("i", "inbox") and "SENT" not in f("i", "inbox")
    f("i", "ack", 2)
    f("c", "send", "--seat", "i", "stale")
    f("c", "cancel", 3)
    assert not f("i", "inbox")
    f("c", "send", "--seat", "i", "--key", "brief", "old")
    f("i", "inbox")
    f("c", "send", "--seat", "i", "--key", "brief", "--replace", 5, "new")
    f("c", "clear", 6)
    assert "CLEARED|7" in f("i", "inbox")
    for n in range(10):
        f("c", "send", "--seat", "i", str(n))
    f("c", "pause", "--seat", "i", "halt")
    page = json.loads(f("i", "inbox", "--json"))
    assert page["items"][0]["id"] == 18 and len(page["items"]) == 10
    f("i", "ack", 18, 17, rc=1)
    assert "read=1" in f("c", "status", 18)
    assert "SEAT|17" in f("i", "inbox", "--after", *page["more"])


def test_authority_loss(fleet, tmp_path):
    fleet("d", "pause", "--fleet", "stop")
    with aos_state.transaction() as data:
        data["epoch"] += 1
    fleet("i", "check", rc=2)
    (tmp_path / "inbox.sqlite3").unlink()
    fleet("d", "send", "--fleet", "lost", rc=2)
    fleet("i", "inbox", rc=2)


def test_ack_races_replace(fleet):
    f = fleet
    f("c", "send", "--seat", "i", "--key", "brief", "old")
    f("i", "inbox")
    with ThreadPoolExecutor(2) as pool:
        ack = pool.submit(f, "i", "ack", 1, rc=None)
        f("c", "send", "--seat", "i", "--key", "brief", "--replace", 1, "current")
        assert ack.result() in (0, 1)
    assert "pending=1" in f("c", "status", 2)
    assert "current" in f("i", "inbox")
    f("i", "ack", 1, rc=1)


def test_dispatch_work_targets(fleet):
    f = fleet

    def assign(role, *args, rc=0):
        return f("c", "assign", role, "--parent", "c", "--request", "child", *args, script="aos_seats.py", rc=rc)

    assign("pr-implementer", rc=1)
    f("c", "pause", "--issue", 9, "stop")
    assign("pr-review-subagent", rc=1)
    work = ["--pr", 7, "--issue", 7, "--issue", 9]
    assign("pr-implementer", *work, rc=1)
    f("c", "resume", "--issue", 9, "--id", 1)
    child = assign("pr-implementer", *work).strip().split("|")[1]
    f("c", "hold", "--issue", 9, "--action", "push", "stop")
    assert "ISSUE|3" in f("c", "inbox", "--seat", child)
    f("c", "pause", "--seat", child, "stop")
    assign("pr-implementer", *work, rc=1)


def test_receipts_route_only_requested_ids(fleet):
    f = fleet
    for sender in ["c", "d", "c"]:
        f(sender, "send", "--seat", "i", "--notify-ack", "question")
    f("c", "send", "--seat", "i", "ordinary")
    f("i", "inbox")
    out = f("i", "ack", 1, 2, 3, 4)
    assert f"WAKE|c|{f.actors['c']['AOS_EXECUTION']}|status=1,3\n" in out
    assert f"WAKE|d|{f.actors['d']['AOS_EXECUTION']}|status=2\n" in out
    assert "acknowledged=1" in f("c", "status", 1)
    assert "acknowledged=1" in f("d", "status", 2)
    assert not f("d", "list", "--tree")
    assert "WAKE" not in f("i", "ack", 1, 2, 3, 4)


def test_truncated_final_links(fleet, land, tmp_path):
    p, out, calls, _ = land(
        guard_env=dict(**fleet.actors["d"], GH_REPO="example/example"), cwd=tmp_path, links=[[42], list(range(1, 101))]
    )
    assert p.returncode == 2 and "truncated" in out, out
    assert not any("pr merge " in line for line in calls)


def test_merger_batch_uses_each_mapping(fleet):
    f = fleet
    with aos_state.transaction() as data:
        merger = data["seats"]["i"]
        merger.update(skill="pr-merger", scope={"pr": 7, "issue": 41}, issues=[41])
    f.actors["i"]["AOS_SKILL"] = "pr-merger"
    f("i", "track", "--pr", 8, "--issue", 42, script="aos_seats.py")
    f("d", "hold", "--issue", 41, "--action", "merge", "hold")
    f("i", "check", "--pr", 7, "--issue", 42, "--action", "merge", rc=1)
    f("i", "check", "--pr", 8, "--issue", 42, "--action", "merge")
    f("i", "check", "--pr", 8, "--action", "merge", rc=1)


def test_standalone_claim_precedes_pr_assignment():
    build = (S.parents[1] / "pr-work-on-issue" / "SKILL.md").read_text().split("## Build\n")[1]
    before, after = build.split("aos-claim-issue.py", 1)
    assert "aos-fleet.py check --issue" in before and "implementer" not in before
    assert "Assign a separate `pr-implementer` seat with" in after and "--pr <pr> --issue <n>" in after
