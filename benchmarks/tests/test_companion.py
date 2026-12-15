"""Synthetic usage only, never a model invocation or production collection."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from companion import collect, preflight, usage

# Mimics pr-telemetry's selector contract: --config names a repository registration (wrong scope here),
# --operator-config names the single-file config. It logs each call and answers one synthetic sample.
FAKE_CLI = r"""#!{python}
import json, os, sys
from pathlib import Path
log = Path(__file__).with_name("calls.jsonl")
which, config, action = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
data = json.loads(config.read_text())
with log.open("a") as out:
    out.write(json.dumps(dict(argv=sys.argv[1:], home=os.environ["HOME"], cwd=os.getcwd(),
                              mode=config.stat().st_mode & 0o777, config=data)) + "\n")
if which != "--operator-config" or "config_version" not in data:
    print(json.dumps(dict(status="refused", reason="config_missing", api_version=1)))
    sys.exit(2)
if action == "capabilities":
    out = dict(api_version=1, api_majors=[1], status="available", commands=["collect", "activity"],
               sources=[dict(adapter="codex", grain="counter_delta")])
elif action == "collect":
    out = dict(status="collected")
else:
    out = json.loads({page!r})
print(json.dumps(out))
"""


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


def test_client_uses_operator_config(tmp_path):
    """No sibling needed: the private config goes through --operator-config, never --config (#199)."""
    native = str(uuid4())
    sample = page()
    sample["records"][1]["value"]["at"] = 100
    cli = tmp_path/"bin"/"pr-telemetry"
    cli.parent.mkdir()
    cli.write_text(FAKE_CLI.format(python=sys.executable, page=json.dumps(sample)))
    cli.chmod(0o700)
    repo = tmp_path/"repo"
    repo.mkdir()
    sessions = tmp_path/"sessions"
    sessions.mkdir()
    (sessions/f"rollout-day-{native}.jsonl").write_text("{}\n")
    preflight(cli, repo)
    result = collect(cli, repo, sessions, native, 100, 101, "example")
    assert result["total"] == 16 and result["counter_deltas"] == 1
    calls = [json.loads(line) for line in (cli.parent/"calls.jsonl").read_text().splitlines()]
    assert [c["argv"][2] for c in calls] == ["capabilities", "collect", "activity"]
    for call in calls:
        assert call["argv"][0] == "--operator-config" and "--config" not in call["argv"]
        private = Path(call["argv"][1]).parent
        assert call["home"] == call["cwd"] == str(private) and call["mode"] == 0o600
        assert call["config"]["repo"] == str(repo.resolve())
        assert Path(call["config"]["cache"]).parent == private
    assert calls[0]["config"]["sources"][0]["roots"] != [str(sessions)]
    assert all(c["config"]["sources"][0]["roots"] == [str(sessions)] for c in calls[1:])


def test_real_companion_synthetic_codex(tmp_path):
    # BENCH_PR_TELEMETRY names the CLI explicitly; otherwise use an optional sibling checkout.
    explicit = os.environ.get("BENCH_PR_TELEMETRY")
    cli = Path(explicit).resolve() if explicit else Path(__file__).resolve().parents[3] / "pr-telemetry/pr-telemetry"
    if not cli.is_file():
        if explicit:
            pytest.fail(f"BENCH_PR_TELEMETRY is not a file: {explicit}")
        pytest.skip("optional sibling pr-telemetry unavailable (set BENCH_PR_TELEMETRY)")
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
