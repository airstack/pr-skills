#!/usr/bin/env python3
"""One paused, local fleet. Run from the consumer root with a reviewed private inventory."""

import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

PENDING = dict(source="v0.4.0", target="v0.5.0", phase="prepared")
OWNER = re.compile(r"([^\s\[]+)\[([a-z0-9-]+)\|([^\]]+)\]@(\S+)")
TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def atomic(path, data):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        json.dump(data, f, sort_keys=True, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def source(lock):
    result = subprocess.run(["git", "show", "HEAD:" + lock], capture_output=True, text=True)
    require(result.returncode == 0 and "tag v0.4.0" in result.stdout.splitlines(), "commit a v0.4.0 baseline first")


def key(prefix):
    return prefix + "-" + secrets.token_hex(12)


def inventory(inputs):
    require(re.fullmatch(r"[\w.-]+/[\w.-]+", inputs["repository"]), "invalid repository")
    require(TOKEN.fullmatch(inputs["primary"]), "invalid alias")
    data = dict(
        schema=1,
        repository=inputs["repository"],
        fleet=key("f"),
        machine=key("m"),
        primary=inputs["primary"],
        epoch=1,
        seats={},
        requests={},
        aliases={},
        history={},
        migrations=[],
        pending=PENDING,
    )
    for item in inputs["owners"]:
        raw = item["signature"]
        match = OWNER.fullmatch(raw)
        require(match and raw not in data["aliases"], "invalid or repeated signature")
        sid = item.get("seat")
        if sid is None:
            require(item.get("historical") is True, "mark inactive owners historical explicitly")
            sid = key("hist")
            data["history"][sid] = raw
        else:
            require(
                re.fullmatch(r"[a-zA-Z0-9_-]+", sid) and not sid.startswith("hist-") and sid not in data["seats"],
                "ambiguous seat",
            )
            lane = item.get("lane")
            require(not lane or re.fullmatch(r"[a-z0-9-]+", lane), "invalid lane")
            scope = dict(item.get("scope", {}))
            mode = item["mode"]
            require(mode in ("role", "issue", "board", "fleet", "adopt"), "unknown mode")
            require((mode == "role") == (match[2] != "pr-coordinator"), "mode does not match role")
            require(
                (mode == "issue") == bool(scope.get("issue")) or mode == "role", "missing or conflicting issue scope"
            )
            require(mode != "adopt" or scope.get("pr"), "missing adoption PR")
            require(mode not in ("issue", "fleet") or not lane, "unexpected lane")
            require(lane != "all", "reserved lane")
            if mode in ("board", "adopt"):
                require(lane and scope.get("board"), "missing board scope")
                scope["lane"] = lane
            model, _, effort = match[3].rpartition(":")
            runtime = item.get("runtime", {})
            require(
                isinstance(runtime, dict)
                and set(runtime)
                <= {
                    "thread",
                    "environment",
                    "project",
                    "session",
                    "subagent",
                    "codexThread",
                    "harness",
                    "worktree",
                    "started",
                },
                "invalid runtime evidence",
            )
            prior = dict(
                id=key("e"),
                machine=data["machine"],
                alias=data["primary"],
                model=model or match[3],
                effort=effort or "-",
                version="v0.4.0",
                repository=data["repository"],
                reason="upgrade",
                ended=inputs["pausedAt"],
                **runtime,
            )
            for field in (
                "thread",
                "environment",
                "project",
                "session",
                "subagent",
                "codexThread",
                "harness",
                "worktree",
                "started",
            ):
                prior.setdefault(field, None)
            data["seats"][sid] = dict(
                id=sid,
                skill=match[2],
                mode=mode,
                parent=item.get("parent"),
                lane=lane,
                scope=scope,
                status="assigned",
                fleet=data["fleet"],
                created=inputs["pausedAt"],
                executions=[prior],
            )
        data["aliases"][raw] = sid
    for seat in data["seats"].values():
        seen = set()
        while seat.get("parent"):
            require(seat["id"] not in seen and seat["parent"] in data["seats"], "invalid parent chain")
            parent = data["seats"][seat["parent"]]
            require(not parent["lane"] or seat["lane"] == parent["lane"], "parent lane mismatch")
            seen.add(seat["id"])
            seat = data["seats"][seat["parent"]]
    return data


def owners(obj, mapping):
    if isinstance(obj, list):
        return [owners(x, mapping) for x in obj]
    if isinstance(obj, dict):
        return {k: owners(v, mapping) for k, v in obj.items()}
    if isinstance(obj, str) and OWNER.fullmatch(obj):
        require(obj in mapping or obj in mapping.values(), "unmapped local owner")
        return mapping.get(obj, obj)
    return obj


def github(repo, endpoint):
    """Read every REST page. A failed or malformed read never proves an empty fleet."""
    result = subprocess.run(
        ["gh", "api", "--paginate", "--slurp", f"repos/{repo}/{endpoint}"], text=True, capture_output=True
    )
    if result.returncode:
        raise OSError(f"cannot read {endpoint}: {result.stderr.strip()}")
    try:
        pages = json.loads(result.stdout)
        if not isinstance(pages, list) or not pages or not all(isinstance(page, list) for page in pages):
            raise ValueError("expected paginated arrays")
        return [item for page in pages for item in page]
    except ValueError as exc:
        raise OSError(f"bad GitHub response for {endpoint}") from exc


def audit(data, verify):
    repo = data["repository"]
    rows = github(repo, "issues?state=open&per_page=100")
    boards = [r for r in rows if "pull_request" not in r and any(x["name"] == "active-board" for x in r["labels"])]
    require(len(boards) <= 1, "multiple active boards")
    board = boards[0] if boards else None
    number = board["number"] if board else None
    covered = {row["number"] for row in rows}
    if board:
        body = board["body"] or ""
        previous = re.search(r"^Previous board: #(\d+)", body, re.M)
        if previous:
            covered.add(int(previous[1]))
        if verify:
            header = "<!-- aos fleet={fleet} primary={primary} epoch={epoch} schema=1 -->".format(**data)
            lines = body.splitlines()
            require(
                lines[1:2] == [header] and sum(x.startswith("<!-- aos fleet=") for x in lines) == 1,
                "published board authority mismatch",
            )
    if "coverage" in data:
        require(data["coverage"]["board"] == number, "active board changed during cutover")
        covered.update(data["coverage"]["numbers"])
    for seat in data["seats"].values():
        if seat["mode"] in ("board", "adopt"):
            require(number and seat["scope"]["board"] == number, "inventory board mismatch")
    pulls = {r["number"] for r in rows if "pull_request" in r}
    pulls.update(data.get("coverage", {}).get("pulls", []))
    missing = set()
    for n in sorted(covered):
        comments = github(repo, f"issues/{n}/comments?per_page=100")
        if n in pulls:
            comments += github(repo, f"pulls/{n}/reviews?per_page=100")
        for c in comments:
            tag = re.search(r"^[ \t]*<!-- @aos action=\S+ ([^\r\n]*?)-->", c.get("body") or "", re.M)
            if not tag:
                continue
            fields = dict(x.split("=", 1) for x in tag[1].split() if "=" in x)
            if fields.get("v", "1") != "1":
                continue
            for field in ("agent", "for"):
                raw = fields.get(field)
                if raw and OWNER.fullmatch(raw):
                    print(f"OWNER|#{n}|{field}|{raw}")
                    if raw not in data["aliases"]:
                        missing.add(raw)
    require(not missing, "unmapped GitHub owners: " + ", ".join(sorted(missing)))
    data["coverage"] = dict(board=number, numbers=sorted(covered), pulls=sorted(pulls))


def run(a):
    root = a.state.resolve()
    file = root / "fleet.json"
    inputs = json.loads(a.inventory.read_text())
    digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
    if file.exists():
        data = json.loads(file.read_text())
        require(data.get("importDigest") == digest, "different inventory or existing fleet")
    else:
        try:
            data = inventory(inputs)
        except (KeyError, TypeError) as exc:
            raise ValueError(f"invalid inventory: {exc}") from exc
        data["importDigest"] = digest
    require(
        data.get("schema") == 1
        and data.get("repository") == inputs["repository"]
        and data.get("primary") == inputs["primary"],
        "fleet identity changed",
    )
    if data.get("pending"):
        audit(data, a.action == "verify")
    board = root / "board"
    changes = {}
    cursors = set()
    targets = set()
    archive = root / "migration-v0.5.0"
    legacy = list((root / "fleet/seats").glob("thread-*.json"))
    for record in legacy:
        row = json.loads(record.read_text())
        require(all(row.get(k) for k in ("agent", "skill", "thread", "session")), "incomplete legacy thread record")
        require(row["agent"] in data["aliases"], "inventory missing legacy thread owner")
        sid = data["aliases"][row["agent"]]
        if sid in data["seats"]:
            seat = data["seats"][sid]
            require(row["skill"] == seat["skill"], "legacy thread role mismatch")
            prior = seat["executions"][0]
            for field in ("thread", "session"):
                require(not prior.get(field) or prior[field] == row[field], "conflicting runtime evidence")
                prior[field] = row[field]
        require(not (archive / record.name).exists(), "duplicate archived thread")
    if a.action == "verify":
        require(not legacy, "retire legacy records first")
    for raw, sid in data["aliases"].items():
        seat = data["seats"].get(sid)
        if not seat or seat["skill"] != "pr-coordinator" or not seat["lane"]:
            continue

        def cursor(agent):
            short = re.sub(r"[^A-Za-z0-9-]", "-", agent.split("[", 1)[0])
            return board / f"state-lane-{seat['lane']}-{short}.json"

        old, new = cursor(raw), cursor(sid)
        require(
            old not in cursors and new not in targets and old not in targets and new not in cursors,
            "ambiguous lane cursor",
        )
        targets.add(new)
        cursors.add(old)
        if old.exists() and new != old:
            require(not (archive / old.name).exists(), "duplicate cursor archive")
            legacy.append(old)
            value = json.loads(old.read_text())
            if new.exists():
                require(json.loads(new.read_text()) == value, "conflicting lane cursor")
            else:
                changes[new] = value
    for name in ("merge-turn.json", "merge-queue.json", "main-red.json"):
        path = board / name
        if path.exists():
            old = json.loads(path.read_text())
            new = owners(old, data["aliases"])
            if old != new:
                changes[path] = new
    print(f"PLAN|seats={len(data['seats'])}|history={len(data['history'])}|ownership-files={len(changes)}")
    if not data.get("pending"):
        require(data["schema"] == 1 and any(m["target"] == "v0.5.0" for m in data["migrations"]), "missing completion")
        require("tag v0.5.0" in Path(a.lock).read_text().splitlines(), "wrong installed tag")
        require(not changes, "ownership drift")
        print("MIGRATE|complete|v0.5.0|fleet")
        return
    if a.action != "verify":
        source(a.lock)
    if a.action == "plan":
        return
    require(a.paused, "confirm all writers stopped with --paused")
    if a.action == "prepare":
        data["pending"] = dict(PENDING, phase="preparing")
        atomic(file, data)
        for path, new in changes.items():
            atomic(path, new)
        if legacy:
            archive.mkdir(exist_ok=True, mode=0o700)
            atomic(file, data)
            for record in legacy:
                record.rename(archive / record.name)
        data["pending"] = PENDING
        atomic(file, data)
        print("<!-- aos fleet={fleet} primary={primary} epoch={epoch} schema=1 -->".format(**data))
        return
    require(file.exists() and data["pending"] == PENDING and not changes and not legacy, "prepare the fleet first")
    require("tag v0.5.0" in Path(a.lock).read_text().splitlines(), "install v0.5.0 first")
    require(a.checked, "compare the board, claims, holds, handoffs and cursors before --checked")
    data["migrations"].append(
        dict(target="v0.5.0", scope="fleet", schema=1, completed=datetime.now(timezone.utc).isoformat())
    )
    del data["pending"]
    atomic(file, data)
    print("MIGRATE|complete|v0.5.0|fleet")


def main():
    import fcntl

    p = argparse.ArgumentParser()
    p.add_argument("action", choices=("plan", "prepare", "verify"))
    p.add_argument("inventory", type=Path)
    p.add_argument("--state", type=Path, required=True)
    p.add_argument("--lock", default=".aos-pr-skills/config/pr-skills.lock")
    p.add_argument("--paused", action="store_true")
    p.add_argument("--checked", action="store_true")
    a = p.parse_args()
    if a.action == "plan":
        run(a)
    else:
        with (a.state / "fleet.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            run(a)


if __name__ == "__main__":
    try:
        main()
    except ValueError as exc:
        print(f"REFUSED|{exc}")
        sys.exit(1)
    except (OSError, KeyError, TypeError) as exc:
        print(f"INSTRUMENT|{exc}")
        sys.exit(2)
