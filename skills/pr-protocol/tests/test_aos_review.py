"""Independent attestations exercised through actual CLIs, with an offline forge (#237)."""

import json
import os
import subprocess
from pathlib import Path

import pytest

S = Path(__file__).resolve().parents[1] / "scripts"
BASE, HEAD, FIX = ("1" * 40, "2" * 40, "3" * 40)
GH = """#!/usr/bin/env python3
from pathlib import Path
import json, sys
a = sys.argv[1:]
f = json.loads(Path('forge').read_text())
if a[0]=='repo': print('org/repo')
elif a[0]=='issue':
    print(json.dumps([] if a[1]=='list' else dict(labels=f['priority'])))
elif a[0]=='pr':
    print(f['headRefOid'] if '--jq' in a else json.dumps(f))
elif '-F' in a: Path('posted').write_text(sys.stdin.read());print(1)
elif 'files?' in a[1]: print(json.dumps(f['pages']))
elif 'comments?' in a[1]:
    for row in f['comments']: print(json.dumps(row))
elif 'comments/1' in a[1]: print(Path('posted').read_text())
elif 'reviews?' in a[1] or 'check-runs?' in a[1]: pass
else: sys.exit(2)
"""


class Example:
    def __init__(self, root):
        self.root = root
        self.file = root / "fleet.json"
        self.forge = dict(headRefOid=HEAD, baseRefOid=BASE, changedFiles=1, state="OPEN",
                          pages=[[dict(filename="code.py", changes=5)]], body="", labels=[], comments=[], priority=[])
        seats = {}
        for sid, role in dict(root="director",owner="owner",reader="reviewer",other="reviewer",cold="reviewer",
                              writer="implementer",merger="merger").items():
            run = dict(id="e-"+sid, thread="", session=sid, subagent="", harness="unknown", codexThread="",
                       model="model", effort="high", alias="test",version="v0.8.0")
            seats[sid] = dict(id=sid, skill="pr-"+role, parent=None if sid == "root" else "root" if sid in ("merger","owner") else "owner",
                              executions=[run],status="active",scope={"pr":7},lane=None)
        self.save(dict(schema=1, fleet="f", epoch=1, repository="org/repo", primary="test", seats=seats, history={},
                       assignments=dict(owner=dict(root="root", issues=[42],prs=[7],terminal="land"))))
        for tool, script in (("gh", GH), ("git", f"#!/bin/sh\necho {BASE}\n")):
            (root/tool).write_text(script)
            (root/tool).chmod(0o700)
        (self.root/"body").write_text("**LGTM**")
        self.package()

    def package(self, base=BASE):
        (self.root/"pkg").write_text(f"# Review package: PR #7 {base}..{self.forge['headRefOid']}\n## Diff\n+test")

    def save(self, data):
        self.file.write_text(json.dumps(data))

    def read(self):
        return json.loads(self.file.read_text())

    def run(self, sid, cmd, *args, rc=0, **env):
        (self.root/"forge").write_text(json.dumps(self.forge))
        seat = self.read()["seats"][sid]
        run = seat["executions"][-1]
        values = dict(os.environ, AOS_AGENT=sid,AOS_EXECUTION=run["id"],AOS_SKILL=seat["skill"], AOS_RUNTIME="unknown",
                      CLAUDE_CODE_SESSION_ID=run["session"], AOS_DIR=str(self.root), PATH=f"{self.root}:{os.environ['PATH']}")
        head = self.forge["headRefOid"]
        if cmd == "post":
            argv=[S/"aos-tag.sh","7",*args,"--head",head,"--body-file","body"]
        elif cmd == "check":
            argv=[S/"aos-fleet.py","check","--pr","7",*args]
        elif cmd == "attest":
            argv=[S/"aos_review.py",cmd,"--pr","7","--package","pkg","--plan",self.plan_id,*args]
        else:
            argv=[S/"aos_review.py",cmd,"--pr","7","--head",head,*args]
        proc=subprocess.run(argv, cwd=self.root, env=values|env, capture_output=True, text=True,timeout=20)
        assert proc.returncode == rc, (proc.args,proc.stdout,proc.stderr)
        if cmd=="plan" and not rc:
            self.plan_id=proc.stdout.split("|")[1]
        self.stderr = proc.stderr
        return proc.stdout if cmd == "check" or not rc else proc.stderr

    def plan(self,*args,**kw):
        return self.run("owner","plan","--reader","reader","--package","pkg",*args,**kw)

    def approve(self,sid="reader",**kw):
        return self.run(sid,"attest","--verdict","LGTM",**kw)

    def comment(self,action):
        self.forge["comments"].append(dict(id=len(self.forge["comments"])+1,created_at="2026-12-01T00:00:00Z",
            body=f"<!-- @aos action={action} skill=pr-owner agent=owner head={HEAD} v=2 -->\n**LGTM**"))


