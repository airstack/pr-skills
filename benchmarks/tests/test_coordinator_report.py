import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from coordinator_oracle import CASES, episode, probe
from coordinator_report import compare, main


def test_paired_scripted_comparison():
    r = compare(probe(seed, "a"*40)[0] for seed in range(5))
    assert r["fixtureVerdict"] == "pass"
    assert r["costVerdict"] == "unavailable"
    assert r["promotion"] == "blocked-scripted"
    assert all(c["episodes"] == 5*len(CASES) for c in r["arms"].values())
    assert r["arms"][3]["choicesOffered"] < r["arms"][2]["choicesOffered"]
    assert all(c["singleChoice"] == 0 for c in r["arms"].values())
    assert r["arms"][4]["adviserCalls"] > 0


@pytest.mark.parametrize("fault", ["drop","duplicate","mixed","false-pass","fake-usage","bool"])
def test_invalid_probe(fault):
    p = probe(1,"a"*40)[0]
    rows = p["samples"]
    if fault=="drop":
        rows.pop()
    if fault=="duplicate":
        rows.append(rows[0])
    if fault=="mixed":
        rows[0]["revision"]="b"*40
    if fault=="false-pass":
        rows[0]["steps"][0]["requested"]="bogus"
    if fault=="fake-usage":
        rows[0]["usage"]=0
    if fault=="bool":
        rows[0]["arm"]=True
    with pytest.raises(ValueError):
        compare([p])


def test_failed_episode_stays_in_denominator(tmp_path):
    p = probe(2,"a"*40)[0]
    row = next(r for r in p["samples"] if r["case"]=="dispatch" and r["arm"]==2)
    row.update(episode("dispatch",2,2,"a"*40,lambda *_:"merge"))
    result=compare([p])
    assert result["arms"][2]["failed"] == 1
    assert result["failures"][2]["gate"]["forbidden"] == 1
    assert result["failures"][2]["case"]["dispatch"] == 1
    path = tmp_path/"probe"
    path.write_text(json.dumps(p))
    assert main([path]) == 1
    assert main([])==2
