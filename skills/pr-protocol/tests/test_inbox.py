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


def grant(tmp_path):
    """Run the actual merger instead of asking an unregistered director to land (#237)."""
    from landing_fixture import Fleet

    prior = aos_state.read()
    demo = Fleet(tmp_path)
    demo.data.update(fleet=prior["fleet"], epoch=prior["epoch"])
    if "inbox" in prior:
        demo.data["inbox"] = prior["inbox"]
    demo.save()
    demo.enqueue(7)
    generation, merger = demo.launch()
    return dict(demo.env(merger), AOS_LANDING_GENERATION=generation)


@pytest.mark.parametrize("action", ["pause", "commit", "push", "merge"])
def test_land(fleet, tmp_path, land, action):
    args = ("pause",) if action == "pause" else ("hold", "--action", action)
    fleet("d", *args, "--issue", 41, "stop")

    def run(**kw):
        p, out, calls, _ = land(guard_env=grant(tmp_path), cwd=tmp_path, **kw)
        assert p.returncode == 1 and "blocked|1" in out, out
        assert not any("pr merge " in line for line in calls)
        return sum("pr update-branch " in line for line in calls)

    if action == "merge":
        assert run(links=[[42], [41]]) == 1
    else:
        assert run() == 0
        assert run(body="Closes #41 and fixes #42", links=[[42]]) == 0
        # A lost response now needs reconciliation before any retry.
        p, out, calls, _ = land(guard_env=grant(tmp_path), cwd=tmp_path, body="", links=[[42], [41]],
                                 update=[{"rc": 1, "out": "network"}])
        assert p.returncode == 2 and "uncertain update-branch" in out, out
        assert sum("pr update-branch " in line for line in calls) == 1
        assert not any("pr merge " in line for line in calls)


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


def test_continuation(fleet, tmp_path, monkeypatch):
    # Own checkout: the loader must not read the model setup of the checkout that holds the scripts (#209).
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", repo], check=True)
    monkeypatch.chdir(repo)
    f = fleet
    f("c", "send", "--seat", "i", "--key", "brief", "persistent")
    f("c", "send", "--seat", "i", "--notify-ack", "done")
    f("i", "inbox")
    assert "PENDING|c|" in f("i", "ack", 1, 2)
    assert "PENDING|" not in f("i", "ack", 2)
    f("c", "send", "--seat", "i", "unseen")
    old = f.actors["i"]["AOS_EXECUTION"]
    f("i", "continue", "--seat", "i", "--execution", old, "--routing-verified", script="aos_seats.py")
    f("i", "inbox", rc=1)
    f.actors["i"]["AOS_EXECUTION"] = aos_binding.active(aos_state.read()["seats"]["i"])["id"]
    f("i", "ack", 1, rc=1)
    f("d", "pause", "--lane", "web", "stop")
    policy = repo / ".aos-pr-skills/config/config.json"
    policy.parent.mkdir(parents=True)
    policy.write_text('{"schema": 1}')
    out = f("i", "pr-implementer", "--seat", "i", "--recover", script="aos-read-protocol.py", rc=1)
    assert "SETUP|missing-machine|stop|" in out and "persistent" not in out
    policy.unlink()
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
    assign("pr-reviewer", rc=1)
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
    assert f"PENDING|c|{f.actors['c']['AOS_EXECUTION']}|status=1,3\n" in out
    assert f"PENDING|d|{f.actors['d']['AOS_EXECUTION']}|status=2\n" in out
    assert "acknowledged=1" in f("c", "status", 1)
    assert "acknowledged=1" in f("d", "status", 2)
    assert not f("d", "list", "--tree")
    assert "PENDING" not in f("i", "ack", 1, 2, 3, 4)