@pytest.fixture
def sample(tmp_path):
    return Example(tmp_path)


def test_reader_to_signoff(sample):
    x=sample
    assert "missing" in x.run("owner","post","signoff",rc=1)
    assert "class=standard" in x.plan()
    plan=x.plan_id
    x.plan()
    assert plan==x.plan_id
    assert "missing" in x.run("owner","verdict",rc=1)
    x.approve()
    x.approve()
    assert "already recorded" in x.run("reader","attest","--verdict","NON-BLOCKING",rc=1)
    assert x.run("owner","verdict")=="VERDICT|LGTM\n"
    assert x.run("owner","post","verdict")=="1\n"
    assert "current owner verdict" in x.run("owner","post","signoff",rc=1)
    x.comment("verdict")
    assert x.run("owner","post","signoff")=="1\n"
    assert "NEXT|check-landing|pr=7|" in x.stderr
    assert "action=signoff" in (x.root/"posted").read_text()
    assert "VERIFIED" in x.run("merger","verify")
    x.forge["headRefOid"]=FIX
    assert "VERIFIED" in x.run("merger","verify","--head",HEAD,"--exempt-head",FIX)
    assert "stale" in x.run("merger","verify",rc=1)


@pytest.mark.parametrize("action", ["finding","hold"])
def test_signoff_requires_clean_thread(sample,action):
    x=sample
    x.plan()
    x.approve()
    x.comment("verdict")
    x.comment(action)
    assert "open finding or standing hold" in x.run("owner","post","signoff",rc=1)
    assert not (x.root/"posted").exists()


@pytest.mark.parametrize("sid", ["owner","merger","writer","root","other"])
def test_wrong_actor(sample,sid):
    sample.plan()
    sample.approve(sid,rc=1)
    assert not sample.read()["reviews"]["7"]["results"]


@pytest.mark.parametrize("session",["owner","writer",""])
def test_unique_runtime(sample,session):
    x=sample
    data=x.read()
    data["seats"]["reader"]["executions"][0]["session"]=session
    x.save(data)
    x.plan()
    x.approve(rc=1)
    assert not x.read()["reviews"]["7"]["results"]


def test_cold_and_strictest_policy(sample):
    x=sample
    x.forge.update(body="Review depth: docs, 2 readers, no cold",priority=[dict(name="P0")])
    assert "NEED|class=security|reads=2|cold=1" in x.plan(rc=1)
    x.plan("--reader","other","--cold","cold")
    x.approve("cold",rc=1)
    x.approve()
    x.approve("other")
    x.run("owner","verify",rc=1)
    x.approve("cold")
    x.run("owner","verify")
    x.forge.update(body="Review depth: docs, 3 readers")
    assert "changed" in x.run("owner","verify",rc=1)


def test_early_block_and_replan(sample):
    x=sample
    x.plan("--cold","cold")
    x.run("reader","attest","--verdict","BLOCKS","--finding","F1")
    assert x.run("owner","verdict")=="VERDICT|BLOCKS\n"
    assert "must match" in x.run("owner","post","verdict",rc=1)
    assert "blocking" in x.run("owner","post","signoff",rc=1)
    assert "unresolved" in x.plan(rc=1)
    x.forge["headRefOid"]=FIX
    x.package(HEAD)
    x.plan()
    x.approve()
    x.run("owner","verify")


def test_edited_reader_cannot_certify_own_commit(sample):
    x=sample
    x.plan()
    x.run("reader","attest","--verdict","LGTM","--edited")
    x.forge["headRefOid"]=FIX
    x.package()
    x.plan()
    data=x.read()
    data["seats"]["reader"]["executions"][0]["session"]="rotated"
    x.save(data)
    assert "fresh reader" in x.approve(rc=1)
    x.run("owner","plan","--reader","other","--package","pkg")
    assert "no reviewer edits" in x.run("other","attest","--verdict","LGTM","--edited",rc=1)
    x.approve("other")
    x.run("owner","verify")


