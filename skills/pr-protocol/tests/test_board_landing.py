"""#237: race grants in disposable authorities with no live board, model or forge."""
import fcntl
import os
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from merge_land_harness import H0, _status

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
from landing_fixture import Fleet  # noqa: E402


@pytest.fixture
def fleet(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    fake=tmp_path/"gh"
    fake.write_text("#!/bin/sh\necho '{\"state\":\"MERGED\"}'\n")
    fake.chmod(0o755)
    monkeypatch.setenv("PATH",str(tmp_path)+os.pathsep+os.environ["PATH"])
    return Fleet(tmp_path)


def test_cross_root_fifo_delayed_shutdown_lost_hint(fleet):
    assert "WAKE|a|" in fleet.enqueue(7)
    assert "WAKE|" not in fleet.enqueue(7)
    fleet.enqueue(8)
    fleet.enqueue(9)
    key,m=fleet.launch()
    fleet.run(m,"renew","--generation",key,"--pr","9",rc=1)
    fleet.run(m,"done","--generation",key,"--pr","7","--head",H0)
    assert fleet.read()["phase"]=="stopping"
    assert "WAKE|" not in fleet.run("b","select")
    fleet.run("b","claim","--generation",key,rc=1)
    confirmation=["confirm","--generation",key,"--merger",m,"--execution","exec-"+m]
    fleet.run("b",*confirmation,rc=1)
    assert "WAKE|b|" in fleet.run("a",*confirmation,"--receiver-disabled","--reconciled")
    # A missed hint does not need a second publication.
    assert "WAKE|" not in fleet.run("b","select")
    other,n=fleet.launch()
    assert n!=m and other!=key
    fleet.run(m,"renew","--generation",key,"--pr","7",rc=1)
    fleet.run(n,"done","--generation",other,"--pr","8","--head",H0)
    fleet.run("b","confirm","--generation",other,"--merger",n,"--execution","exec-"+n,"--receiver-disabled","--reconciled")
    assert fleet.read()["pr"]==9
    assert not (fleet.path.parent/"board/merge-turn.json").exists()


def test_one_delegated_batch_stops_at_another_root(fleet):
    for pr in (7,9,8):
        fleet.enqueue(pr)
    generation=fleet.read()["generation"]
    output=fleet.run("a","claim","--generation",generation,"--limit","3")
    assert output.count("LAUNCH|")==1
    assert [x for x in output.splitlines() if x.startswith("BATCH|")]==[f"BATCH|7|{H0}",f"BATCH|9|{H0}"]
    assert fleet.read()["batch"]==[[7,H0],[9,H0]]


def test_expiry_keeps_reservation_and_rejects_late_claim(fleet):
    fleet.enqueue(7)
    lease=fleet.read()
    expiry=lease["until"]
    fleet.enqueue(8)
    assert fleet.read()["until"]==expiry
    fleet.data["landing"]["lease"]["until"]=0
    fleet.save()
    with ThreadPoolExecutor(2) as pool:
        late=pool.submit(fleet.call,"a","claim","--generation",lease["generation"])
        select=pool.submit(fleet.call,"b","select")
        assert late.result().returncode==1
        assert "SKIPPED|a|" in select.result().stdout
    assert fleet.read()["root"]=="b"
    assert [row["pr"] for row in fleet.data["landing"]["queue"]]==[7,8]
    assert fleet.data["roots"]["a"]["prs"]==[7,9]
    assert "SKIPPED|" not in fleet.run("b","select")
    fleet.run("a","ready")
    assert fleet.read()["root"]=="a"


def test_simultaneous_claims_launch_once_and_uncertain_launch_never_expires(fleet):
    fleet.enqueue(7)
    fleet.enqueue(8)
    key=fleet.read()["generation"]
    with ThreadPoolExecutor(2) as pool:
        replies=list(pool.map(lambda _:fleet.call("a","claim","--generation",key),range(2)))
    assert sorted(r.returncode for r in replies)==[0,1]
    assert sum(r.stdout.count("LAUNCH|") for r in replies)==1
    lease=fleet.read()
    lease["until"]=0
    fleet.data["seats"]["a"]["executions"][0]["ended"]="now"
    fleet.save()
    assert "WAKE|" not in fleet.run("b","select")
    assert fleet.read()["phase"]=="launching"
    confirm=["confirm","--generation",key,"--merger",lease["merger"],"--execution","none"]
    fleet.run("b",*confirm,"--receiver-disabled",rc=1)
    assert "WAKE|b|" in fleet.run("b",*confirm,"--receiver-disabled","--reconciled")


@pytest.mark.parametrize("reason",["terminal","frozen","head","reader"])
def test_eligibility_rechecked_before_renew(fleet,reason):
    fleet.enqueue(7)
    key,m=fleet.launch()
    if reason=="head":
        fleet.data["reviews"]["7"]["head"]="b"*40
    elif reason=="reader":
        fleet.data["reviews"]["7"]["readers"]=["missing"]
    else:
        fleet.data["assignments"]["owner-a"][reason]=True if reason=="frozen" else "build"
    fleet.save()
    fleet.run(m,"renew","--generation",key,"--pr","7",rc=1)
    fleet.run(m,"stop","--generation",key)


def test_wrong_owner_no_route_and_other_lane_eligible(fleet):
    fleet.run("owner-b","enqueue","--pr","7","--head",H0,rc=1)
    fleet.data["seats"]["a"]["executions"][0]["session"]=""
    fleet.save()
    assert "WAKE|" not in fleet.enqueue(7)
    assert "WAKE|b|" in fleet.enqueue(8)
    fleet.run("a","guard","--pr","7",rc=1)


def test_stack_dependency_one_drain(fleet):
    fleet.enqueue(7)
    fleet.enqueue(9,"--after","7")
    key,m=fleet.launch()
    fleet.run(m,"done","--generation",key,"--pr","7","--head",H0)
    assert fleet.read()["pr"]==9
    fleet.run(m,"renew","--generation",key,"--pr","9","--head","d"*40,rc=1)
    fleet.run(m,"renew","--generation",key,"--pr","9","--head",H0)


def test_red_mark_requires_matching_issue(fleet):
    p=fleet.path.parent/"board/main-red.json"
    p.parent.mkdir()
    p.write_text('{"issue": 41}')
    fleet.enqueue(7,"--main-red-fix",rc=1)
    assert "WAKE|" not in fleet.enqueue(7)
    fleet.data["assignments"]["owner-b"]["issues"]=[41]
    fleet.plan(8,"owner-b")
    fleet.save()
    assert "WAKE|b|" in fleet.enqueue(8,"--main-red-fix")


def test_standalone_run_refuses_a_concurrent_process(tmp_path,land):
    fd=os.open(tmp_path,os.O_RDONLY)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        proc,out,calls,_=land(as_is=True,status=[_status()])
        assert proc.returncode==1 and "another landing" in out
        assert not any("pr merge" in c for c in calls)
    finally:
        os.close(fd)
    assert land(as_is=True,status=[_status()])[0].returncode==0


@pytest.mark.parametrize("as_is", [True, False])
def test_managed_shell_lands_only_on_verified_grant(fleet,land,as_is):
    fleet.enqueue(7)
    key,m=fleet.launch()
    env=fleet.env(m)
    proc,out,calls,_=land(guard_env=env,as_is=as_is)
    assert proc.returncode==1 and "ADMIT|" in out, out
    assert not any("pr merge " in c or "update-branch" in c for c in calls)
    env["AOS_LANDING_GENERATION"]=key
    proc,out,calls,_=land(guard_env=env,as_is=as_is)
    assert proc.returncode==0,out
    fleet.read()
    effects=fleet.data["effects"].values()
    assert {r["kind"] for r in effects}==({"merge"} if as_is else {"update","merge"})
    assert all(r["state"]=="done" for r in effects)
    assert sum("gh pr merge " in c for c in calls)==1
    assert not any("board merge-turn" in c for c in calls)


def test_uncertain_update_does_not_retry_or_handover(fleet, land):
    fleet.enqueue(7)
    key,m=fleet.launch()
    env=dict(fleet.env(m), AOS_LANDING_GENERATION=key)
    proc,out,calls,_=land(guard_env=env,update=[dict(rc=1,out="network timeout")])
    assert proc.returncode==2 and "uncertain update-branch" in out, out
    assert calls.count("gh pr update-branch 7")==1
    fleet.run(m,"stop","--generation",key)
    fleet.run("a","confirm","--generation",key,"--merger",m,"--execution","exec-"+m,
              "--receiver-disabled","--reconciled",rc=1)
    assert fleet.read()["phase"]=="stopping"


def test_return_to_owner_and_preserve_other_root(fleet):
    fleet.enqueue(7)
    fleet.enqueue(8)
    key,m=fleet.launch()
    out=fleet.run(m,"stop","--generation",key,"--return-owner")
    assert f"RETURN|owner-a|7|{H0}" in out
    assert [r["pr"] for r in fleet.data["landing"]["queue"]]==[8]
    assert "WAKE|b|" in fleet.run("a","confirm","--generation",key,"--merger",m,"--execution","exec-"+m,
                                "--receiver-disabled","--reconciled")


def test_assignment_issue_alone_cannot_bypass_red_main(fleet):
    fleet.data["assignments"]["owner-a"]["issues"]=[41]
    fleet.plan(7,"owner-a")
    fleet.save()
    fleet.enqueue(7)
    key,m=fleet.launch()
    (fleet.path.parent/"board/main-red.json").write_text('{"issue":41}')
    (fleet.path.parent/"gh").write_text("#!/bin/sh\necho '{\"closingIssuesReferences\":[{\"number\":42}]}'\n")
    out=fleet.run(m,"renew","--generation",key,"--pr","7","--head",H0,"--revision",H0,rc=1)
    assert "must close" in out and "effects" not in fleet.data


def test_settled_immediately_after_merge_no_relaunch(fleet):
    fleet.enqueue(7)
    fleet.enqueue(8)
    key,m=fleet.launch()
    out=fleet.run("a","confirm","--merger",m,"--generation",key,"--execution","exec-"+m,
                  "--receiver-disabled","--reconciled")
    assert "WAKE|b|" in out
    assert [r["pr"] for r in fleet.data["landing"]["queue"]]==[8]


def test_pause_of_work_lane_skips_it_even_with_unlaned_merger(fleet):
    fleet.data["seats"]["owner-a"]["lane"]="web"
    fleet.add("director","pr-director")
    fleet.save()
    fleet.enqueue(7)
    fleet.enqueue(8)
    key,m=fleet.launch()
    assert not fleet.data["seats"][m]["lane"]
    proc=subprocess.run([sys.executable,str(SCRIPTS/"aos-fleet.py"),"pause","--lane","web","hold"],
                        env=dict(os.environ,**fleet.env("director")),capture_output=True,text=True)
    assert proc.returncode==0,proc.stdout+proc.stderr
    fleet.run(m,"renew","--generation",key,"--pr","7",rc=1)
    fleet.run(m,"stop","--generation",key)
    out=fleet.run("a","confirm","--merger",m,"--generation",key,"--execution","exec-"+m,
                  "--receiver-disabled","--reconciled")
    assert "WAKE|b|" in out
    assert [r["pr"] for r in fleet.data["landing"]["queue"]]==[7,8]


def test_live_supervisor_keeps_exclusive_shutdown_authority(fleet):
    fleet.enqueue(7)
    fleet.enqueue(8)
    key,m=fleet.launch()
    proof=["confirm","--generation",key,"--merger",m,"--execution","exec-"+m,"--receiver-disabled","--reconciled"]
    for phase in ("active","stopping"):
        assert "live supervisor" in fleet.run("b",*proof,rc=1)
        assert fleet.read()["phase"]==phase
        assert fleet.data["seats"][m]["status"]=="active"
        if phase=="active":
            fleet.run(m,"stop","--generation",key)
    fleet.data["seats"]["a"]["executions"][0]["ended"]="disabled"
    fleet.save()
    assert "WAKE|b|" in fleet.run("b",*proof)


def test_withdraw_parked_work_and_correct_dependencies_at_same_head(fleet):
    fleet.enqueue(7,"--after","99",rc=1)
    fleet.enqueue(7)
    fleet.enqueue(8,"--after","7")
    fleet.enqueue(7,"--after","8",rc=1)
    args=["withdraw","--pr","7","--head",H0]
    fleet.run("b",*args,rc=1)
    fleet.run("owner-a",*args[:-1],"b"*40,rc=1)
    fleet.run("owner-a",*args)
    assert not fleet.read()
    assert fleet.data["landing"]["queue"][0]["after"]==[7]
    assert "WAKE|b|" in fleet.enqueue(8)
    fleet.data["assignments"]["owner-b"]["frozen"]=True
    fleet.save()
    fleet.run("b","withdraw","--pr","8","--head",H0)
    assert not fleet.read() and not fleet.data["landing"]["queue"]


def test_claimed_item_cannot_be_withdrawn(fleet):
    fleet.enqueue(7)
    fleet.launch()
    fleet.run("a","withdraw","--pr","7","--head",H0,rc=1)
    assert fleet.read()["phase"]=="active"


def test_closed_pr_after_merger_loss_returns_to_owner_without_unblocking_dependents(fleet):
    fleet.enqueue(7)
    fleet.enqueue(9,"--after","7")
    fleet.enqueue(8)
    key,m=fleet.launch()
    (fleet.path.parent/"gh").write_text("""#!/bin/sh
echo '{"state":"CLOSED"}'
""")
    out=fleet.run("a","confirm","--merger",m,"--generation",key,"--execution","exec-"+m,
                  "--receiver-disabled","--reconciled")
    assert f"RETURN|owner-a|7|{H0}" in out and "WAKE|b|" in out
    assert [(r["pr"],r["after"]) for r in fleet.data["landing"]["queue"]]==[(9,[7]),(8,[])]


def test_expired_unclaimed_offer_allows_only_unrelated_standalone_merge(fleet):
    fleet.enqueue(7)
    fleet.run("a","guard","--pr","12",rc=1)
    fleet.data["landing"]["lease"]["until"]=0
    fleet.data["roots"]["a"]["issues"]=[41]
    fleet.save()
    (fleet.path.parent/"gh").write_text("""#!/bin/sh
echo '{"closingIssuesReferences":[],"body":"Refs #41"}'
""")
    fleet.run("a","guard","--pr","12",rc=1)
    (fleet.path.parent/"gh").write_text("""#!/bin/sh
echo '{"closingIssuesReferences":[],"body":"Refs #42"}'
""")
    fleet.run("a","guard","--pr","12")
    fleet.run("a","guard","--pr","7",rc=1)


@pytest.mark.parametrize("op", ["select", "ready"])
def test_present_root_can_refresh_its_late_offer_without_another_relay(fleet, op):
    fleet.enqueue(7)
    old = fleet.read()["generation"]
    fleet.data["landing"]["lease"]["until"] = 0
    fleet.save()
    fleet.run("a", "claim", "--generation", old, rc=1)
    result = fleet.run("a", op)
    fresh = fleet.read()["generation"]
    assert old != fresh and "SKIPPED|" not in result
    assert f"WAKE|a|{fresh}" in result
    fleet.run("a", "claim", "--generation", old, rc=1)
    assert "LAUNCH|" in fleet.run("a", "claim", "--generation", fresh)
    assert "WAKE|" not in fleet.run("a", op)


def test_refresh_never_jumps_other_waiting_root(fleet):
    fleet.enqueue(7)
    fleet.enqueue(8)
    fleet.data["landing"]["lease"]["until"] = 0
    fleet.save()
    assert "WAKE|b|" in fleet.run("a", "select")
    assert fleet.read()["root"] == "b"


@pytest.mark.parametrize("change,expected",[
    ("same","PREFLIGHT"),("conflict","RETURN"),("new-head","RETURN"),("policy","RETURN"),
    ("notes","RETURN"),("pending","WAIT"),("failure","RETURN"),("effect","RECONCILE"),("closed","RECONCILE"),
    ("frozen","WAIT"),("red","WAIT"),("unknown","WAIT"),
])
def test_next_merger_is_read_only(fleet,monkeypatch,capsys,change,expected):
    import aos_next
    fleet.enqueue(7)
    generation,m=fleet.launch()
    for k,v in fleet.env(m).items():
        monkeypatch.setenv(k,v)
    monkeypatch.setenv("AOS_LANDING_GENERATION",generation)
    facts=dict(HEAD=H0+" OPEN",FINDINGS="open=none acked=none",READY="yes",SIGNOFF="ci=SUCCESS",
               HOLD="none",CLAIM="none",VERDICT="ok",NOTES="none",mergeable="MERGEABLE",
               revision=fleet.data["reviews"]["7"]["revision"])
    if change=="new-head": facts["HEAD"]="c"*40+" OPEN"
    if change=="closed": facts["HEAD"]=H0+" CLOSED"
    if change=="policy": facts["revision"]="stale"
    if change=="notes": facts["NOTES"]="1 untagged"
    if change=="conflict": facts["mergeable"]="CONFLICTING"
    if change=="unknown": facts["mergeable"]="UNKNOWN"
    if change in ("pending","failure"):
        status="IN_PROGRESS" if change=="pending" else "FAILURE"
        facts.update(READY=f"no ci check suites {status}",
                     SIGNOFF=f"label=yes tag=10 head={H0} state=CURRENT ci=suites {status} checks=[suites={status}] jobs=0")
        owner=fleet.data["seats"]["owner-a"]
        assert aos_next.decide(fleet.data,owner,7,facts)==("WAIT" if change=="pending" else "INVESTIGATE","ci")
    if change=="red": (fleet.path.parent/"board/main-red.json").write_text('{"issue":1234}')
    if change=="effect": fleet.data["effects"]={"e":dict(owner="a",seat=m,state="pending")}
    if change=="frozen": fleet.data["assignments"]["owner-a"]["frozen"]=True
    fleet.save()
    before=fleet.path.read_bytes()
    def observe(*_):
        assert change not in ("effect","frozen")
        return facts
    monkeypatch.setattr(aos_next,"observe",observe)
    aos_next.show(None)
    assert f"NEXT|{expected}|pr=7|" in capsys.readouterr().out
    assert fleet.path.read_bytes()==before


def test_next_rejects_wrong_grant_before_forge(fleet,monkeypatch):
    import aos_next
    import aos_state
    fleet.enqueue(7)
    generation,m=fleet.launch()
    for k,v in fleet.env(m).items():
        monkeypatch.setenv(k,v)
    monkeypatch.setattr(aos_next,"observe",lambda *_:pytest.fail("outside grant"))
    monkeypatch.setenv("AOS_LANDING_GENERATION","stale")
    with pytest.raises(aos_state.Refused): aos_next.show(7)
    monkeypatch.setenv("AOS_LANDING_GENERATION",generation)
    with pytest.raises(aos_state.Refused): aos_next.show(9)