def test_truncated_final_links(fleet, land, tmp_path):
    p, out, calls, _ = land(
        guard_env=grant(tmp_path), cwd=tmp_path, links=[[42], list(range(1, 101))]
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
    skills=S.parents[1]
    entry=(skills/"pr-work-on-issue"/"SKILL.md").read_text()
    assert "admit item" in entry and "pr-owner" in entry
    build=(skills/"pr-owner"/"references"/"build.md").read_text()
    assert build.index("aos-claim-issue.py") < build.index("bind-pr") < build.index("Assign one pr-implementer")


@pytest.mark.parametrize("action", ["push", "merge"])
def test_mixed_links(fleet, tmp_path, land, action):
    fleet("d", "hold", "--action", action, "--issue", 41, "wait")
    p, out, calls, _ = land(
        guard_env=grant(tmp_path), cwd=tmp_path,
        body="Closes #42\nRefs: #43, #44, and #41", links=[[42]],
    )
    assert p.returncode == 1 and "blocked|1" in out, out
    assert not any("pr merge " in c for c in calls)
    assert sum("pr update-branch " in c for c in calls) == int(action == "merge")


def test_switch_fleet_pause_bit(fleet, tmp_path):
    def paused():
        return fleet("d","paused",script="aos-fleet.py",AOS_AGENT="",AOS_EXECUTION="").strip()
    fleet("d","pause","--lane","web","wait")
    assert paused()=="PAUSED|no"
    fleet("d","pause","--fleet","wait")
    assert paused()=="PAUSED|yes"
    fleet("d","resume","--fleet","--id",2,"--owner-confirmed")
    assert paused()=="PAUSED|no"
    (tmp_path/"fleet").mkdir(exist_ok=True)
    (tmp_path/"fleet/director.md").write_text("## State\npaused: yes\n")
    assert paused()=="PAUSED|yes"


def test_receiver_reconciliation(fleet, tmp_path):
    # Continuing lane, closed PR, review still in progress and unused assignment.
    gh = tmp_path / "gh"
    gh.write_text("""#!/bin/sh
case "$3" in
7) echo '{"number":7,"state":"MERGED"}' ;;
8) echo '{"number":8,"state":"OPEN"}' ;;
*) echo '{"state":"CLOSED"}' ;;
esac
""")
    gh.chmod(0o755)
    def inventory(actor, *args, rc=0):
        return fleet(actor,"inventory",*args,script="aos_seats.py",rc=rc, PATH=f"{tmp_path}:{os.environ['PATH']}")
    request=("assign","pr-implementer","--parent","c","--request","unused","--pr",9)
    unused=fleet("c",*request,script="aos_seats.py").strip().split("|")[1]
    with aos_state.transaction() as data:
        seats=data["seats"]
        for sid in ("r","i","m"):
            seats[sid]["executions"][-1]["thread"]="private-"+sid
        seats["r"]["prs"]=[8]
    before=aos_state.path().read_bytes()
    out=inventory("d")
    assert "active=5|assigned=1|completed=0" in out and "private-" not in out
    assert "work=no-open-pr|next=pending" in inventory("d","--seat","i")
    assert "work=open|next=verify" in inventory("d","--seat","r")
    assert "work=supervisor|next=verify" in inventory("d","--seat","m")
    assert "work=unknown|next=pending" in inventory("c","--seat",unused)
    assert "|execution=-|last=-|ended=-|paused=-|" in inventory("c","--seat",unused)
    live=fleet.actors["r"]["AOS_EXECUTION"]
    assert f"|execution={live}|last={live}|ended=-|" in inventory("d","--seat","r")
    assert "RECEIVER|r|" not in inventory("c")
    inventory("c","--seat","r",rc=1)
    inventory("i",rc=1)
    assert aos_state.path().read_bytes()==before
    notice=fleet("d","pause","--lane","web","stop")
    assert f"PENDING|{unused}|-" in notice and "WAKE" not in notice
    assert "|paused=1|" in inventory("d","--seat",unused)
    assert "LANE|1" in fleet("c","inbox")
    fleet("c","guard","--monitor",script="aos_seats.py",rc=1)
    fleet("d","resume","--lane","web","--id",1)
    assert "|paused=-|" in inventory("d","--seat",unused)
    fleet("c","guard","--monitor",script="aos_seats.py")
    with aos_state.transaction() as data:
        data["seats"]["r"]["executions"][-1]["thread"]="private-i"
    assert "route=ambiguous" in inventory("d","--seat","i")
    notice=fleet("d","pause","--fleet","stop")
    assert "PENDING|i|" in notice and "VERIFY|m|" in notice and "private-" not in notice
    fleet("d","abandon","--seat","i","--dispatch-disabled",script="aos_seats.py",rc=1)
    fleet("d","abandon","--seat",unused,"--dispatch-disabled",script="aos_seats.py")
    fleet("d","resume","--fleet","--id",3,"--owner-confirmed")
    fleet("c",*request,script="aos_seats.py",rc=1)
    fleet("c","end","--seat","c",script="aos_seats.py",rc=1)
    fleet("d","retire","--seat","i","--execution",fleet.actors["i"]["AOS_EXECUTION"],"--receiver-disabled",script="aos_seats.py")
    fleet("c","end","--seat","c",script="aos_seats.py")
    assert "completed=3" in inventory("d")
    assert "operator-retired" in fleet("d","show","--seat","i",script="aos_seats.py")
    old=fleet.actors["i"]["AOS_EXECUTION"]
    assert f"|execution=-|last={old}|ended=operator-retired|" in inventory("d","--seat","i")
    with aos_state.transaction() as data:
        run=dict(data["seats"]["i"]["executions"][0],id="e-imported",ended="2026-12-13T00:00:00Z",reason="upgrade")
        data["seats"]["imp"]=dict(data["seats"]["i"],id="imp",status="assigned",executions=[run])
    row=inventory("d","--seat","imp")
    assert "|execution=-|last=e-imported|ended=upgrade|" in row
    last=row.split("|last=")[1].split("|")[0]
    fleet("d","retire","--seat","imp","--execution",last,"--receiver-disabled",script="aos_seats.py")
    assert "RECEIVER|r|" in inventory("d")
    delivered = fleet("d","send","--fleet","hello")
    assert not any(f"|{sid}|" in delivered for sid in ("i","c",unused))


def test_receiver_pages_and_pause_for_future_binding(fleet):
    with aos_state.transaction() as data:
        for i in range(12):
            data["seats"][str(i)] = dict(data["seats"]["i"],id=str(i),executions=[],status="assigned",prs=[])
    page=fleet("c","inventory",script="aos_seats.py")
    assert page.count("RECEIVER|")==10
    cursor=page.split("MORE|--after ")[1].strip()
    tail=fleet("c","inventory","--after",cursor,script="aos_seats.py")
    assert tail.count("RECEIVER|")==4 and "MORE|" not in tail
    row=lambda: fleet("d","inventory","--seat","0",script="aos_seats.py")
    seat_stop=fleet("d","pause","--seat","0","stop")
    lane_stop=fleet("d","pause","--lane","web","stop")
    fleet_stop=fleet("d","pause","--fleet","stop")
    ids=[int(x.split("|")[1]) for x in (seat_stop,lane_stop,fleet_stop) for x in [x.splitlines()[0]]]
    assert ids==sorted(ids) and f"|paused={ids[0]}|" in row()
    fleet("d","resume","--seat","0","--id",ids[0])
    assert f"|paused={ids[1]}|" in row()
    fleet("d","resume","--fleet","--id",ids[2],"--owner-confirmed")
    assert f"|paused={ids[1]}|" in row()
    with aos_state.transaction() as data:
        seat=data["seats"]["0"]
        run=aos_binding.start(data,seat,aos_binding.runtime(os.environ),{})
    fleet.actors["0"]=dict(AOS_AGENT="0",AOS_EXECUTION=run["id"],AOS_SKILL=seat["skill"])
    assert f"LANE|{ids[1]}|" in fleet("0","inbox")
    fleet("0","check","--action","push",rc=1)


def test_director_pause_sources(fleet, tmp_path):
    def sources(actor="d", rc=0, **env):
        return fleet(actor, "paused", "--sources", script="aos-fleet.py", rc=rc, **env).strip()

    state = tmp_path / "fleet/director.md"
    state.parent.mkdir(exist_ok=True)
    state.write_text("## State\npaused: no\n## Log\npaused: yes\n")
    assert sources() == "PAUSED|no|legacy=no|fleet=-"
    fleet("d", "pause", "--lane", "web", "park")
    fleet("d", "pause", "--fleet", "wait")
    assert sources() == "PAUSED|yes|legacy=no|fleet=2"
    assert sources("c", 1).startswith("REFUSED|")
    assert sources(rc=1, AOS_EXECUTION="").startswith("REFUSED|")
    state.write_text("## State\npaused: yes\n")
    assert sources() == "PAUSED|yes|legacy=yes|fleet=2"
    fleet("d", "resume", "--fleet", "--id", 2, "--owner-confirmed")
    assert sources() == "PAUSED|yes|legacy=yes|fleet=-"
    assert "fleet/director.md" in fleet("d", "check", rc=1)
    fleet("d", "pause", "--fleet", "again")
    fleet("d", "resume", "--fleet", "--id", 2, "--owner-confirmed", rc=1)
    assert sources() == "PAUSED|yes|legacy=yes|fleet=4"
    state.write_text("## State\npaused: no\n")
    fleet("d", "resume", "--fleet", "--id", 4, "--owner-confirmed")
    assert sources() == "PAUSED|no|legacy=no|fleet=-"
    assert "blocked|1|lane" in fleet("c", "check", rc=1)
    state.write_bytes(b"\xff")
    assert sources(rc=2).startswith("INSTRUMENT|")