def test_cold_reader_cannot_be_a_previous_reader(sample):
    x=sample
    x.plan()
    x.approve()
    x.forge["headRefOid"]=FIX
    x.package()
    x.run("owner","plan","--reader","other","--cold","reader","--package","pkg")
    x.approve("other")
    assert "fresh" in x.approve(rc=1)


def test_bad_roster_and_stale_inputs(sample):
    x=sample
    x.forge["changedFiles"]=2
    assert "incomplete" in x.plan(rc=1)
    x.forge["pages"].append([dict(filename="security/check.py",changes=1)])
    assert "security" in x.plan(rc=1)
    assert "duplicate" in x.plan("--cold","reader",rc=1)
    x.plan("--cold","cold")
    assert "binding" in x.approve(rc=1,AOS_EXECUTION="stale")
    assert "wrong review plan" in x.run("reader","attest","--plan","stale","--verdict","LGTM",rc=1)
    with (x.root/"pkg").open("a") as f:
        f.write("modified")
    assert "package" in x.approve(rc=1)
    x.package()
    x.forge["headRefOid"]=FIX
    assert "head moved" in x.approve(rc=1)


def test_manual_classification(sample):
    x=sample
    directory=x.root/".aos-pr-skills/policy"
    directory.mkdir(parents=True)
    policy=directory/"pr-review.md"
    policy.write_text("Ask an independent classifier.")
    assert "classification required" in x.plan(rc=1)
    args=["classify","--class","docs","--reads","1","--cold","0"]
    x.run("owner",*args,rc=1)
    x.run("root",*args)
    assert "class=standard" in x.plan()
    x.approve()
    x.run("owner","verify")
    policy.write_text("New rule")
    x.run("owner","verify",rc=1)


def test_reports_exemption_must_be_explicit(sample):
    x=sample
    x.forge.update(body="Review depth: reports-only",pages=[[dict(filename="measure.md",changes=3)]])
    args=["classify","--class","reports","--reads","0","--cold","0"]
    x.run("root",*args,rc=1)
    directory=x.root/".aos-pr-skills/policy"
    directory.mkdir(parents=True)
    (directory/"docs-only-prs.md").write_text("Reports need zero reads.")
    assert "NEED" in x.run("owner","plan",rc=1)
    x.run("root",*args)
    x.run("owner","plan")
    x.run("owner","post","signoff")


def test_findings_only_policy(sample):
    x = sample
    cfg = x.root / ".aos-pr-skills/config/pr-skills.env"
    cfg.parent.mkdir(parents=True)
    cfg.write_text('AOS_REVIEW_FINDINGS_ONLY="security performance"\n')
    assert "edits=permission-required" in x.plan()
    x.run("reader","check","--action","commit")
    x.run("root","classify","--class","security","--reads","1","--cold","1")
    assert "edits=findings-only" in x.plan("--cold","cold")
    for sid in ("reader","cold"):
        for action in ("commit","push"):
            assert "no reviewer edits" in x.run(sid,"check","--action",action,rc=1)
    x.run("writer","check","--action","commit")
    assert "no reviewer edits" in x.run("reader","attest","--verdict","LGTM","--edited",rc=1)
    x.run("reader","attest","--verdict","BLOCKS","--finding","src:3")
    cfg.write_text('AOS_REVIEW_FINDINGS_ONLY="docs"\n')
    assert "stale review plan" in x.run("reader","check","--action","push",rc=1)
    cfg.write_text('AOS_REVIEW_FINDINGS_ONLY="securty"\n')
    assert "AOS_REVIEW_FINDINGS_ONLY" in x.plan(rc=2)


