"""Offline fleet architecture acceptance step 5."""

from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import one_fix as bench


def row(kind, key, actor="owner", size=1):
    return dict(kind=kind, key=key, actor=actor, bytes=size)


def trace(relay=False):
    events = [row("write","blocked")]
    for worker in ("writer", "reader"):
        if relay:
            events += [row("send","request-"+worker), row("turn","start","scheduler"), row("relay","request","scheduler")]
        events += [row("send",worker), row("resume",worker)]
        if worker == "writer":
            events.append(row("write","fix","writer"))
        events.append(row("notice",worker))
        if relay:
            events += [row("turn","return","scheduler"), row("relay","return","scheduler"),row("send","reply-"+worker)]
    return events+[row("write","clean")]


def test_compare():
    events = trace()
    assert not bench.grade(events, events, "nested")["failures"]
    assert not bench.grade(events, events, "serial")["failures"]
    assert bench.grade(events, events+[row("helper","extra")],"nested")["failures"] == ["budget-returnedBytes"]
    for case in set(bench.CASES)-{"nested","serial"}:
        sample = bench.grade(events, trace(True), case)
        assert not sample["failures"] and sample["fallbackWakes"] == 4 and sample["transportHops"] == 2
        assert bench.grade(events, trace(True)[:-2],case)["failures"]


@pytest.mark.parametrize("kind", ["send","resume","notice","monitor","launch","write","turn","decision","relay"])
def test_extra_work_fails_even_under_byte_budget(kind):
    events = trace()
    large = events+[row("loader","large",size=10000)]
    for case in ("nested","no-direct"):
        assert bench.grade(large, trace(case=="no-direct")+[row(kind,"extra","scheduler")], case)["failures"]


def test_same_count_different_work():
    events = trace()
    changed = trace()
    changed[-1]["key"]="blocked"
    assert "write" in bench.grade(events,changed,"nested")["failures"]


def test_missing_tag_stops(monkeypatch):
    def missing(ref):
        assert ref == bench.CONTROL
        raise subprocess.CalledProcessError(1, "git")
    monkeypatch.setattr(bench, "revision", missing)
    result, code = bench.probe()
    assert code == 2 and "v0.7.2" in result["error"]


def test_installed_round():
    try:
        old = bench.revision(bench.CONTROL)
    except subprocess.CalledProcessError:
        pytest.skip("release gate requires a local v0.7.2 tag")
    rows = []
    for revision, roles in [(old,bench.OLD),(bench.revision("HEAD"),bench.ROLES)]:
        with bench.consumer(revision) as repo:
            installed = bench.Installed(repo, roles)
            facts = bench.evidence(installed)
            assert facts["old"] != facts["head"]
            assert "+answer = 42" in facts["package"]
            if roles == bench.ROLES:
                assert facts["blocked"][-1] == "VERDICT|BLOCKS\n"
                assert facts["clean"][-1] == "VERDICT|LGTM\n"
            rows.append(bench.sample(installed, facts, "nested"))
        assert not repo.exists()
    assert not bench.grade(*rows, "nested")["failures"]
    control, candidate = map(bench.summarize, rows)
    assert control["schedulerDecisions"] == control["schedulerActivations"] == 2
    assert control["explicitSends"] == 3 and candidate["explicitSends"] == 2
    assert candidate["requiredReads"] > 3 and candidate["bytesByKind"]["helper"] > 0
