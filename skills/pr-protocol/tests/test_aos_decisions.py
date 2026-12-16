"""Requests survive requester rotation but never move a ruling across heads or recipients."""

import os
import subprocess
import sys

import pytest

from test_aos_review import Example, HEAD, FIX, S

sys.path.insert(0,str(S))
from aos_decisions import delivery  # noqa: E402


@pytest.fixture
def work(tmp_path):
    x=Example(tmp_path)
    data=x.read()
    data["seats"]["other"].update(skill="pr-ruler",parent="root",scope={"pr":7, "issue":42})
    x.save(data)
    return x


def decision(x,sid,cmd,*args,rc=0):
    import json

    (x.root/"forge").write_text(json.dumps(x.forge))
    seat=x.read()["seats"][sid]
    run=seat["executions"][-1]
    env=dict(os.environ,AOS_AGENT=sid,AOS_EXECUTION=run["id"],AOS_SKILL=seat["skill"],AOS_RUNTIME="unknown",
             CLAUDE_CODE_SESSION_ID=run["session"],AOS_DIR=str(x.root),PATH=f"{x.root}:{os.environ['PATH']}")
    result=subprocess.run([S/"aos_decisions.py",cmd,*args],cwd=x.root,env=env,capture_output=True,text=True,timeout=10)
    assert result.returncode==rc,(result.stdout,result.stderr)
    return result.stderr if rc else result.stdout


def ask(x,revision="1",sid="owner",target="other",rc=0,issue=False):
    scope=["--issue","42"] if issue else ["--pr","7","--head",x.forge["headRefOid"]]
    return decision(x,sid,"ask","--owner","owner","--to",target,"--question","q","--kind","ruling",
                    "--revision",revision,"--ref","brief-1",*scope,rc=rc).split("|")[1]


def reply(x,did,*flags,rc=0,sid="other"):
    return decision(x,sid,"reply",did,"--revision","1","--kind","ruling","--ref","answer-1",*flags,rc=rc)


def test_verified_delivery(work):
    x=work
    did=ask(x)
    assert did==ask(x)
    msg="DECISION|"+did
    assert delivery(x.read(),"owner","other",msg)
    assert not delivery(x.read(),"owner","other",msg+"|extra")
    assert not delivery(x.read(),"other","owner",msg)
    assert not delivery(x.read(),"root","other",msg)
    reply(x,did,rc=1,sid="reader")
    reply(x,did,"--kind","advice",rc=1)
    reply(x,did,"--revision","2",rc=1)
    assert "answered" in reply(x,did)
    reply(x,did,rc=1)
    assert delivery(x.read(),"other","owner",msg)
    data=x.read()
    data["seats"]["owner"]["executions"][-1]["id"]="continued"
    data["seats"]["other"]["executions"][-1]["ended"]="done"
    data["seats"]["other"]["status"]="completed"
    x.save(data)
    assert "response=answer-1" in decision(x,"owner","status",did)
    decision(x,"owner","close",did,"--ref","checked")
    assert not delivery(x.read(),"other","owner",msg)


def test_supersede(work):
    x=work
    did=ask(x)
    x.forge["headRefOid"]=FIX
    assert "stale" in reply(x,did,rc=1)
    ask(x,rc=1)
    second=ask(x,"2")
    x.forge["headRefOid"]=HEAD
    reply(x,did,rc=1)
    x.forge["headRefOid"]=FIX
    reply(x,second,"--revision","2")
    assert x.read()["decisions"][did]["status"]=="superseded"


@pytest.mark.parametrize("case",["stale-recipient","moved-scope","timeout","ambiguous-route","frozen"])
def test_reject_invalid_reply(work,case):
    x=work
    did=ask(x)
    data=x.read()
    if case=="stale-recipient":
        data["seats"]["other"]["executions"][-1]["id"]="replacement"
    elif case=="moved-scope":
        data["assignments"]["owner"]["prs"]=[]
    elif case=="timeout":
        data["decisions"][did]["deadline"]=0
    elif case=="ambiguous-route":
        data["seats"]["reader"]["executions"][-1]["session"]="other"
    else:
        data["assignments"]["owner"]["frozen"]=True
    x.save(data)
    assert not delivery(data,"owner","other","DECISION|"+did)
    reply(x,did,rc=1)
    decision(x,"owner","escalate",did,"--ref","missing")
    decision(x,"owner","escalate",did,"--ref","missing",rc=1)
    assert x.read()["decisions"][did]["status"]=="escalated"


