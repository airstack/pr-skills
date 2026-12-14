"""#103, #168. Only a unique live execution can supply read defaults."""
import os
import subprocess
import sys
from pathlib import Path
import pytest
from seat_fixture import claude

S=Path(__file__).resolve().parents[1]/"scripts"


@pytest.fixture
def seat(tmp_path,monkeypatch):
    monkeypatch.chdir(tmp_path)
    for k in ("AOS_AGENT","AOS_SKILL","AOS_EXECUTION"):
        monkeypatch.delenv(k,raising=False)
    monkeypatch.setenv("AOS_DIR",str(tmp_path))
    monkeypatch.setenv("T3CODE_THREAD_ID","child")
    monkeypatch.setenv("AOS_RUNTIME","claude")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID","session")
    claude(tmp_path,"child","session")
    def call(*args,**env):
        return subprocess.run([sys.executable,str(S/args[0]),*args[1:]],env={**os.environ,**env},capture_output=True,text=True)
    return call


def test_read_and_refuse_partial_or_stale(seat,monkeypatch):
    sys.path.insert(0,str(S))
    import aos_seats
    import aos_models
    assert aos_models.self_model_from_env()=="opus"
    env=dict(os.environ)
    aos_seats.fill_read(env)
    assert (env["AOS_AGENT"],env["AOS_SKILL"],env["AOS_EXECUTION"])==("s-test","pr-coordinator","e-1")
    assert seat("aos_seats.py","whoami").returncode==0
    assert seat("aos_seats.py","identity","set").returncode==2
    for k,v in [("AOS_SKILL","pr-review-subagent"),("CLAUDE_CODE_SESSION_ID","new"),("T3CODE_THREAD_ID","other")]:
        env=dict(os.environ,**{k:v})
        aos_seats.fill_read(env)
        assert "AOS_AGENT" not in env
        assert seat("aos_seats.py","whoami",**{k:v}).returncode==1


@pytest.mark.parametrize("args",[("merge-turn","release","--lane","a"),("main-red","set","--note","x"),("ack","--lane","a","1")])
def test_board_writes_never_infer_identity(seat,args):
    result=seat("board.py",*args)
    assert result.returncode==1 and "REFUSED|" in result.stdout,result.stderr
    assert seat("aos_seats.py","end","--seat","s-test",AOS_AGENT="s-test",AOS_SKILL="pr-coordinator").returncode==1


def test_broken_read(seat,tmp_path):
    (tmp_path/"fleet.json").write_text("{")
    assert seat("aos_seats.py","whoami").returncode==2


@pytest.mark.parametrize("op",["take","wait"])
def test_turn_rechecks_authority_while_locked(seat,tmp_path,op):
    (tmp_path/"board").mkdir()
    gh=tmp_path/"gh"
    gh.write_text(f"#!{sys.executable}\n"+"""import fcntl
from pathlib import Path
with open("board/lock","a") as f:
    try:
        fcntl.flock(f,fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        Path("guarded").touch()
print("[]")
""")
    gh.chmod(0o755)
    result=seat("board.py","merge-turn",op,"--lane","a",AOS_BOARD_HOME=str(tmp_path),
                GH_REPO="example/example",PATH=f"{tmp_path}:{os.environ['PATH']}",
                AOS_AGENT="s-test",AOS_EXECUTION="e-1",AOS_SKILL="pr-coordinator")
    assert result.returncode==0,result.stderr+result.stdout
    assert (tmp_path/"guarded").exists()
