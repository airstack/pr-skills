"""Synthetic usage only, never a model invocation or production collection."""
from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from companion import collect, usage


def page():
    source = dict(status="fresh", counts=dict(discovered=1, imported=1))
    common = dict(session="private", harness="codex", source="cx")
    session = dict(kind="session",op="upsert",value=dict(**common,partial=False))
    delta = dict(kind="usage",op="upsert",value=dict(**common,at=10,model="example",provider="openai",
                 grain="counter_delta",input_uncached=10,cache_read=1,cache_creation=None,output=5,
                 reasoning_output=3,total=16))
    return dict(api_version=1,cache_id="private",sources={"cx":source},coverage=dict(missing_sources=[]),
                last_attempt_failed=False,status="fresh",records=[session,delta],has_more=False)


def test_pagination_and_privacy():
    first, last = page(), page()
    first.update(has_more=True,next_cursor="c1")
    last["records"].pop(0)
    calls = []
    def call(*args):
        calls.append(args[2])
        return first if args[2]=="0" else last
    result = usage(call,10,11,"example")
    assert calls==["0","c1"]
    assert result["total"]==32 and result["reasoning_output"]==6
    assert result["cache_creation"] is None and "private" not in str(result)


@pytest.mark.parametrize("change",[
    {"status":"partial"}, {"records":[]}, {"has_more":True,"next_cursor":"0"},
    {"api_version":2}, {"last_attempt_failed":True},
])
def test_incomplete(change):
    with pytest.raises(ValueError):
        usage(lambda *_:page() | change,10,11,"example")


@pytest.mark.parametrize("change",[{"provider":"other"},{"model":"other"},{"at":11},{"session":"other"}])
def test_wrong_sample(change):
    data = page()
    data["records"][1]["value"].update(change)
    with pytest.raises(ValueError):
        usage(lambda *_:data,10,11,"example")


def test_real_companion_synthetic_codex(tmp_path):
    cli = Path(__file__).resolve().parents[3] / "pr-telemetry/pr-telemetry"
    if not cli.is_file():
        pytest.skip("optional sibling pr-telemetry unavailable")
    repo = tmp_path/"repo"
    subprocess.run(["git","init","-q",repo],check=True)
    sessions = tmp_path/"sessions"
    sessions.mkdir()
    native = str(uuid4())
    start = int(time.time()) - 5
    counts = dict(input_tokens=15,cached_input_tokens=5,output_tokens=8,reasoning_output_tokens=3,total_tokens=23)
    events = [
        dict(type="session_meta",payload=dict(id=native,cwd=str(repo),model_provider="openai")),
        dict(type="turn_context",payload=dict(model="example")),
        dict(timestamp=datetime.fromtimestamp(start,timezone.utc).isoformat(),type="event_msg",
             payload=dict(type="token_count",info=dict(total_token_usage=counts))),
    ]
    (sessions/f"rollout-day-{native}.jsonl").write_text("".join(json.dumps(e)+"\n" for e in events))
    result = collect(cli,repo,sessions,native,start,start+1,"example")
    assert result["input_uncached"]==10 and result["total"]==23
    assert native not in str(result)


def test_unknown_is_distinct_from_mismatch():
    from companion import RouteMismatch
    data = page()
    delta = data["records"][1]["value"]
    delta["model"] = "other"
    with pytest.raises(RouteMismatch):
        usage(lambda *_: data,10,11,"example")
    delta["model"] = None
    with pytest.raises(ValueError,match="missing route"):
        usage(lambda *_: data,10,11,"example")
    delta["at"] = None
    with pytest.raises(ValueError,match="timing"):
        usage(lambda *_: data,10,11,"example")
