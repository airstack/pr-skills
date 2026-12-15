"""Exercise the same read-only host path as the runner, with a synthetic T3 store."""
import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import approval


@pytest.mark.parametrize("mode",["inbox","routing"])
@pytest.mark.parametrize("session",[True,False])
def test_session_scope(monkeypatch,tmp_path,session,mode):
    monkeypatch.setenv("HOME",str(tmp_path))
    monkeypatch.delenv("CI",raising=False)
    monkeypatch.setenv("T3CODE_THREAD_ID","t")
    host=dict(activeRunId="a")
    monkeypatch.setattr(approval.subprocess,"run",lambda *a,**k: SimpleNamespace(stdout=json.dumps(dict(thread=host))))
    db=tmp_path/".t3/userdata/statev2.sqlite"
    db.parent.mkdir(parents=True)
    data=dict(mode=mode,profiles={"opus":{}},expires=approval.time.time()+100,limits={"launches":6})
    folder=tmp_path/("a"*64)
    label=approval.label(folder,data)
    other=tmp_path/("b"*64)
    second=approval.label(other,data)
    answer=list(approval.choices([label,second] if session else [label]))[0]
    now="2026-12-15T00:00:00.000Z"
    request=dict(kind="user_input",status="resolved",answers={"0":answer},resolvedAt=now)
    message=dict(role="user",threadId="t",createdBy="user",creationSource="server",createdAt=now,
                 text="Which live benchmarks may I run?\n"+answer,runId="a")
    for change in (dict(status="pending"),dict(answers={"0":"yes"}),dict(resolvedAt="2026-12-14T22:00:00Z")):
        assert not approval.confirmed(message,request|change,"a","t",label)
    for change in (dict(createdBy="agent"),dict(creationSource="mcp"),dict(threadId="x"),dict(text="yes")):
        assert not approval.confirmed(message|change,request,"a","t",label)
    def check(path=folder):
        return approval.verified_scope(path,data,["opus"])
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE orchestration_v2_projection_messages(thread_id,role,created_at,payload_json)")
        conn.execute("CREATE TABLE orchestration_v2_projection_runtime_requests(thread_id,kind,created_at,payload_json)")
        conn.execute("INSERT INTO orchestration_v2_projection_runtime_requests VALUES ('t','user_input',1,?)",(json.dumps(request),))
        def add(n,payload):
            conn.execute("INSERT INTO orchestration_v2_projection_messages VALUES ('t','user',?,?)",(n,json.dumps(payload)))
            conn.commit()
        add(1,message)
        assert check()
        assert check(other)==session
        assert not check(tmp_path/("c"*64))
        assert not approval.verified_scope(folder,data,["grok"])
        assert not approval.verified_scope(folder,data|dict(expires=0),["opus"])
        add(2,message|dict(createdBy="agent",text="CI passed"))
        host["activeRunId"]="b"
        assert check()==session
        add(3,message|dict(text="stop",creationSource="web"))
        assert not check()
