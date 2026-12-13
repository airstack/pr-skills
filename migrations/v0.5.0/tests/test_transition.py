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
    old="old[pr-coordinator|opus:high]@box"
    (state/"board/state-lane-a-old.json").write_text('{"last_id":123}')
    records=state/"fleet/seats"
    records.mkdir(parents=True)
    legacy=records/"thread-a.json"
    legacy.write_text(json.dumps(dict(skill="pr-coordinator",agent=old,thread="private",session="session")))
    turn=state/"board/merge-turn.json"
    turn.write_text(json.dumps({"agent":old,"lane":"a"}))
    inventory=tmp_path/"inventory.json"
    inventory.write_text(json.dumps(dict(primary="alias",repository="example/repo",pausedAt="then",
        owners=[dict(signature=old,seat="co",mode="board",lane="a",scope=dict(board=10)),
                dict(signature="rev[pr-review-owner|opus:high]@box",historical=True)])))
    def git(*args):
        subprocess.run(["git","-c","core.hooksPath=/dev/null","-c","user.name=Fixture","-c","user.email=fixture@example.org",*args],check=True)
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
    assert json.loads((state/"board/state-lane-a-co.json").read_text())["last_id"]==123
    assert not legacy.exists() and (state/"migration-v0.5.0/thread-a.json").exists()
    assert json.loads((state/"fleet.json").read_text())["seats"]["co"]["executions"][0]["thread"]=="private"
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


def test_original_updater_crosses_the_boundary(tmp_path,monkeypatch):
    """Use the tagged client when history is present. No network and no consumer writes outside tmp_path."""
    import shutil
    import pytest
    import os
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE","1")
    for k in list(os.environ):
        if k.startswith("AOS_"):
            monkeypatch.delenv(k)
    def git(root,*args):
        return subprocess.run(["git","-c","core.hooksPath=/dev/null","-c","user.name=Fixture","-c","user.email=f@example.org",*args],
                               cwd=root,capture_output=True,check=True).stdout
    if subprocess.run(["git","rev-parse","--verify","v0.4.0^{commit}"],cwd=S,capture_output=True).returncode:
        pytest.skip("a shallow checkout without the v0.4.0 client")
    up=tmp_path/"up"
    repo=tmp_path/"consumer"
    for root in [up,repo]:
        root.mkdir()
        git(root,"init","-q")
    rel=Path(".agents/skills/pr-protocol/scripts")
    (up/rel).mkdir(parents=True)
    tool="aos-skills-update.py"
    for filename in (tool,"aos_env.py","aos_tokens.py","aos_migrate.py","aos-skills-migrate.py"):
        (up/rel/filename).write_bytes(git(S,"show",f"v0.4.0:{rel}/{filename}"))
    def tag(v):
        git(up,"add","-A")
        git(up,"commit","-qm",v)
        git(up,"tag",v)
    tag("v0.4.0")
    monkeypatch.setenv("AOS_SKILLS_UPSTREAM",up.as_uri())
    state=tmp_path/"state"
    state.mkdir()
    monkeypatch.setenv("AOS_DIR",str(state))
    def call(*args):
        result=subprocess.run([sys.executable,*args],cwd=repo,text=True,capture_output=True)
        assert result.returncode==0,result.stdout+result.stderr
        return result.stdout
    call(up/rel/tool,"merge","v0.4.0")
    git(repo,"add","-A")
    git(repo,"commit","-qm","baseline")
    (up/rel/"aos_migrate.py").unlink()
    for filename in (tool,"aos_env.py","aos_tokens.py","aos-skills-migrate.py"):
        shutil.copy2(S/filename,up/rel/filename)
    (up/"migrations/v0.5.0").mkdir(parents=True)
    (up/"migrations/v0.5.0/README.md").write_text("transition")
    tag("v0.5.0")
    inventory=tmp_path/"inventory.json"
    inventory.write_text(json.dumps(dict(repository="test/test",primary="build",pausedAt="then",owners=[])))
    args=[inventory,"--state",state,"--paused"]
    call(HERE/"migrate.py","prepare",*args)
    assert "MIGRATE|pending|v0.5.0|fleet|verify" in call(repo/rel/tool,"run","v0.5.0")
    assert not (repo/"migrations").exists()
    call(HERE/"migrate.py","verify",*args,"--checked")
    assert "MIGRATE|pending" not in call(repo/rel/tool,"check")
