"""#237: race grants in disposable authorities with no live board, model or forge."""
import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from merge_land_harness import H0, _status

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import aos_review as review  # noqa: E402


class Fleet:
    def __init__(self, path):
        self.path = path/"fleet.json"
        self.data = dict(schema=1,epoch=1,fleet="demo",primary="box",machine="box1",repository="acme/widgets",
                         seats={},requests={},roots={},assignments={},reviews={})
        for root in ("a","b"):
            self.add(root,"pr-work-on-issue")
            self.data["roots"][root]=dict(kind="item",prs=[],issues=[])
            self.add("owner-"+root,"pr-owner",root)
            self.data["assignments"]["owner-"+root]=dict(root=root,terminal="land",issues=[],prs=[])
        for pr,root in [(7,"a"),(8,"b"),(9,"a")]:
            owner="owner-"+root
            self.data["roots"][root]["prs"].append(pr)
            self.data["assignments"][owner]["prs"].append(pr)
            self.plan(pr,owner)
        self.save()

    def plan(self,pr,owner):
        docs,priorities=review.policy()
        issues=self.data["assignments"][owner]["issues"]
        revision=review.digest([pr,H0,[("file.md",None,3)],"",[],issues,docs,priorities])
        self.data["reviews"][str(pr)]=dict(id="plan",owner=owner,pr=pr,head=H0,policy=review.digest((docs,priorities)),issues=issues,readers=[],cold=[],results={},minimum=dict(level="reports",reads=0,cold=0),editors=[],revision=revision)

    def add(self,sid,role,parent=None):
        run=dict(thread="",session=sid,subagent="",harness="claude",codexThread="",id="exec-"+sid)
        seat=self.data["seats"].setdefault(sid,dict(id=sid,parent=parent,skill=role,lane=None,scope={}))
        seat.update(status="active",executions=[run])

    def save(self):
        self.path.write_text(json.dumps(self.data))

    def read(self):
        self.data=json.loads(self.path.read_text())
        return self.data.get("landing",{}).get("lease",{})

    def env(self,sid):
        return dict(AOS_DIR=str(self.path.parent),AOS_BOARD_HOME=str(self.path.parent),GH_REPO="acme/widgets",
                    AOS_RUNTIME="claude",CLAUDE_CODE_SESSION_ID=sid,AOS_EXECUTION="exec-"+sid,AOS_AGENT=sid,
                    AOS_SKILL=self.data["seats"][sid]["skill"])

    def call(self,sid,*args):
        return subprocess.run([sys.executable,str(SCRIPTS/"board.py"),"landing",*args],cwd=self.path.parent,
            env=dict(os.environ,**self.env(sid)),capture_output=True,text=True)

    def run(self,sid,*args,rc=0):
        proc=self.call(sid,*args)
        assert proc.returncode==rc,proc.stdout+proc.stderr
        self.read()
        return proc.stdout

    def enqueue(self,pr,*extra,rc=0):
        return self.run("owner-b" if pr==8 else "owner-a","enqueue","--pr",str(pr),"--head",H0,*extra,rc=rc)

    def launch(self):
        lease=self.read()
        key=lease["generation"]
        result=self.run(lease["root"],"claim","--generation",key,"--drain")
        merger=self.read()["merger"]
        assert f"LAUNCH|{merger}|{key}" in result
        self.add(merger,"pr-merger",lease["root"])
        self.save()
        self.run(merger,"activate","--generation",key)
        return key,merger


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
