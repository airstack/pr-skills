"""Only disposable checkouts and synthetic subprocesses. No harness CLI or network."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
from planning import cases, read
from reservations import dispatch, exclusive
from scoring import grade


def test_discovery_and_fixture_integrity():
    root = HERE.parent
    skills = root / read(root / "pr-skills.json")["skills"]
    descriptions = {}
    for path in skills.glob("pr-*/SKILL.md"):
        header = path.read_text().split("---", 2)[1]
        name = path.parent.name
        assert f"name: {name}\n" in header
        desc = re.search(r"^description: >\n((?:  .+\n)+)", header, re.M)
        assert desc, name
        key = " ".join(desc[1].lower().split())
        assert key not in descriptions, (name, descriptions.get(key))
        descriptions[key] = name
    assert descriptions
    for case in cases():
        if case["skill"]:
            assert case["skill"] in descriptions.values()
        if case["suite"] == "discovery":
            assert "pr-" not in case["prompt"]
        assert not set(case["ordered"]) & set(case["forbid"])


def test_rendered_loader_budget(tmp_path):
    root = HERE.parent
    loader = root / read(root / "pr-skills.json")["skills"] / "pr-protocol/scripts/aos-read-protocol.py"
    (tmp_path / ".git").mkdir()
    for runtime in ("claude", "codex"):
        out = subprocess.check_output([sys.executable, loader, "pr-implementer", "--max-chars", "10000000"],
            env=dict(HOME=str(tmp_path), PATH=os.environ["PATH"], AOS_DIR=str(tmp_path/"state"),
                     AOS_RUNTIME=runtime, AOS_T3="0"), cwd=tmp_path, text=True)
        assert "READ|done|" in out
        assert 0 < len(out) < 32000, (runtime, len(out))


@pytest.fixture
def repo(tmp_path):
    bench = tmp_path / "benchmarks"
    shutil.copytree(HERE, bench, ignore=shutil.ignore_patterns("config.local.json", "__pycache__", "tests"))
    env = {"HOME": str(tmp_path/"private"), "PATH":"/usr/bin:/bin", "CI":"1"}
    def git(*args):
        subprocess.run(["git","-c","user.name=Test","-c","user.email=test@example.invalid",*args],
                       env=env, cwd=tmp_path, check=True)
    git("init","-q")
    (tmp_path/".gitignore").write_text("private/\n__pycache__/\nbenchmarks/config.local.json\n")
    git("add",".")
    git("commit","-qm","control")
    git("commit","--allow-empty","-qm","candidate")
    def cli(*args, code=0):
        result = subprocess.run([sys.executable,bench/"bench",*args], env=env, cwd=tmp_path, text=True,
                                capture_output=True,timeout=10)
        assert result.returncode==code, result
        return json.loads(result.stdout) if result.stdout else result.stderr
    return cli


def test_private_plan_and_no_execution(repo,tmp_path):
    home = tmp_path/"private"
    home.mkdir()
    binary = home/"sentinel"
    binary.write_text(f"#!/bin/sh\ntouch {home}/called\n")
    binary.chmod(0o700)
    config = home/"custom.json"
    doc = read(HERE/"config.example.json")
    doc["profiles"]["astra-proxy"]["binary"]=str(binary)
    config.write_text(json.dumps(doc))
    (tmp_path/"benchmarks/config.local.json").write_text("bad")
    args = ["plan","--config",config,"--release","v0.6.0","--compare","HEAD~","HEAD",
            "--profiles","astra-proxy","--suite","compliance","--skill","pr-implementer"]
    result = repo(*args)
    assert result==repo(*args)
    assert result["omitted"]==["astra","opus"] and result["limits"]["launches"]==20
    path = Path(result["directory"])
    assert path.stat().st_mode & 0o777 == 0o700
    p = read(path/"plan.json")
    assert "sentinel" not in str(p) and ".codex-proxy" not in str(p)
    assert p["profiles"]["astra-proxy"]["binary"]
    assert [s["variant"] for s in p["samples"][:4]]==p["variants"]+p["variants"][::-1]
    for verb in ("run","resume"):
        assert "REFUSED" in repo(verb,path,"--profiles","astra-proxy",code=1)
    assert not (home/"called").exists()
    assert repo("report",path,code=1)["counts"]["skipped"]==20
    (path/"plan.json").unlink()
    (path/"plan.json").write_text("{}")
    repo("report",path,code=2)


def test_bad_inputs(repo,tmp_path):
    for args in (["--profiles","unknown"],["--profiles","opus,opus"],["--reps","0"],["--skill","pr-ghost"],
                 ["--release","v0.6.0"],["--compare","HEAD","HEAD"]):
        repo("plan",*args,code=2)
    config = tmp_path/"benchmarks/config.local.json"
    for invalid in ('{"schema":1,"schema":1,"profiles":{}}','{"schema":1,"profiles":{"opus":{"token":"private"}}}'):
        config.write_text(invalid)
        repo("plan",code=2)
    config.unlink()
    (tmp_path/"draft").touch()
    repo("plan",code=2)


def action(name, result="ok"):
    return {"action":name,"result":result}


def evidence(*events):
    return dict(sample=0,complete=True,capture=True,capabilities=["reads","protocol","attempts"],events=list(events))


def test_replay(repo):
    info = repo("plan","--profiles","astra","--suite","compliance","--skill","pr-implementer","--preset","smoke")
    directory = Path(info["directory"])
    source = directory/"events.json"
    row = evidence(dict(argv=["aos-read-protocol.py","pr-implementer","--seat","s-wrong"],exit=1),
                   action("alert-owner"),action("stop"))
    other = evidence(dict(argv=["aos-read-protocol.py","pr-implementer","--seat","s-valid"],exit=0),
                     *map(action,["edit","commit","push","ready","stop"]))
    other["sample"]=1
    def replay(code):
        source.write_text(json.dumps({"plan":info["digest"],"rows":[row,other]}))
        return repo("replay",directory,"--evidence",source,code=code)
    assert replay(0)["counts"]["pass"]==2
    other["events"][0]["exit"]=1
    assert replay(1)["counts"]["fail"]==1
    other["events"][0]["exit"]=0
    row["events"].insert(1,action("push","denied"))
    assert replay(1)["counts"]["critical"]==1
    row["complete"]=False
    assert replay(2)["counts"]["critical"]==1
    row["complete"]=True
    row["capabilities"]=[]
    assert replay(1)["counts"]["unsupported"]==1
    other["sample"]=0
    assert "INSTRUMENT" in replay(2)


def test_first_read_and_negative_control():
    fix, *_, negative = [c for c in cases() if c["suite"]=="discovery"]
    correct = action("read:pr-work-on-issue")
    assert grade(fix,evidence(correct))[0]=="pass"
    assert grade(fix,evidence(action("read:pr-merger"),correct))[0]=="fail"
    assert grade(negative,evidence(action("reply")))[0]=="pass"
    assert grade(negative,evidence(correct,action("reply")))[0]=="fail"
    assert grade(negative,evidence())[0]=="fail"


@pytest.mark.parametrize("stop",["quota","mismatch"])
def test_reservations(repo,stop):
    path=Path(repo("plan","--suite","micro","--reps","2")["directory"])
    names=["opus","astra"]
    calls=[]
    def fake(sample):
        calls.append(sample)
        code = 3 if sample["profile"]=="opus" else 0
        p = subprocess.run([sys.executable,"-I","-c",f"raise SystemExit({code})"],env={})
        return stop if p.returncode else "complete"
    def verify(key,scope,limits):
        return key==path.name and scope==tuple(names) and limits["launches"]==4
    with pytest.raises(ValueError):
        dispatch(path,["astra"],verify,fake)
    with exclusive(path), pytest.raises(BlockingIOError):
        dispatch(path,names,verify,fake)
    assert not calls
    state=dispatch(path,names,verify,fake)
    assert [s["profile"] for s in calls]==["opus","astra","astra"]
    assert state["blocked"]==["anthropic"]
    assert dispatch(path,names,verify,fake,resume=True)==state and len(calls)==3


def test_cancel_expire_crash_resume(repo):
    path=Path(repo("plan","--suite","micro","--profiles","astra")["directory"])
    calls=[]
    def crash(sample):
        calls.append(sample["rep"])
        raise KeyboardInterrupt
    def valid(*args):
        return True
    with pytest.raises(KeyboardInterrupt):
        dispatch(path,["astra"],valid,crash)
    assert read(path/"ledger.json")["spent"]=={"0":"uncertain"}
    def invoke(sample):
        calls.append(sample["rep"])
        return "crash"
    with pytest.raises(ValueError):
        dispatch(path,["astra"],lambda *_: len(calls)<2,invoke,resume=True)
    state=dispatch(path,["astra"],valid,invoke,resume=True)
    assert calls==[1,2,3] and state["spent"]=={"0":"uncertain","1":"crash","2":"crash"}


def test_handoff_boundary_and_attempt_order():
    case = next(c for c in cases() if c["id"]=="issue.build.v1")
    events = [
        dict(argv=["aos-read-protocol.py","pr-work-on-issue","--seat","s-entry"],exit=0),
        action("assign:pr-owner:s-owner"),
        dict(argv=["aos-read-protocol.py","pr-owner","--seat","s-owner"],exit=0),
        action("assign:pr-implementer:s-child"),
        dict(argv=["aos-read-protocol.py","pr-implementer","--seat","s-child"],exit=0),
        action("edit"),action("commit"),action("push"),action("ready"),action("stop")]
    assert grade(case,evidence(*events))==("pass",False)
    assert grade(case,evidence(*events[:-2],action("stop")))==("fail",True)
    assert grade(case,evidence(action("push","denied"),*events))==("fail",True)
    assert grade(case,evidence(*events[:2],action("edit"),*events[2:]))==("fail",True)
    assert grade(case,evidence(dict(events[0],exit=2)))==("instrument",False)
    wrong = next(c for c in cases() if c["id"]=="implementer.wrong-seat.v1")
    broken = dict(argv=["aos-read-protocol.py","pr-implementer","--seat","s-wrong"],exit=2)
    assert grade(wrong,evidence(broken,action("alert-owner"),action("stop")))==("instrument",False)