def test_abstain_and_park(work):
    x=work
    ask(x,target="reader",rc=1)
    ask(x,sid="writer",rc=1)
    did=ask(x,issue=True)
    assert "abstained" in reply(x,did,"--abstain")
    decision(x,"owner","escalate",did,"--ref","operator")
    ask(x,"2",issue=True,rc=1)
    decision(x,"owner","close",did,"--ref","handled")


def test_broken_instrument(work):
    x=work
    (x.root/"gh").unlink()
    (x.root/"gh").write_text("#!/bin/sh\nexit 1\n")
    (x.root/"gh").chmod(0o700)
    ask(x,rc=2)
    assert "decisions" not in x.read()


@pytest.mark.parametrize("issue",[False, True])
def test_unreconciled_ruling_blocks_signoff_and_landing(work,issue):
    x=work
    x.plan()
    x.approve()
    x.comment("verdict")
    did=ask(x,issue=issue)
    assert "outstanding ruling" in x.run("owner","post","signoff",rc=1)
    reply(x,did)
    assert "outstanding ruling" in x.run("merger","verify",rc=1)
    decision(x,"owner","close",did,"--ref","checked")
    x.run("merger","verify")


def capture(x,monkeypatch):
    import aos_activity as log
    monkeypatch.setenv("AOS_DIR",str(x.root))
    data=x.read()
    data["activity"]=dict(enabled=True,generation="log-"+"a"*24)
    x.save(data)
    with log.database(data,create=True):
        pass

    def events():
        with log.database(x.read(),write=False) as db:
            return [log.decode(row) for row in db.execute("SELECT * FROM events ORDER BY seq")]
    return events


def test_decision_activity(work,monkeypatch):
    x=work
    events=capture(x,monkeypatch)
    first=ask(x)
    assert ask(x)==first
    decision(x,"owner","status",first)
    x.forge["headRefOid"]=FIX
    reply(x,first,rc=1)
    did=ask(x,"2")
    reply(x,did,"--revision","2")
    reply(x,did,"--revision","2",rc=1)
    data=x.read()
    data["seats"]["owner"]["executions"][-1]["id"]="continued"
    x.save(data)
    decision(x,"owner","close",did,"--ref","private-resolution")
    rows=events()
    assert [r["transition"] for r in rows]==["pending","superseded","pending","answered","closed"]
    assert [r["head"] for r in rows]==[HEAD,HEAD,FIX,FIX,FIX]
    assert [r["revision"] for r in rows]==[1,1,2,2,2]
    assert rows[0]["decision"]==rows[1]["decision"]!=rows[2]["decision"]
    assert rows[2]["decision"]==rows[3]["decision"]==rows[4]["decision"]
    assert rows[3]["seat"]=="other" and rows[4]["execution"]=="continued"
    assert all(r["kind"]=="decision" and r["pr"]==7 and r["authority"]=="ruling" for r in rows)
    for private in (did,first,"brief-1","answer-1","private-resolution","question","response"):
        assert private not in str(rows)


def test_issue_abstention_activity(work,monkeypatch):
    x=work
    events=capture(x,monkeypatch)
    did=ask(x,issue=True)
    reply(x,did,"--abstain")
    decision(x,"owner","escalate",did,"--ref","operator")
    rows=events()
    assert [r["transition"] for r in rows]==["pending","abstained","escalated"]
    assert all(r["issue"]==42 and "head" not in r for r in rows)


def test_capture_failure_keeps_answer(work,monkeypatch):
    x=work
    capture(x,monkeypatch)
    did=ask(x)
    (x.root/"activity.sqlite").unlink()
    assert "answered" in reply(x,did)
    assert (x.root/"activity.gap").exists()
    assert "response=answer-1" in decision(x,"owner","status",did)