def test_classification_status(sample):
    x=sample
    data=x.read()
    seats=data["seats"]
    for sid in ("coord","sibling"):
        seats[sid]=dict(seats["root"],id=sid,skill="pr-coordinator",parent="root",lane="web",
                        executions=[dict(seats["root"]["executions"][0],id="e-"+sid,session=sid)])
    seats["owner"].update(parent="coord",lane="web")
    x.save(data)
    args=["classify","--class","docs","--reads","1","--cold","0"]
    before=x.file.stat().st_mtime_ns
    for sid in ("root","owner","coord"):
        assert x.run(sid,"status")=="CLASSIFICATION|7|missing\n"
    for sid in ("reader","sibling","merger"):
        x.run(sid,"status",rc=1)
    x.run("coord",*args,rc=1)
    assert x.file.stat().st_mtime_ns==before
    assert x.run("root",*args)=="CLASSIFIED|7\n"
    assert f"NEXT|wake-owner|pr=7|head={HEAD}|owner=owner" in x.stderr
    x.plan()
    x.approve()
    before=x.file.stat().st_mtime_ns
    for sid in ("owner","coord"):
        assert x.run(sid,"status")=="CLASSIFICATION|7|current|class=standard|reads=1|cold=0\n"
        assert x.run("root",*args)=="CLASSIFIED|7\n"
        assert "NEXT|" not in x.stderr
    assert x.file.stat().st_mtime_ns==before
    x.run("owner","verify")
    x.run("root",*args[:-1],"1")
    assert "NEXT|wake-owner" in x.stderr
    x.run("owner","verify",rc=1)
    x.forge["headRefOid"]=FIX
    x.run("owner","status","--head",HEAD,rc=1)
    assert x.run("coord","status")=="CLASSIFICATION|7|stale\n"
    x.run("root",*args)
    assert "NEXT|wake-owner" in x.stderr
    policy=x.root/".aos-pr-skills/policy/pr-review.md"
    policy.parent.mkdir(parents=True)
    policy.write_text("Changed review policy")
    assert x.run("owner","status")=="CLASSIFICATION|7|stale\n"
    x.run("root",*args)
    assert "NEXT|wake-owner" in x.stderr
    x.forge["priority"]=[dict(name="P0")]
    assert x.run("owner","status")=="CLASSIFICATION|7|stale\n"


def classified_clean_round(x):
    policy=x.root/".aos-pr-skills/policy/pr-review.md"
    policy.parent.mkdir(parents=True)
    policy.write_text("Ask the root.")
    x.forge["body"]="Test plan: unit\nReview depth: standard row"
    x.run("root","classify","--class","standard","--reads","1","--cold","0")
    x.plan()
    x.approve()
    x.run("owner","verify")
    return policy


@pytest.mark.parametrize("body", [
    "Test plan: unit\nReview depth: standard row\n\n## Gates\n- lint\n- tests\n\nCloses #42",
    "Test plan: unit\r\nreview depth:  Standard\trow  \r\n## Gates\r\n- lint",
])
def test_merge_body_edit_keeps_classification_and_reads(sample,body):
    x=sample
    classified_clean_round(x)
    plan=x.plan_id
    x.forge["body"]=body
    assert x.run("owner","status")=="CLASSIFICATION|7|current|class=standard|reads=1|cold=0\n"
    assert "VERIFIED|"+plan in x.run("owner","verify")
    x.plan()
    assert x.plan_id==plan
    x.run("owner","verify")


def change_depth(x, policy):
    x.forge["body"]="Test plan: unit\nReview depth: standard row, 2 readers"


def change_policy(x, policy):
    policy.write_text("Ask the root twice.")


def change_priority(x, policy):
    x.forge["priority"]=[dict(name="P1")]


def change_files(x, policy):
    x.forge["pages"][0].append(dict(filename="more.py",changes=1))
    x.forge["changedFiles"]=2


def change_issues(x, policy):
    data=x.read()
    data["assignments"]["owner"]["issues"].append(43)
    x.save(data)


@pytest.mark.parametrize("change", [change_depth, change_policy, change_priority, change_files, change_issues])
def test_meaningful_review_input_change_needs_root_and_new_reads(sample,change):
    x=sample
    policy=classified_clean_round(x)
    change(x, policy)
    assert x.run("owner","status")=="CLASSIFICATION|7|stale\n"
    assert x.run("owner","verify",rc=1).startswith("REFUSED|")
    assert "classification required" in x.plan(rc=1)


def test_new_package_or_head_needs_new_reads(sample):
    x=sample
    classified_clean_round(x)
    plan=x.plan_id
    with (x.root/"pkg").open("a") as f:
        f.write("\n+regenerated")
    x.plan()
    assert x.plan_id!=plan
    x.run("owner","verify",rc=1)
    x.approve()
    x.run("owner","verify")
    x.forge["headRefOid"]=FIX
    assert x.run("owner","status")=="CLASSIFICATION|7|stale\n"
    assert "wrong review head" in x.run("owner","verify","--head",HEAD,rc=1)


def test_spacing_cannot_create_a_cold_exemption(sample):
    x=sample
    x.forge["body"]="Review depth: standard, no cold"
    x.plan()
    x.approve()
    x.forge["body"]="Review depth: standard, no  cold"
    assert "review inputs changed" in x.run("owner","verify",rc=1)
    assert "NEED|class=standard|reads=1|cold=1" in x.plan(rc=1)
