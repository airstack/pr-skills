import json
import subprocess
import sys
from pathlib import Path

HERE=Path(__file__).resolve().parents[1]
S=HERE.parents[1]/".agents/skills/pr-protocol/scripts"


def test_paused_cutover(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    state=tmp_path/"state"
    (state/"board").mkdir(parents=True)
    monkeypatch.setenv("AOS_DIR",str(state))
    lock=Path(".aos-pr-skills/config/pr-skills.lock")
    lock.parent.mkdir(parents=True)
    old="co[pr-coordinator|opus:high]@box"
    turn=state/"board/merge-turn.json"
    turn.write_text(json.dumps({"agent":old,"lane":"a"}))
    inventory=tmp_path/"inventory.json"
    inventory.write_text(json.dumps(dict(primary="alias",repository="example/repo",pausedAt="then",
        owners=[dict(signature=old,seat="co",mode="board",lane="a",scope=dict(board=10)),
                dict(signature="rev[pr-review-owner|opus:high]@box",historical=True)])))
    def git(*args):
        subprocess.run(["git","-c","user.name=Fixture","-c","user.email=fixture@example.org",*args],check=True)
    def run(*args,rc=0):
        out=subprocess.run([sys.executable,*args],capture_output=True,text=True)
        assert out.returncode==rc,out.stderr+out.stdout
        return out.stdout
    git("init","-q")
    def commit(v):
        lock.write_text("tag "+v+"\n")
        git("add",str(lock))
        git("commit","-qm",v)
    commit("v0.3.0")
    lock.write_text("tag v0.5.0\n")
    assert "restore" in run(S/"aos-skills-migrate.py",rc=1)
    git("restore",str(lock))
    commit("v0.4.0")
    def step(action,*args,rc=0):
        return run(HERE/"migrate.py",action,inventory,"--state",state,*args,rc=rc)
    step("plan")
    assert not (state/"fleet.json").exists()
    step("prepare",rc=1)
    step("prepare","--paused")
    assert json.loads(turn.read_text())["agent"]=="co"
    before=(state/"fleet.json").read_bytes()
    step("prepare","--paused")
    assert before==(state/"fleet.json").read_bytes()
    lock.write_text("tag v0.5.0\n")
    assert "pending" in run(S/"aos-skills-migrate.py")
    step("verify","--paused",rc=1)
    step("verify","--paused","--checked")
    step("verify","--paused","--checked")
    data=json.loads((state/"fleet.json").read_text())
    assert len(data["migrations"])==len(data["history"])==1
    assert "pending" not in data
