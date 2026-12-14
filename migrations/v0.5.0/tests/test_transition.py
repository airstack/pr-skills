import json
import os
import pytest
import subprocess
import sys
from pathlib import Path

HERE=Path(__file__).resolve().parents[1]
ROOT=next(p for p in HERE.parents if (p/"pr-skills.json").is_file())
S=ROOT/json.loads((ROOT/"pr-skills.json").read_text())["skills"]/"pr-protocol/scripts"


@pytest.fixture(autouse=True)
def forge(tmp_path,monkeypatch):
    db=tmp_path/"github.json"
    db.write_text("{}")
    gh=tmp_path/"gh"
    gh.write_text(f"#!{sys.executable}\n"+"""import os,json,sys
rows=json.load(open(os.environ["FIXTURE_GITHUB"]))
endpoint=sys.argv[-1].split("?",1)[0].split("/",3)[3]
print(json.dumps([rows.get(endpoint,[])]))
""")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH",str(tmp_path)+os.pathsep+os.environ["PATH"])
    monkeypatch.setenv("FIXTURE_GITHUB",str(db))
    return db


def test_paused_cutover(tmp_path,monkeypatch,forge):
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
    active=dict(number=10,labels=[dict(name="active-board")],body="beat\nPrevious board: #9")
    def act(raw):
        return dict(body=f"<!-- @aos action=hold skill=pr-review-owner agent={raw} -->")
    history={"issues":[active,dict(number=12,pull_request={})],"issues/10/comments":[act(old)],
             "issues/9/comments":[act("rev[pr-review-owner|opus:high]@box")],
             "pulls/12/reviews":[act("missing[pr-review-owner|opus:high]@box")]}
    forge.write_text(json.dumps(history))
    refused=step("plan",rc=1)
    assert "unmapped GitHub" in refused and all(f"#{n}|" in refused for n in [9,10,12])
    step("prepare","--paused",rc=1)
    assert not (state/"fleet.json").exists()
    history["pulls/12/reviews"]=[]
    forge.write_text(json.dumps(history))
    step("plan")
    assert not (state/"fleet.json").exists()
    step("prepare",rc=1)
    saved=legacy.read_text()
    legacy.write_text(json.dumps(dict(skill="pr-coordinator",agent=old)))
    assert "incomplete legacy" in step("prepare","--paused",rc=1)
    legacy.write_text(saved)
    header=step("prepare","--paused").splitlines()[-1]
    assert not (state/"board/state-lane-a-old.json").exists()
    assert json.loads(turn.read_text())["agent"]=="co"
    assert json.loads((state/"board/state-lane-a-co.json").read_text())["last_id"]==123
    assert not legacy.exists() and (state/"migration-v0.5.0/thread-a.json").exists()
    assert json.loads((state/"fleet.json").read_text())["seats"]["co"]["executions"][0]["thread"]=="private"
    before=(state/"fleet.json").read_bytes()
    step("prepare","--paused")
    assert before==(state/"fleet.json").read_bytes()
    lock.write_text("tag v0.5.0\n")
    assert "pending" in run(S/"aos-skills-migrate.py")
    assert "authority mismatch" in step("verify","--paused","--checked",rc=1)
    active["body"]="beat\n"+header+"\nPrevious board: #9"
    forge.write_text(json.dumps(history))
    step("verify","--paused",rc=1)
    step("verify","--paused","--checked")
    step("verify","--paused","--checked")
    data=json.loads((state/"fleet.json").read_text())
    assert len(data["migrations"])==len(data["history"])==1
    assert "pending" not in data
    (state/"board/state-lane-a-co.json").write_text('{"last_id":456}')
    assert "complete" in step("plan")


