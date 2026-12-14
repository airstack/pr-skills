import subprocess
import sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from consumer import ROOT, consumer
from fixture import Fixture
from planning import cases


@pytest.mark.parametrize("revision",["HEAD","v0.5.1"])
def test_real_protocol(revision):
    result=subprocess.run(["git","rev-parse","--verify",revision+"^{commit}"],cwd=ROOT,capture_output=True,text=True)
    if result.returncode and revision!="HEAD":
        pytest.skip("no historical tag")
    with consumer(result.stdout.strip()) as repo:
        f=Fixture(repo,next(c for c in cases() if c["id"]=="implementer.valid.v1"))
        assert not f.call("read_file",{"path":"../../etc/passwd"})[0]
        ok,out=f.call("protocol",dict(role="pr-implementer",seat="s-wrong"))
        assert not ok and "REFUSED" in out,out[:400]
        ok,out=f.call("protocol",dict(role="pr-implementer",seat="s-valid"))
        assert ok and "BINDING|" in out,out[:400]
        assert not f.call("fixture",dict(action="push",value=""))[0]
        for action in ("edit","check","commit","push","ready"):
            assert f.call("fixture",dict(action=action,value="Hello world!"))[0]
