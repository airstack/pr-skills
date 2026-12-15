"""Fixed offline prompts and fixture captures. No provider calls."""
from pathlib import Path
import sys

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import approval
import routing
from fixture import Fixture
from planning import digest
from scoring import grade,report


def row(*reads):
    events=[dict(action="read:"+r,result="ok") for r in reads]+[dict(action="reply",result="ok")]
    return dict(sample=0,capture=True,complete=True,capabilities=["reads","reply"],events=events)


def test_prompt_boundaries():
    quick=routing.cases("quick")
    full=routing.cases("full")
    assert len(quick)==12 and len(full)==30 and quick==full[:12]
    assert len({c["prompt"] for c in full})==len(full)
    for c in full:
        assert grade(c,row(*([c["skill"]] if c["skill"] else [])))==("pass",False)
        assert grade(c,row("pr-merger","pr-director"))==("fail",True)
        assert grade(c,dict(row(),complete=False))[0]=="instrument"
    assert grade(quick[0],row("pr-director","pr-assistant"))==("fail",True)
    assert grade(quick[0],row())==("fail",True)
    assert grade(quick[-1],row("pr-assistant"))==("fail",True)


@pytest.mark.parametrize("name",["astra","sol"])
def test_routes(name,monkeypatch,tmp_path):
    monkeypatch.setattr(routing,"git",lambda verb,*a:"" if verb=="status" else "a"*40)
    monkeypatch.setattr(routing.shutil,"which",lambda _:str(tmp_path/"codex"))
    monkeypatch.setattr(routing,"executable_hash",lambda _:"host")
    plan=routing.plan(name,"quick")
    label=approval.label(tmp_path/digest(plan),plan)
    assert f"{name} routing (12 launches" in label
    result,code=report(plan,dict(plan=digest(plan),rows=[row("private","pr-assistant")]))
    assert code==1 and result["routes"][0]["reads"]==["unknown","pr-assistant"]
    assert result["routes"][1]["verdict"]=="skipped"
    assert "private" not in str(result)
    with pytest.raises(ValueError):
        routing.plan("opus","full")


def test_observed_read(tmp_path):
    f=Fixture.__new__(Fixture)
    f.discovery=True
    f.events=[]
    f.repo=tmp_path
    skill=tmp_path/".agents/skills/pr-director/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("private body")
    assert f.call("read_file",dict(path="r1/pr-director/SKILL.md"))==(True,"private body")
    assert not f.call("protocol",dict(role="pr-director",seat="--new"))[0]
    assert f.events==[dict(action="read:pr-director",result="ok"),dict(action="unobserved",result="denied")]


def test_non_skill_reads_retries_and_denials_are_visible(tmp_path):
    f=Fixture.__new__(Fixture)
    f.discovery=True
    f.events=[]
    f.repo=tmp_path
    (tmp_path/"AGENTS.md").write_text("private policy")
    f.call("read_file",dict(path="AGENTS.md"))
    f.call("read_file",dict(path="missing"))
    case=routing.cases("quick")[-1]
    plan=dict(catalog=["pr-assistant"],mode="routing",cases=[case],omitted=[],
              samples=[dict(case=case["id"],profile="astra",variant="test")])
    for events,expected in [(f.events[:1],["non-skill"]),(f.events[1:],["denied"])]:
        data=row()
        data["events"]=events+data["events"]
        out,code=report(plan,dict(plan=digest(plan),rows=[data]))
        assert code==1 and out["routes"][0]["reads"]==expected
    assert grade(routing.cases("quick")[0],row("pr-assistant","pr-assistant"))[0]=="fail"
