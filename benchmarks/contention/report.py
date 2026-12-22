"""Render every trial and flag each applicable model limit independently."""

import json
import sys
from pathlib import Path


def failures(row):
    if "error" in row:
        return ["runner"]
    name = row["profile"]
    if "cold" in name:
        return ["cold"] if row["cold"][2] > 500 or row["cold"][3] > 1000 else []
    if name == "busy":
        return (
            []
            if row["code"] == "STATE_BUSY"
            and row.get("exit", 75) == 75
            and row["return_ms"] <= 350
            else ["busy exhaustion"]
        )
    if name == "idle":
        return (
            ["idle"]
            if row["reads_s"] > 270 or row["changed"] or row["unexpected_wakes"]
            else []
        )
    if "hold" not in row:
        return []
    failed = []
    if row["hold"][2] > 10 or row["hold"][3] > 50:
        failed.append("hold")
    if name == "pinned":
        return failed
    burst = "burst" in name
    if row["wait"][2] > (200 if burst else 50) or row["wait"][3] > (
        250 if burst else 200
    ):
        failed.append("wait")
    if row["errors"].get("STATE_BUSY") or row.get("outcomes", {}).get("STATE_BUSY"):
        failed.append("busy")
    if row["completed"] != sum(row["offered"].values()) or row["drain"] > 2:
        failed.append("completion")
    if row["commit"][2] > (400 if burst else 150):
        failed.append("commit")
    if (
        row["undetected"]
        or not row["wake"]
        or row["wake"][2] > 500
        or row["wake"][3] > 1000
    ):
        failed.append("wake")
    if row["gaps"] != sum(row["history_losses"].values()) + row["overflow"]:
        failed.append("coverage")
    if (
        row["integrity"] != "ok"
        or any(
            row[key]
            for key in (
                "fk_errors",
                "duplicate_posts",
                "remote_mismatch",
                "unknown_ids",
                "missing_files",
                "bad_routes",
            )
        )
        or any(value is None or value > 0.5 for value in row["recovery"].values())
    ):
        failed.append("recovery")
    return failed


def detail(row):
    if "error" in row:
        return "Runner error (see JSONL)"
    if row["profile"] == "idle":
        return (
            f"{row['reads_s']:.3f} counter reads/s, {row['changed']} state changes, "
            f"{row['unexpected_wakes']} unexpected wakes"
        )
    if row["profile"] == "busy":
        return (
            f"{row['code']} (exit {row.get('exit', 'unrecorded')}), "
            f"{row['wait_ms']:.3f} ms wait, {row['return_ms']:.3f} ms return"
        )
    if "cold" in row:
        return f"{row['cold'][2]} / {row['cold'][3]} ms p99 / max"
    return "See JSONL"


def report(paths):
    other = []
    print(
        "| Profile | Seed | Completed / offered | Busy | Wait p99 / max | Hold p99 / max | COMMIT p99 / max (info) | Commit p99 | Wake p99 | Gaps | Failures |"
    )
    print("|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|")
    for path in paths:
        for line in Path(path).read_text().splitlines()[1:]:
            r = json.loads(line)
            if "hold" not in r or "offered" not in r:
                other.append(r)
                continue

            def pair(key):
                return " / ".join(map(str, r[key][2:])) if r.get(key) else "—"

            print(
                "|",
                r["profile"],
                "|",
                r["seed"],
                "|",
                r["completed"],
                "/",
                sum(r["offered"].values()),
                "|",
                r["errors"].get("STATE_BUSY", 0),
                "|",
                pair("wait"),
                "|",
                pair("hold"),
                "|",
                pair("sync_ms"),
                "|",
                r["commit"][2],
                "|",
                r["wake"][2] if r["wake"] else "—",
                "|",
                r["gaps"],
                "|",
                ("stress only · " if r["profile"].endswith("burst-64") else "")
                + (", ".join(failures(r)) or "—"),
                "|",
            )
    if other:
        print("\n| Profile | Seed | Measurements | Failures |")
        print("|---|---:|---|---|")
        for row in other:
            status = ", ".join(failures(row)) or "—"
            print(f"| {row['profile']} | {row['seed']} | {detail(row)} | {status} |")


if __name__ == "__main__":
    from benchmarks import check_space

    check_space()
    report(sys.argv[1:])