@pytest.mark.parametrize("skip",[False,True])
def test_original_updater_crosses_the_boundary(tmp_path,monkeypatch,skip):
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
    def client(version):
        for filename in (tool,"aos_env.py","aos_tokens.py","aos_migrate.py","aos-skills-migrate.py"):
            (up/rel/filename).write_bytes(git(S,"show",f"{version}:{rel}/{filename}"))
    def tag(v):
        (up/"CHANGELOG.md").write_text("## "+v+"\n")
        git(up,"add","-A")
        git(up,"commit","-qm",v)
        git(up,"tag",v)
    client("v0.3.0")
    tag("v0.3.0")
    client("v0.4.0")
    tag("v0.4.0")
    monkeypatch.setenv("AOS_SKILLS_UPSTREAM",up.as_uri())
    state=tmp_path/"state"
    state.mkdir()
    monkeypatch.setenv("AOS_DIR",str(state))
    def call(*args):
        result=subprocess.run([sys.executable,*args],cwd=repo,text=True,capture_output=True)
        assert result.returncode==0,result.stdout+result.stderr
        return result.stdout
    call(up/rel/tool,"merge","v0.3.0" if skip else "v0.4.0")
    unrelated=repo/"unrelated"
    unrelated.write_text("original")
    git(repo,"add","-A")
    git(repo,"commit","-qm","baseline")
    (up/rel/"aos_migrate.py").unlink()
    for filename in (tool,"aos_env.py","aos_tokens.py","aos-skills-migrate.py","aos_state.py"):
        shutil.copy2(S/filename,up/rel/filename)
    (up/"migrations/v0.5.0").mkdir(parents=True)
    (up/"migrations/v0.5.0/README.md").write_text("transition")
    tag("v0.5.0")
    if skip:
        unrelated.write_text("keep me")
        lock=".aos-pr-skills/config/pr-skills.lock"
        result=subprocess.run([sys.executable,repo/rel/tool,"run","v0.5.0"],cwd=repo,capture_output=True,text=True)
        assert result.returncode==1 and "restore" in result.stdout,result.stdout
        assert "tag v0.5.0" in (repo/lock).read_text() and not (repo/rel/"aos_migrate.py").exists()
        introduced=repo/rel/"aos_state.py"
        assert introduced.read_bytes()==(S/"aos_state.py").read_bytes()
        introduced.unlink()
        git(repo,"restore","--source=HEAD","--staged","--worktree","--",lock,str(rel))
        assert not git(repo,"diff","HEAD","--",lock,str(rel))
        assert not git(repo,"status","--porcelain","--",lock,str(rel))
        call(repo/rel/tool,"run","v0.4.0")
        git(repo,"add","--",lock,str(rel))
        git(repo,"commit","-qm","v0.4.0")
    inventory=tmp_path/"inventory.json"
    inventory.write_text(json.dumps(dict(repository="test/test",primary="build",pausedAt="then",owners=[])))
    args=[inventory,"--state",state,"--paused"]
    call(HERE/"migrate.py","prepare",*args)
    assert "MIGRATE|pending|v0.5.0|fleet|verify" in call(repo/rel/tool,"run","v0.5.0")
    assert not (repo/"migrations").exists()
    call(HERE/"migrate.py","verify",*args,"--checked")
    assert "MIGRATE|pending" not in call(repo/rel/tool,"check")
    if skip:
        assert unrelated.read_text()=="keep me"


def test_invalid_runtime_and_external_lock_are_refusals(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    inventory=tmp_path/"inventory.json"
    owner=dict(signature="x[pr-director|opus:medium]@box",seat="x",mode="role")
    command=[sys.executable,HERE/"migrate.py","plan",inventory,"--state",tmp_path]
    for field in ("id","machine","model"):
        owner["runtime"]={field:"override"}
        inventory.write_text(json.dumps(dict(repository="acme/test",primary="build",pausedAt="then",owners=[owner])))
        result=subprocess.run(command,capture_output=True,text=True)
        assert result.returncode==1 and "invalid runtime" in result.stdout
    monkeypatch.setenv("AOS_SKILLS_LOCK",str(tmp_path.parent/"outside.lock"))
    result=subprocess.run([sys.executable,S/"aos-skills-migrate.py"],capture_output=True,text=True)
    assert result.returncode==1 and "inside the repo" in result.stdout
