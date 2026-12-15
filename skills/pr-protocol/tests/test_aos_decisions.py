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