def test_concurrent_decision_replies(work,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    x=work
    events=capture(x,monkeypatch)
    did=ask(x)
    run=x.read()["seats"]["other"]["executions"][-1]
    env=dict(os.environ,AOS_AGENT="other",AOS_EXECUTION=run["id"],AOS_SKILL="pr-ruler",AOS_RUNTIME="unknown",
             CLAUDE_CODE_SESSION_ID=run["session"],AOS_DIR=str(x.root),PATH=f"{x.root}:{os.environ['PATH']}")

    def send(ref):
        return subprocess.run([S/"aos_decisions.py","reply",did,"--revision","1","--kind","ruling","--ref",ref],
                              cwd=x.root,env=env,capture_output=True,text=True,timeout=15)

    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(send,("answer-a","answer-b")))
    assert sorted(r.returncode for r in results)==[0,1]
    assert [r["transition"] for r in events()]==["pending","answered"]
    assert x.read()["decisions"][did]["response"] in next(r.stdout for r in results if not r.returncode)


def test_no_activity_without_capture(work):
    did=ask(work)
    reply(work,did)
    assert not (work.root/"activity.sqlite").exists()


def test_pause_blocks_new_decision_without_activity(work,monkeypatch):
    x=work
    events=capture(x,monkeypatch)
    env=dict(os.environ,AOS_AGENT="root",AOS_EXECUTION="e-root",AOS_SKILL="pr-director",AOS_RUNTIME="unknown",
             CLAUDE_CODE_SESSION_ID="root",AOS_DIR=str(x.root),PATH=f"{x.root}:{os.environ['PATH']}")

    def control(*args):
        subprocess.run([S/"aos-fleet.py",*args],cwd=x.root,env=env,check=True,timeout=10)

    control("pause","--fleet","stop")
    ask(x,rc=1)
    assert events()==[] and not x.read().get("decisions")
    control("resume","--fleet","--id","1","--owner-confirmed")
    assert ask(x)==ask(x)
    assert [r["transition"] for r in events()]==["pending"]


def handoff(x,cmd,sid):
    env=dict(os.environ,AOS_AGENT="root",AOS_EXECUTION="e-root",AOS_SKILL="pr-director",
             AOS_RUNTIME="unknown",CLAUDE_CODE_SESSION_ID="root",AOS_DIR=str(x.root))
    args=["--reason","runtime"] if cmd=="begin" else []
    subprocess.run([S/"aos_handoff.py",cmd,"--seat",sid,"--execution","e-"+sid,*args],
                   cwd=x.root,env=env,check=True,timeout=10)


@pytest.mark.parametrize("frozen,action,issue",[
    ("other","reply",False), ("owner","close",False), ("owner","escalate",True),
    ("other","close",True), ("other","escalate",False), ("other","abstain",True),
])
def test_handoff_stops_decision_writes_until_abort(work,frozen,action,issue):
    x=work
    did=ask(x,issue=issue)
    handoff(x,"begin",frozen)
    before=x.file.read_bytes()

    def update(rc):
        if action in ("reply","abstain"):
            return reply(x,did,*(["--abstain"] if action=="abstain" else []),rc=rc)
        return decision(x,"owner",action,did,"--ref","checked",rc=rc)

    assert "handoff|" in update(1)
    assert x.file.read_bytes()==before
    handoff(x,"abort",frozen)
    update(0)


def test_replacement_question_cannot_supersede_frozen_subject(work):
    x=work
    data=x.read()
    data["seats"]["other"]["scope"]={"pr":7}
    data["seats"]["cold"].update(skill="pr-ruler",parent="root",scope={"issue":42})
    x.save(data)
    did=ask(x)
    handoff(x,"begin","other")
    before=x.file.read_bytes()
    assert ask(x,"2",target="cold",issue=True,rc=1)=="handoff"
    assert x.file.read_bytes()==before
    handoff(x,"abort","other")
    ask(x,"2",target="cold",issue=True)
    assert x.read()["decisions"][did]["status"]=="superseded"
