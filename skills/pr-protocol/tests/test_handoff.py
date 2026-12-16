"""Single-seat handoff: drive the real commands against a disposable fleet. No forge, model or harness."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

S=Path(__file__).resolve().parents[1]/"scripts"
sys.path.insert(0,str(S))
import aos_binding as binding  # noqa: E402
import aos_effects  # noqa: E402
import aos_handoff  # noqa: E402
import aos_scheduler as sched  # noqa: E402
import aos_state as state  # noqa: E402


def rt(session):
    return binding.runtime(dict(AOS_RUNTIME="codex",CODEX_SESSION_ID=session))


@pytest.fixture
def tree(tmp_path,monkeypatch):
    """director -> coordinator(lane platform) -> owner(PR 5), each on its own session."""
    monkeypatch.chdir(tmp_path)
    (tmp_path/".git").mkdir()
    for var in ("T3CODE_THREAD_ID","AOS_AGENT","AOS_EXECUTION","AOS_SKILL","CLAUDE_CODE_SESSION_ID","CODEX_THREAD_ID"):
        monkeypatch.delenv(var,raising=False)
    monkeypatch.setenv("AOS_DIR",str(tmp_path/"fleet"))
    monkeypatch.setenv("AOS_T3","1")
    monkeypatch.setenv("AOS_RUNTIME","codex")
    state.init("example/example","local")
    def use(seat):
        run=binding.active(seat)
        monkeypatch.setenv("AOS_AGENT",seat["id"])
        monkeypatch.setenv("AOS_EXECUTION",run["id"])
        monkeypatch.setenv("AOS_SKILL",seat["skill"])
        monkeypatch.setenv("CODEX_SESSION_ID",run["session"])
    with state.transaction() as d:
        director=binding.assign(d,"pr-director",None,None)
        binding.start(d,director,rt("director"),{})
        use(director)
        coord=binding.assign(d,"pr-coordinator",director["id"],"lane",lane="platform",board=7)
        binding.start(d,coord,rt("coord"),{})
        use(coord)
        owner=binding.assign(d,"pr-owner",coord["id"],"own",pr=5,terminal="land")
        binding.start(d,owner,rt("owner"),{})
    for var in ("AOS_AGENT","AOS_EXECUTION","AOS_SKILL","CODEX_SESSION_ID"):
        monkeypatch.delenv(var)
    return dict(director=director["id"],coord=coord["id"],owner=owner["id"])


def seat(sid):
    return state.read()["seats"][sid]


def as_seat(sid,session=None):
    s=seat(sid)
    run=binding.active(s) or {}
    return dict(AOS_AGENT=sid,AOS_EXECUTION=run.get("id",""),AOS_SKILL=s["skill"],CODEX_SESSION_ID=session or run.get("session",""))


def run(script,*args,rc=0,**env):
    full={**os.environ,**env}
    for k,v in env.items():
        if v is None:
            full.pop(k)
    r=subprocess.run([sys.executable,str(S/script),*args],capture_output=True,text=True,env=full,timeout=30)
    assert r.returncode==rc,(r.stdout,r.stderr)
    return r.stdout+r.stderr


def handoff(*args,rc=0,**env):
    return run("aos_handoff.py",*args,rc=rc,**env)


def operator():
    return dict(AOS_AGENT=None,AOS_EXECUTION=None,AOS_SKILL=None,CODEX_SESSION_ID="operator")


def execution(sid):
    return binding.active(seat(sid))["id"]


def test_supervisor_handoff_keeps_seat_freezes_subtree_and_resumes(tree):
    d,c,o=tree["director"],tree["coord"],tree["owner"]
    old=execution(c)
    with state.transaction() as data:
        data["decisions"]={"q":dict(requester=c,owner=o,recipient="retired-ruler",scope="pr",number=5,
                                     status="pending",kind="ruling",revision=1,ref="brief",head="a"*40)}
    boss=as_seat(d)
    # Pending owner effect before the freeze: the successor must reconcile it.
    with state.transaction() as data:
        key=aos_effects.prepare(data,seat(o),binding.active(seat(o)),"push","branch","rev",0,pr=5)
    handoff("begin","--seat",c,"--execution","stale","--reason","model",rc=1,**boss)
    assert "logical supervisor" in handoff("begin","--seat",c,"--execution",old,"--reason","model",rc=1,**as_seat(o))
    first=handoff("begin","--seat",c,"--execution",old,"--reason","model",**boss)
    assert first==handoff("begin","--seat",c,"--execution",old,"--reason","model",**boss)
    assert f"HANDOFF|{c}|frozen" in first
    assert "supervisor frozen" in handoff("begin","--seat",o,"--execution",execution(o),"--reason","model",rc=1,**as_seat(c))
    assert "overlapping" in handoff("begin","--seat",o,"--execution",execution(o),"--reason","model","--operator",rc=1,**operator())

    # The freeze fences dispatch and writes for the whole subtree, and direct root actions on its work.
    assert "reconciliation" in run("aos_seats.py","assign","pr-reviewer","--parent",o,"--request","r","--pr","5",rc=1,**as_seat(o))
    assert "handoff|" in run("aos_seats.py","track","--pr","9",rc=1,**as_seat(c))
    assert "handoff|" in run("aos_scheduler.py","admit","merge","--pr","5",rc=1,**boss)
    with pytest.raises(state.Refused,match="handoff"):
        with state.transaction() as data:
            aos_effects.prepare(data,seat(o),binding.active(seat(o)),"push","branch","other",0,pr=5)
    with state.transaction() as data:
        cancel=aos_effects.prepare(data,seat(o),binding.active(seat(o)),"cancel","child","rev",0)
        assert aos_handoff.frozen(data,o) and not aos_handoff.frozen(data,d)
    # Ordinary continuation, recovery, retirement and release refuse during the handoff.
    for args in (("continue","--seat",c,"--execution",old,"--routing-verified"),
                 ("retire","--seat",o,"--execution",execution(o),"--receiver-disabled"),
                 ("end","--seat",c)):
        assert "handoff|" in run("aos_seats.py",*args,rc=1,**as_seat(c,"other"))
    assert "handoff|" in run("aos_scheduler.py","recover","--owner",o,"--execution",execution(o),"--reconciled",rc=1,**as_seat(c))

    inventory=handoff("inventory","--seat",c,**boss)
    assert f"CHILD|{o}|pr-owner|active" in inventory and f"EFFECT|{key}" in inventory
    assert "owner" not in inventory.split("CHILD")[0]  # no session or route identifiers
    assert "classify" in handoff("disable","--seat",c,"--execution",old,"--receiver-disabled","--evidence","stopped",rc=1,**boss)
    with state.transaction() as data:
        data["landing"]={"queue":[],"skipped":[],"revision":0,"lease":dict(phase="active",root=d,merger=o,generation="g")}
    survivor=f"{o}={execution(o)}"
    disable=("disable","--seat",c,"--execution",old,"--receiver-disabled","--evidence","stopped","--model","fable","--survivor",survivor)
    for empty in (""," "):
        assert "shutdown proof" in handoff(*disable[:7],empty,*disable[8:],rc=1,**boss)
    assert "live merger" in handoff(*disable,rc=1,**boss)
    with state.transaction() as data:
        data["landing"].pop("lease")
    out=handoff(*disable,**boss)
    claim=out.split("CLAIM|")[1].strip()
    assert out==handoff(*disable,**boss)
    assert "different evidence" in handoff(*disable[:-1],survivor+"x",rc=1,**boss)
    run("aos_seats.py","whoami",rc=1,**as_seat(c))  # the old execution is fenced
    assert not binding.active(seat(c))
    with state.transaction() as data:
        assert aos_handoff.fenced(data,c,old)

    # Only the claimed bind, from a new receiver, starts the successor.
    bind=("bind","--seat",c,"--execution",old,"--routing-verified","--model","fable")
    successor=dict(AOS_AGENT=None,AOS_EXECUTION=None,CODEX_SESSION_ID="coord-2")
    assert "claim" in handoff(*bind,"--claim","wrong",rc=1,**successor)
    # The successor cannot pick its own model or effort: the supervisor authorized them at disable.
    assert "not authorized" in handoff(*bind[:-1],"other","--claim",claim,rc=1,**successor)
    assert "not authorized" in handoff(*bind,"--effort","max","--claim",claim,rc=1,**successor)
    assert "fenced execution" in handoff(*bind,"--claim",claim,rc=1,**{**successor,"CODEX_SESSION_ID":"coord"})
    assert "route already bound" in handoff(*bind,"--claim",claim,rc=1,**{**successor,"CODEX_SESSION_ID":"owner"})
    assert "handoff bind" in run("aos-read-protocol.py","pr-coordinator","--seat",c,rc=1,**successor)
    bound=handoff(*bind,"--claim",claim,**successor)
    assert bound==handoff(*bind,"--claim",claim,**successor)
    assert "different evidence" in handoff(*bind,"--claim",claim,rc=1,**{**successor,"CODEX_SESSION_ID":"coord-3"})
    new=execution(c)
    run("aos-read-protocol.py","pr-coordinator","--seat",c,**successor)  # the successor reloads its role
    assert execution(c)==new
    assert f"successor={new}" in bound and f"BINDING|seat={c}|execution={new}" in bound
    s=seat(c)
    assert s["parent"]==d and s["scope"]["model"]=="fable" and s["lane"]=="platform"
    me=as_seat(c)

    assert "DECISION|q|pending" in handoff("inventory","--seat",c,**me)
    close=("aos_decisions.py","close","q","--ref","checked")
    assert "handoff|" in run(*close,rc=1,**me)
    # Only the successor attests, after every effect is reconciled.
    assert "only the bound successor" in handoff("attest","--seat",c,"--reconciled",rc=1,**boss)
    assert "pending effects" in handoff("attest","--seat",c,"--reconciled",rc=1,**me)
    assert "handoff|" in run("aos_seats.py","track","--pr","9",rc=1,**me)
    for k in (key,cancel):
        run("aos_effects.py","reconcile",k,"--outcome","absent","--receipt","forge",**me)
    handoff("attest","--seat",c,"--reconciled",**me)
    assert "handoff|" in run(*close,rc=1,**me)
    assert "wrong successor" in handoff("complete","--seat",c,"--successor",old,rc=1,**boss)
    with state.transaction() as data:
        late=aos_effects.digest("late")
        data["effects"][late]=dict(data["effects"][key],state="pending")
    assert "attests again" in handoff("complete","--seat",c,"--successor",new,rc=1,**boss)
    with state.transaction() as data:
        data["effects"].pop(late)
    attested=state.path().read_bytes()
    assert "reconciled" in handoff("attest","--seat",c,"--reconciled",**me)
    assert state.path().read_bytes()==attested  # an unchanged retry is a no-op
    done=handoff("complete","--seat",c,"--successor",new,**boss)
    assert f"HANDOFF|{c}|complete" in done
    assert done==handoff("complete","--seat",c,"--successor",new,**boss)
    assert "claim" not in json.dumps(state.read()["handoffs"])
    assert "DECISION|q|closed" in run(*close,**me)
    # Normal supervision resumes on the same logical seat with the new execution.
    run("aos_seats.py","track","--pr","9",**me)
    assert "HANDOFF|none" in handoff("status")
    assert [e.get("reason") for e in seat(c)["executions"]]==["handoff",None]


def test_root_handoff_needs_operator_and_lost_children_stay_fenced(tree):
    d,c=tree["director"],tree["coord"]
    old=execution(d)
    assert "primary operator" in handoff("begin","--seat",d,"--execution",old,"--reason","harness",rc=1,**as_seat(c))
    assert "without a seat binding" in handoff("begin","--seat",d,"--execution",old,"--reason","harness","--operator",rc=1,**as_seat(d))
    handoff("begin","--seat",d,"--execution",old,"--reason","harness","--operator",**operator())
    # The supervisor of a frozen seat cannot act for it. Status is seatless and private.
    status=handoff("status",**operator())
    assert f"HANDOFF|{d}|frozen" in status and "next=" in status and "CLAIM" not in status
    for sid in (c,tree["owner"]):
        handoff("disable","--seat",d,"--execution",old,"--receiver-disabled","--evidence","x",rc=1,**as_seat(sid))
    lost=[f"--lost={sid}={execution(sid)}" for sid in (c,tree["owner"])]
    out=handoff("disable","--seat",d,"--execution",old,"--receiver-disabled","--evidence","operator confirmed",*lost,"--operator",**operator())
    claim=out.split("CLAIM|")[1].strip()
    for sid in (c,tree["owner"]):
        assert not binding.active(seat(sid)) and seat(sid)["status"]=="assigned"
    # A lost child cannot restart until the handoff completes.
    assert "handoff bind" in run("aos-read-protocol.py","pr-coordinator","--seat",c,rc=1,CODEX_SESSION_ID="coord-2",AOS_AGENT=None)
    assert "expected handoff phase" in handoff("abort","--seat",d,"--execution",old,"--operator",rc=1,**operator())
    handoff("bind","--seat",d,"--execution",old,"--claim",claim,"--routing-verified",CODEX_SESSION_ID="director-2",AOS_AGENT=None)
    new=execution(d)
    handoff("attest","--seat",d,"--reconciled",**as_seat(d))
    assert "primary operator" in handoff("complete","--seat",d,"--successor",new,rc=1,**as_seat(d))
    handoff("complete","--seat",d,"--successor",new,"--operator",**operator())
    assert "fenced execution" in run("aos-read-protocol.py","pr-coordinator","--seat",c,rc=1,CODEX_SESSION_ID="coord",AOS_AGENT=None)
    assert not binding.active(seat(c))
    run("aos-read-protocol.py","pr-coordinator","--seat",c,CODEX_SESSION_ID="coord-2",AOS_AGENT=None)
    assert len(seat(c)["executions"])==2 and seat(c)["executions"][0]["reason"]=="handoff-lost"
    successor=execution(c)
    assert "fenced execution" in run("aos_seats.py","continue","--seat",c,"--execution",successor,
                                     "--routing-verified",rc=1,CODEX_SESSION_ID="coord",AOS_AGENT=None)
    assert execution(c)==successor


def test_crash_at_each_step_resumes_and_abort_only_before_fencing(tree):
    d,c=tree["director"],tree["coord"]
    old=execution(c)
    boss=as_seat(d)
    survivor=f"--survivor={tree['owner']}={execution(tree['owner'])}"
    handoff("begin","--seat",c,"--execution",old,"--reason","update",**boss)
    assert "handoff|" in run("aos_seats.py","track","--pr","9",rc=1,**as_seat(c))
    handoff("abort","--seat",c,"--execution",old,**boss)
    run("aos_seats.py","track","--pr","9",**as_seat(c))
    steps=[("begin","--seat",c,"--execution",old,"--reason","update"),
           ("disable","--seat",c,"--execution",old,"--receiver-disabled","--evidence","proof",survivor)]
    for step in steps:
        before=state.path().read_bytes()
        handoff(*step,**boss)
        # A crash after the durable write: the retry of the same step is a no-op.
        after=state.path().read_bytes()
        handoff(*step,**boss)
        assert state.path().read_bytes()==after!=before
    assert "expected handoff phase frozen" in handoff("abort","--seat",c,"--execution",old,rc=1,**boss)
    assert "disabled" in handoff("status","--seat",c)


def test_seat_specific_gates(tree):
    d,c,o=tree["director"],tree["coord"],tree["owner"]
    with state.transaction() as data:
        data.setdefault("handoffs",{})[c]=dict(seat=c,phase="frozen",execution=execution(c))
        with pytest.raises(state.Refused):sched.release(data,d)
        with pytest.raises(state.Refused,match="handoff"):aos_handoff.check(data,None,pr=5)
        with pytest.raises(state.Refused,match="handoff"):aos_handoff.check(data,None,lane="platform")
        aos_handoff.check(data,seat(d),pr=6)
        assert aos_handoff.covering(data,o) and not aos_handoff.covering(data,d)
        data["handoffs"][c]["phase"]="complete"
        aos_handoff.check(data,seat(o),pr=5)
        data["handoffs"][c]["phase"]="bound"
        # A handoff successor reconciles effects anywhere in its subtree. Nobody else outside the parent can.
        key=aos_effects.prepare(data,seat(o),binding.active(seat(o)),"cancel","x","rev",0)
        for actor in (d,):
            with pytest.raises(state.Refused,match="outside"):
                aos_effects.reconcile(data,seat(actor),binding.active(seat(actor)),key,"absent","proof")
        data["handoffs"]={d:dict(seat=d,phase="bound",execution="old",successor=execution(d))}
        aos_effects.reconcile(data,seat(d),binding.active(seat(d)),key,"absent","proof")
        import argparse
        import board_landing
        for op in ("enqueue","select","claim","renew"):
            with pytest.raises(state.Refused,match="handoff"):
                board_landing.Queue(data,seat(o),binding.active(seat(o)),None,0).apply(argparse.Namespace(op=op))


def fake_t3(tmp_path,monkeypatch):
    """No live T3: the thread address lookup fails closed."""
    bin_=tmp_path/"bin"
    bin_.mkdir()
    (bin_/"t3").write_text("#!/bin/sh\nexit 1\n")
    (bin_/"t3").chmod(0o755)
    monkeypatch.setenv("PATH",f"{bin_}:{os.environ['PATH']}")


def test_bind_uses_receiver_addresses_and_the_authorized_target(tree,tmp_path,monkeypatch):
    d,c,o=tree["director"],tree["coord"],tree["owner"]
    fake_t3(tmp_path,monkeypatch)
    with state.transaction() as data:
        binding.active(data["seats"][o])["thread"]="t-owner"
    old=execution(c)
    boss=as_seat(d)
    handoff("begin","--seat",c,"--execution",old,"--reason","model",**boss)
    out=handoff("disable","--seat",c,"--execution",old,"--receiver-disabled","--evidence","stopped",
                "--effort","high",f"--survivor={o}={execution(o)}",**boss)
    claim=out.split("CLAIM|")[1].strip()
    bind=("bind","--seat",c,"--execution",old,"--claim",claim,"--routing-verified")
    # Another session on a thread that already has a receiver still competes for its delivery.
    shared=dict(AOS_AGENT=None,AOS_EXECUTION=None,T3CODE_THREAD_ID="t-owner",CODEX_SESSION_ID="fresh")
    assert f"route already bound to {o}" in handoff(*bind,rc=1,**shared)
    # A delegated subagent keeps its own address in that thread. Omitted flags take the authorized target.
    sub={**shared,"AOS_SUBAGENT_ID":"sub-1"}
    handoff(*bind,**sub)
    s=seat(c)
    assert s["scope"].get("effort")=="high" and "model" not in s["scope"]
    me={**sub,"AOS_AGENT":c,"AOS_EXECUTION":execution(c),"AOS_SKILL":"pr-coordinator"}

    def share(on):
        with state.transaction() as data:
            binding.active(data["seats"][o])["subagent"]="sub-1" if on else ""
    share(True)
    assert "route missing or shared" in handoff("attest","--seat",c,"--reconciled",rc=1,**me)
    share(False)
    handoff("attest","--seat",c,"--reconciled",**me)
    share(True)
    assert "route missing or shared" in handoff("complete","--seat",c,"--successor",execution(c),rc=1,**boss)
    share(False)
    handoff("complete","--seat",c,"--successor",execution(c),**boss)


def message(actor,*args,rc=0,script="aos-message.py"):
    return run(script,*map(str,args),rc=rc,**as_seat(actor))


@pytest.mark.parametrize("root,change",[(False,k) for k in ("hold","keyed","swap","review","pause")]+[(True,"review")])
def test_late_obligations_block_completion_until_reattested(tree,root,change):
    d,c,o=tree["director"],tree["coord"],tree["owner"]
    sid=d if root else c
    old=execution(sid)
    boss=operator() if root else as_seat(d)
    flag=("--operator",) if root else ()
    # Obligations that exist before the freeze: a keyed brief and an ordinary event for the owner.
    keyed=message(d,"send","--seat",o,"--key","brief","v1","--json")
    keyed=json.loads(keyed)["id"]
    event=json.loads(message(d,"send","--seat",o,"first","--json"))["id"]
    handoff("begin","--seat",sid,"--execution",old,"--reason","model",*flag,**boss)
    children=[f"--survivor={s}={execution(s)}" for s in sorted(aos_handoff.subtree(state.read()["seats"],sid)-{sid})]
    out=handoff("disable","--seat",sid,"--execution",old,"--receiver-disabled","--evidence","stopped",*children,*flag,**boss)
    claim=out.split("CLAIM|")[1].strip()
    handoff("bind","--seat",sid,"--execution",old,"--claim",claim,"--routing-verified",
            AOS_AGENT=None,AOS_EXECUTION=None,CODEX_SESSION_ID="successor")
    new=execution(sid)
    me=as_seat(sid)
    handoff("attest","--seat",sid,"--reconciled",**me)
    if change=="hold":
        message(d,"hold","--pr",5,"--action","commit","wait",script="aos-fleet.py")
    elif change=="pause":
        message(d,"pause","--fleet","stop",script="aos-fleet.py")
    elif change=="keyed":
        message(d,"send","--seat",o,"--key","brief","--replace",keyed,"v2")
    elif change=="swap":
        # Same pending count for the owner, different obligation.
        message(d,"cancel",event)
        message(d,"send","--seat",o,"second")
    else:
        with state.transaction() as data:
            data.setdefault("reviews",{})["5"]=dict(pr=5,head="abc",results={})
    assert "attests again" in handoff("complete","--seat",sid,"--successor",new,*flag,rc=1,**boss)
    handoff("attest","--seat",sid,"--reconciled",**me)
    assert f"HANDOFF|{sid}|complete" in handoff("complete","--seat",sid,"--successor",new,*flag,**boss)


def test_board_guard_refuses_a_frozen_lane_but_the_monitor_runs(tree):
    d,c=tree["director"],tree["coord"]
    me=dict(as_seat(c),GH_REPO="example/example")
    handoff("begin","--seat",c,"--execution",execution(c),"--reason","harness",**as_seat(d))
    assert "handoff|" in run("aos_seats.py","guard","--lane","platform",rc=1,**me)
    run("aos_seats.py","guard","--monitor",**me)
    # Controls stay in force and visible during the freeze.
    message(d,"pause","--lane","platform","stop",script="aos-fleet.py")
    assert "blocked|" in run("aos_seats.py","guard","--monitor",rc=1,**me)
    with state.transaction() as data:
        assert ["pause"]==[row[3] for row in aos_handoff.obligations(data,c)["inbox"] if row[0]==c]


def test_frozen_receiver_cannot_release_control(tree):
    d,c,o=tree["director"],tree["coord"],tree["owner"]
    boss,lane=as_seat(d),as_seat(c)
    hold=run("aos-fleet.py","hold","--action","push","--pr","5","pause push",**lane).splitlines()[0].split("|")[1]
    message(c,"send","--seat",o,"--key","brief","v1")
    handoff("begin","--seat",c,"--execution",execution(c),"--reason","runtime",**boss)
    assert "hold.push" in run("aos-message.py","inbox","--all",**as_seat(o))  # reads stay open
    release=("aos-fleet.py","release","--pr","5","--action","push","--id",hold)
    # A frozen actor neither removes nor publishes controls and directives.
    assert "handoff|" in run(*release,rc=1,**lane)
    assert "handoff|" in run("aos-fleet.py","hold","--action","commit","--pr","5","x",rc=1,**lane)
    assert "handoff|" in message(c,"send","--seat",o,"hello",rc=1)
    assert "handoff|" in message(o,"send","--seat",c,"hello",rc=1)
    # External supervision keeps its controls.
    run("aos-fleet.py","hold","--action","commit","--pr","5","external",**boss)
    run(*release,**boss)


def test_frozen_lane_allows_unrelated_assignment(tree):
    d,c=tree["director"],tree["coord"]
    boss=as_seat(d)
    handoff("begin","--seat",c,"--execution",execution(c),"--reason","runtime",**boss)
    args=("aos_seats.py","assign","pr-coordinator","--parent",d,"--board","7")
    run(*args,"--lane","deploy","--request","other",**boss)
    for request in ["lane","replacement"]:  # an idempotent retry of the frozen seat's own request too
        assert "handoff|" in run(*args,"--lane","platform","--request",request,rc=1,**boss)


def test_external_work_on_frozen_prs_blocks_attestation(tree):
    d,c,o=tree["director"],tree["coord"],tree["owner"]
    boss=as_seat(c)
    with state.transaction() as data:
        mine=aos_effects.prepare(data,seat(d),binding.active(seat(d)),"post","comment-5","rev",0,pr=5)
        other=aos_effects.prepare(data,seat(d),binding.active(seat(d)),"post","comment-9","rev",0,pr=9)
    old=execution(o)
    handoff("begin","--seat",o,"--execution",old,"--reason","runtime",**boss)
    inventory=handoff("inventory","--seat",o,**boss)
    assert f"EFFECT|{mine}|seat={d}" in inventory and other not in inventory
    claim=handoff("disable","--seat",o,"--execution",old,"--receiver-disabled","--evidence","stopped",**boss).split("CLAIM|")[1].strip()
    handoff("bind","--seat",o,"--execution",old,"--claim",claim,"--routing-verified",CODEX_SESSION_ID="owner-2")
    me=as_seat(o)
    assert mine in handoff("attest","--seat",o,"--reconciled",rc=1,**me)
    # Only the issuer reconciles its own write. The successor cannot.
    assert "outside" in run("aos_effects.py","reconcile",mine,"--outcome","done","--receipt","forge",rc=1,**me)
    run("aos_effects.py","reconcile",mine,"--outcome","done","--receipt","forge",**as_seat(d))
    # A live landing lease on a frozen PR blocks too, even when another root holds it. Another PR's does not.
    lease=dict(phase="active",root=d,merger="m",pr=5,prs=[5],batch=[[5,"h"]],generation="g")
    with state.transaction() as data:
        data["landing"]={"queue":[],"skipped":[],"revision":0,"lease":lease}
    assert "live merger" in handoff("attest","--seat",o,"--reconciled",rc=1,**me)
    with state.transaction() as data:
        data["landing"]["lease"]=dict(lease,pr=9,prs=[9],batch=[[9,"h"]])
    handoff("attest","--seat",o,"--reconciled",**me)
    # A new external write or lease on the frozen PR after attestation refuses completion.
    with state.transaction() as data:
        data["effects"][mine]["state"]="pending"
    assert "attests again" in handoff("complete","--seat",o,"--successor",execution(o),rc=1,**boss)
    with state.transaction() as data:
        data["effects"][mine]["state"]="done"
        data["landing"]["lease"]=lease
    assert "attests again" in handoff("complete","--seat",o,"--successor",execution(o),rc=1,**boss)
    with state.transaction() as data:
        data["landing"]["lease"]=dict(lease,phase="idle")
    handoff("attest","--seat",o,"--reconciled",**me)
    handoff("complete","--seat",o,"--successor",execution(o),**boss)


@pytest.mark.parametrize("attested", [False,True])
def test_lost_replacement_never_reopens_assignment(tree,attested):
    owner=tree["owner"]
    boss=as_seat(tree["coord"])
    old=execution(owner)
    target=("--seat",owner)
    handoff("begin",*target,"--execution",old,"--reason","runtime",**boss)

    def disable(expected,proof,rc=0,**actor):
        out=handoff("disable",*target,"--execution",expected,"--receiver-disabled","--evidence",proof,rc=rc,**actor)
        return out.split("CLAIM|")[1].strip() if rc==0 else out

    def bind(expected,claim,session,rc=0):
        return handoff("bind",*target,"--execution",expected,"--routing-verified","--claim",claim,
                       CODEX_SESSION_ID=session,rc=rc)

    claim=disable(old,"initial",**boss)
    bind(old,claim,"replacement")
    failed=execution(owner)
    failed_actor=as_seat(owner)
    if attested:
        handoff("attest",*target,"--reconciled",**failed_actor)
    # Only the exact supervisor names the exact failed successor with fresh proof.
    assert "stale" in disable(old,"replacement-dead",rc=1,**boss)
    assert "logical supervisor" in disable(failed,"replacement-dead",rc=1,**failed_actor)
    assert "fresh" in disable(failed,"initial",rc=1,**boss)
    assert "shutdown proof" in disable(failed," ",rc=1,**boss)
    before=state.path().read_bytes()
    new_claim=disable(failed,"replacement-dead",**boss)
    after=state.path().read_bytes()
    # A crash after the durable write: the same retry is a no-op and prints the same claim.
    assert new_claim!=claim and new_claim==disable(failed,"replacement-dead",**boss)
    assert state.path().read_bytes()==after!=before
    data=state.read()
    r=data["handoffs"][owner]
    assert aos_handoff.fenced(data,owner,old) and aos_handoff.fenced(data,owner,failed)
    assert r["phase"]=="disabled" and not r.get("attestation") and not r.get("successor")
    assert [f["execution"] for f in r["failed"]]==[failed] and r["origin"]==old
    assert not binding.active(seat(owner))
    assert [e.get("reason") for e in seat(owner)["executions"]]==["handoff","handoff-failed"]
    run("aos-fleet.py","check","--action","push","--pr","5",rc=1,**boss)  # the freeze holds
    handoff("attest",*target,"--reconciled",rc=1,**failed_actor)
    assert "wrong handoff claim" in bind(failed,claim,"replacement-2",rc=1)
    assert "fenced execution" in bind(failed,new_claim,"replacement",rc=1)  # no rebind of a dead runtime
    assert "fenced execution" in bind(failed,new_claim,"owner",rc=1)
    bind(failed,new_claim,"replacement-2")
    final=execution(owner)
    assert final not in (old,failed)
    # A stale recovery retry cannot fence the new successor.
    assert "stale" in disable(failed,"replacement-dead",rc=1,**boss)
    handoff("complete",*target,"--successor",final,rc=1,**boss)
    handoff("attest",*target,"--reconciled",**as_seat(owner))
    handoff("complete",*target,"--successor",failed,rc=1,**boss)
    handoff("complete",*target,"--successor",final,**boss)
    run("aos-fleet.py","check","--action","push","--pr","5",**as_seat(owner))


def test_two_successors_race_one_claim(tree):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    owner=tree["owner"]
    old=execution(owner)
    boss=as_seat(tree["coord"])
    target=("--seat",owner,"--execution",old)
    handoff("begin",*target,"--reason","runtime",**boss)
    claim=handoff("disable",*target,"--receiver-disabled","--evidence","verified",**boss).split("CLAIM|")[1].strip()
    gate=Barrier(2)
    def attempt(session):
        gate.wait(timeout=10)
        return subprocess.run([sys.executable,str(S/"aos_handoff.py"),"bind",*target,"--routing-verified","--claim",claim],
                              env={**os.environ,"CODEX_SESSION_ID":session},timeout=20,capture_output=True,text=True)
    sessions=["replacement-A","replacement-B"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(attempt,sessions))
    assert sorted(p.returncode for p in results)==[0,1]
    assert all(claim not in p.stdout+p.stderr for p in results)
    winner=next(session for session,p in zip(sessions,results) if p.returncode==0)
    assert binding.active(seat(owner))["session"]==winner
    assert len(seat(owner)["executions"])==2
    handoff("attest","--seat",owner,"--reconciled",**as_seat(owner))
    handoff("complete","--seat",owner,"--successor",execution(owner),**boss)


def test_root_successor_cannot_remove_hold_or_dispatch_until_complete(tree):
    d,c,o=tree["director"],tree["coord"],tree["owner"]
    old=execution(d)
    hold=message(d,"hold","--pr",5,"--action","push","wait",script="aos-fleet.py").splitlines()[0].split("|")[1]
    event=json.loads(message(c,"send","--seat",d,"late report","--json"))["id"]
    args=("--operator","--seat",d,"--execution",old)
    handoff("begin",*args,"--reason","runtime",**operator())
    children=[f"--survivor={s}={execution(s)}" for s in (c,o)]
    out=handoff("disable",*args,"--receiver-disabled","--evidence","verified",*children,**operator())
    claim=out.split("CLAIM|")[1].strip()
    handoff("bind","--seat",d,"--execution",old,"--claim",claim,"--routing-verified",CODEX_SESSION_ID="fresh-director")
    release=("aos-fleet.py","release","--pr","5","--action","push","--id",hold)
    for phase in ("bound","reconciled"):
        if phase=="reconciled":
            handoff("attest","--seat",d,"--reconciled",**as_seat(d))
        assert "handoff|" in run(*release,rc=1,**as_seat(d))
        assert "handoff|" in message(d,"send","--seat",c,"dispatch",rc=1)
    assert "late report" in message(d,"inbox")
    message(d,"ack",event)
    complete=("complete","--operator","--seat",d,"--successor",execution(d))
    assert "attests again" in handoff(*complete,rc=1,**operator())
    handoff("attest","--seat",d,"--reconciled",**as_seat(d))
    handoff(*complete,**operator())
    assert "RELEASED" in run(*release,**as_seat(d))
