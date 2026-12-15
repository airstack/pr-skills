"""Minimal reviewed assignments for the root landing and inbox tests."""
import json
import os
from pathlib import Path
import subprocess
import sys

from merge_land_harness import H0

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
