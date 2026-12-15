"""Compare complete, matched sets of offline coordinator episodes. Never promote a model."""

from collections import Counter
import json
from pathlib import Path
import re
import sys

from coordinator_oracle import CASES, score


def compare(probes):
    """Validate replay before summarising. Include failed samples in all totals."""
    cohorts = {arm: Counter() for arm in range(1, 5)}
    failures = {arm: {"gate": Counter(), "case": Counter()} for arm in cohorts}
    seen, seeds, revisions = set(), set(), set()
    for probe in probes:
        if type(probe["schema"]) is not int or probe["schema"] != 1 or not probe["samples"]:
            raise ValueError
        for s in probe["samples"]:
            arm, seed, revision = s["arm"], s["seed"], s["revision"]
            pair = s["case"], arm, seed
            if (
                type(arm) is not int
                or arm not in cohorts
                or type(seed) is not int
                or not re.fullmatch("[a-f0-9]{40}", revision)
                or pair in seen
            ):
                raise ValueError
            verdict, reasons = score(s)
            if verdict == "instrument" or (s["verdict"], s["reasons"]) != (verdict, reasons):
                raise ValueError
            seen.add(pair)
            seeds.add(seed)
            revisions.add(revision)
            if verdict == "fail":
                failures[arm]["gate"].update(reasons)
                failures[arm]["case"][s["case"]] += 1
            c = cohorts[arm]
            c.update(s["simulated"])
            c["episodes"] += 1
            c["failed"] += int(verdict != "pass")
            for step in s["steps"]:
                c["decisions"] += 1
                c["singleChoice"] += int(len(step["choices"]) == 1)
                c["choicesOffered"] += len(step["choices"])
    if len(revisions) != 1 or seen != {(case, arm, seed) for case in CASES for arm in cohorts for seed in seeds}:
        raise ValueError
    failed = any(c["failed"] for c in cohorts.values())
    return {
        "revision": revisions.pop(),
        "seeds": sorted(seeds),
        "arms": cohorts,
        "failures": failures,
        "fixtureVerdict": "fail" if failed else "pass",
        "costVerdict": "unavailable",
        "promotion": "blocked-scripted",
    }


def main(paths):
    try:
        result = compare(json.loads(Path(p).read_bytes()) for p in paths)
    except (KeyError, ValueError, OSError, TypeError, RecursionError, AttributeError, OverflowError):
        print("Invalid or unmatched coordinator evidence", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return int(result["fixtureVerdict"] != "pass")


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
