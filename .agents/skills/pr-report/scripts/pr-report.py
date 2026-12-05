#!/usr/bin/env python3
"""pr-report.py — the owner's PR report: one HTML page with charts, tables and a summary for a time window.

    pr-report.py plan     [--repo R]                       what exists, and the window to use when nobody says
    pr-report.py generate [--since S] [--until U] [--replace ID]... [--repo R]
                                                           collect, write the report, print its path
    pr-report.py list     [--repo R]                       one line per report, newest first

Data: `gh` (PRs, issues, review-round comments) and this machine's Claude Code transcripts (aos_transcripts.py,
the same reader pr-session-analyze uses). Tokens from other machines are not counted. Cost is list price
(pr-session-analyze's cost_whatif.PRICES).

`--since`: `<n>d` (today and the n-1 days before it, from local midnight), `<n>h`, `last` (from the end of the
newest report; `7d` when there is none), or an ISO date or time. `--until`: an ISO date (the end of that day) or
time; default now. Each report compares with the window of the same length just before it.

Store: `<AOS_REPORTS_DIR>/pr-reports/` (default `.aos/reports/pr-reports/`, machine-local and gitignored):

    <YYYY-MM-DDTHHMM>.html and .json   one report (the id is the generation time)
    manifest.js                        every report, newest first; each page reads it for its report picker
    index.html                         a copy of the newest report

`plan` prints, one per line:

    REPORTS|<count>|<dir>
    LAST|<id>|<since>|<until>|<hours since its end>      only when a report exists
    DEFAULT|<--since value>|<why>                           the window an unattended run uses
    REPLACE|<id>|<why>                                      an older report the default window covers (ask first)

`generate` prints `REPORT|<html path>`, `NUMBERS|<key=value ...>` (the headline numbers), then `REPLACED|<id>`
for each report it removed.

Exit 0: done. Exit 1: a refusal (an unknown --replace id, a bad window). Exit 2: a read failed (gh, git).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import statistics
import subprocess
import sys
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILLS = HERE.parents[1]
sys.path.insert(0, str(SKILLS / "pr-protocol" / "scripts"))
sys.path.insert(0, str(SKILLS / "pr-session-analyze" / "scripts"))
import aos_env  # noqa: E402
import aos_transcripts as tx  # noqa: E402
from cost_whatif import PRICES, model_key  # noqa: E402

TEMPLATE = HERE.parent / "assets" / "report.html"
KIND = "pr-reports"
ROUND_START = re.compile(r"@aos action=round-start\b")
ROLES = (
    ("Implementer", {"pr-implementer", "pr-work-on-issue", "pr-designer"}),
    ("Reviewer", {"pr-review-owner", "pr-review-subagent", "pr-security-review"}),
    ("Merger", {"pr-merger"}),
    ("Coordinator", {"pr-coordinator", "pr-director", "pr-status"}),
    ("Other", set()),
)
ROLE_NAMES = [r for r, _ in ROLES]


class Instrument(Exception):
    """A read failed: exit 2."""


class Refuse(Exception):
    """The request cannot be done as asked: exit 1."""


# ---------------------------------------------------------------- store


def primary_root(repo: Path) -> Path:
    out = subprocess.run(["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"],
                         capture_output=True, text=True)  # fmt: skip
    if out.returncode != 0:
        raise Instrument(f"git: {repo} is not a checkout: {out.stderr.strip()}")
    return Path(out.stdout.strip()).parent


def store_dir(repo: Path, cfg: dict[str, str], make: bool = False) -> Path:
    root = primary_root(repo)
    raw = os.environ.get("AOS_REPORTS_DIR") or cfg.get("AOS_REPORTS_DIR")
    base = Path(raw).expanduser() if raw else aos_env.aos_dir(root, cfg) / "reports"
    if not base.is_absolute():
        base = root / base
    d = base / KIND
    if make:
        d.mkdir(parents=True, exist_ok=True)
        aos = aos_env.aos_dir(root, cfg)
        if base.parent == aos and not (aos / ".gitignore").exists():
            (aos / ".gitignore").write_text("*\n")
    return d


def reports(d: Path) -> list[dict]:
    """Every report in the store, newest first, from its JSON."""
    out = []
    for f in sorted(d.glob("*.json")) if d.is_dir() else []:
        try:
            data = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        if data.get("kind") != KIND:
            continue
        out.append({"id": f.stem, "file": f.stem + ".html", "since": data["since"], "until": data["until"],
                    "generated": data["generated"], "days": len(data["days"]), "repo": data.get("repo", "")})  # fmt: skip
    return sorted(out, key=lambda r: r["generated"], reverse=True)


def write_manifest(d: Path) -> None:
    rows = reports(d)
    (d / "manifest.js").write_text("window.PR_REPORTS = " + json.dumps(rows, indent=1) + ";\n")
    if rows:
        shutil.copyfile(d / rows[0]["file"], d / "index.html")
    elif (d / "index.html").exists():
        (d / "index.html").unlink()


# ---------------------------------------------------------------- window


def local_tz():
    return datetime.now().astimezone().tzinfo


def parse_when(value: str, tz, end: bool = False) -> datetime:
    if re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        d = date.fromisoformat(value) + timedelta(days=1 if end else 0)
        return datetime.combine(d, time(), tz)
    ts = tx.parse_ts(value) if value.endswith("Z") or re.search(r"[+-]\d\d:?\d\d$", value) else None
    if ts is None:
        try:
            ts = datetime.fromisoformat(value).replace(tzinfo=tz)
        except ValueError:
            raise Refuse(f"not a date or time: {value}") from None
    return ts


def window(spec: str, until_spec: str | None, now: datetime, last_until: datetime | None) -> tuple[datetime, datetime]:
    tz = now.tzinfo
    until = parse_when(until_spec, tz, end=True) if until_spec else now
    if spec == "last":
        if last_until is None:
            spec = "7d"
        else:
            return last_until, until
    if m := re.fullmatch(r"(\d+)d", spec):
        n = int(m.group(1))
        if n < 1:
            raise Refuse("--since wants at least 1d")
        ref = (until - timedelta(microseconds=1)).astimezone(tz).date()
        return datetime.combine(ref - timedelta(days=n - 1), time(), tz), until
    if m := re.fullmatch(r"(\d+)h", spec):
        return until - timedelta(hours=int(m.group(1))), until
    return parse_when(spec, tz), until


def plan(rows: list[dict], now: datetime) -> list[str]:
    """The window an unattended run uses: since the newest report's end, else the last 7 days.

    The newest report's end is too recent (under an hour) or too old (over 7 days): the last 7 days."""
    out = []
    if not rows:
        return ["DEFAULT|7d|no report yet: the last 7 days"]
    last = rows[0]
    end = datetime.fromisoformat(last["until"])
    age = (now - end).total_seconds() / 3600
    out.append(f"LAST|{last['id']}|{last['since']}|{last['until']}|{age:.1f}")
    if age < 1:
        out.append("DEFAULT|7d|the newest report ended under an hour ago: the last 7 days")
    elif age > 7 * 24:
        out.append("DEFAULT|7d|the newest report ended over 7 days ago: the last 7 days")
    else:
        out.append(f"DEFAULT|last|since the newest report ended ({last['until']})")
    s7, _ = window("7d", None, now, None)
    for r in rows:
        if datetime.fromisoformat(r["since"]) >= s7 and r["days"] < 7:
            out.append(f"REPLACE|{r['id']}|its window ({r['since']} to {r['until']}) is inside the last 7 days")
    return out


# ---------------------------------------------------------------- gh


def gh(*args: str, repo: Path) -> str:
    try:
        out = subprocess.run(["gh", *args], cwd=repo, capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Instrument(f"gh {args[0]}: {e}") from None
    if out.returncode != 0:
        raise Instrument(f"gh {' '.join(args[:2])}: {out.stderr.strip()[:400]}")
    return out.stdout


def graphql(query: str, repo: Path, **vars: str) -> dict:
    args = ["api", "graphql", "-f", f"query={query}"]
    for k, v in vars.items():
        if v is not None:
            args += ["-f", f"{k}={v}"]
    data = json.loads(gh(*args, repo=repo))
    if data.get("errors"):
        raise Instrument(f"gh api graphql: {json.dumps(data['errors'])[:400]}")
    return data["data"]


PR_QUERY = """query($owner:String!,$name:String!,$after:String){repository(owner:$owner,name:$name){
pullRequests(first:50,after:$after,orderBy:{field:UPDATED_AT,direction:DESC}){pageInfo{hasNextPage endCursor}
nodes{number title url state isDraft createdAt updatedAt mergedAt closedAt headRefName
closingIssuesReferences(first:10){nodes{number}}}}}}"""
ISSUE_QUERY = """query($owner:String!,$name:String!,$after:String){repository(owner:$owner,name:$name){
issues(first:100,after:$after,orderBy:{field:UPDATED_AT,direction:DESC}){pageInfo{hasNextPage endCursor}
nodes{number title state createdAt updatedAt closedAt}}}}"""


def paged(query: str, key: str, stop: datetime, owner: str, name: str, repo: Path) -> list[dict]:
    """Rows updated at or after `stop`, newest update first."""
    rows, after = [], None
    while True:
        conn = graphql(query, repo, owner=owner, name=name, after=after)["repository"][key]
        for n in conn["nodes"]:
            if tx.parse_ts(n["updatedAt"]) < stop:
                return rows
            rows.append(n)
        if not conn["pageInfo"]["hasNextPage"]:
            return rows
        after = conn["pageInfo"]["endCursor"]


def open_counts(owner: str, name: str, parked: list[str], repo: Path) -> tuple[int, list[dict]]:
    labels = json.dumps(parked)
    q = f"""query($owner:String!,$name:String!){{repository(owner:$owner,name:$name){{
open:issues(states:OPEN){{totalCount}}
parked:issues(states:OPEN,labels:{labels},first:20,orderBy:{{field:CREATED_AT,direction:ASC}}){{
totalCount nodes{{number title createdAt}}}}}}}}"""
    r = graphql(q, repo, owner=owner, name=name)["repository"]
    return r["open"]["totalCount"], (r["parked"]["nodes"] if parked else [])


def review_rounds(nums: list[int], owner: str, name: str, repo: Path) -> dict[int, int]:
    """Per PR: the `action=round-start` comments the review owner posted (pr-review-owner, "Per round")."""
    out = {}
    for i in range(0, len(nums), 15):
        part = nums[i : i + 15]
        body = " ".join(f"p{n}:pullRequest(number:{n}){{comments(first:100){{nodes{{body}}}}}}" for n in part)
        q = f"query($owner:String!,$name:String!){{repository(owner:$owner,name:$name){{{body}}}}}"
        r = graphql(q, repo, owner=owner, name=name)["repository"]
        for n in part:
            nodes = ((r.get(f"p{n}") or {}).get("comments") or {}).get("nodes") or []
            out[n] = sum(1 for c in nodes if ROUND_START.search(c.get("body") or ""))
    return out


# ---------------------------------------------------------------- transcripts


def msg_cost(model: str, u: dict) -> float:
    i, o, r = PRICES[model_key(model or "")]
    cc = u.get("cache_creation") or {}
    w1 = cc.get("ephemeral_1h_input_tokens") or 0
    w5 = cc.get("ephemeral_5m_input_tokens") or 0
    write = u.get("cache_creation_input_tokens") or 0
    if not (w1 or w5):
        w5 = write
    return ((u.get("input_tokens") or 0) * i + (u.get("output_tokens") or 0) * o
            + (u.get("cache_read_input_tokens") or 0) * r + (w5 * 1.25 + w1 * 2) * i) / 1e6  # fmt: skip


def scan_file(args: tuple[str, float, float]) -> dict:
    """One transcript: its role and, per message in [start, end), (epoch, tokens, cache read, cost, branch, cwd)."""
    path, start, end = args
    p = Path(path)
    st = tx.Stats(path=path, session=p.stem)
    if p.parent.name == "subagents" or "/subagents/" in path:
        meta = tx.read_meta(p)
        st.agent_type = str(meta.get("agentType") or "subagent")
        st.description = str(meta.get("description") or "")
    seen, msgs = set(), []
    branch = ""
    with p.open(errors="replace") as f:
        for line in f:
            if '"custom-title"' in line and '"customTitle"' in line:
                try:
                    st.title = json.loads(line).get("customTitle") or st.title
                except ValueError:
                    pass
                continue
            if '"type":"assistant"' not in line:
                continue
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if e.get("type") != "assistant":
                continue
            b = e.get("gitBranch") or ""
            if b and b != "HEAD":
                branch = b
            msg = e.get("message") or {}
            for blk in msg.get("content") or []:
                if isinstance(blk, dict) and blk.get("type") == "tool_use" and blk.get("name") == "Skill":
                    st.skills_loaded.append(str((blk.get("input") or {}).get("skill") or "?"))
            mid = msg.get("id") or e.get("uuid")
            if mid in seen:
                continue
            seen.add(mid)
            u = msg.get("usage") or {}
            skill = e.get("attributionSkill")
            if skill:
                st.skill_usage[skill]["turns"] += 1
                st.skill_usage[skill]["output_tokens"] += u.get("output_tokens") or 0
            ts = tx.parse_ts(e.get("timestamp"))
            if ts is None or not (start <= ts.timestamp() < end):
                continue
            tok = sum(u.get(k) or 0 for k in tx.USAGE)
            if tok:
                msgs.append((ts.timestamp(), tok, u.get("cache_read_input_tokens") or 0,
                             msg_cost(msg.get("model") or "", u), b if b and b != "HEAD" else branch,
                             Path(e.get("cwd") or "").name))  # fmt: skip
    return {"role": st.role(), "title": st.title, "msgs": msgs}


def role_group(role: str) -> int:
    for i, (_, names) in enumerate(ROLES):
        if role in names:
            return i
    return len(ROLES) - 1


def transcript_files(root: Path, cfg: dict[str, str], start: float) -> list[Path]:
    out = []
    for d in tx.repo_project_dirs(root, cfg.get("AOS_WORKTREE_ROOT") or ".claude/worktrees"):
        for f in d.rglob("*.jsonl"):
            try:
                if f.stat().st_mtime >= start:
                    out.append(f)
            except OSError:
                continue
    return out


class Linker:
    """Which PR a message worked on: the head branch, a number in the branch, worktree or session title (a PR, or
    an issue a PR closes)."""

    NUM = re.compile(r"(?<!\d)(\d{2,6})(?!\d)")

    def __init__(self, prs: list[dict]):
        self.head = {}
        self.num = {p["number"]: p["number"] for p in prs}
        self.issue = {}
        for p in sorted(prs, key=lambda p: p["createdAt"]):
            self.head.setdefault(p["headRefName"], p["number"])
            for i in p["closingIssuesReferences"]["nodes"]:
                self.issue[i["number"]] = p["number"]  # the newest PR that closes the issue wins

    def by_number(self, text: str) -> int | None:
        for m in reversed(self.NUM.findall(text or "")):
            n = int(m)
            if n in self.num:
                return n
            if n in self.issue:
                return self.issue[n]
        return None

    def __call__(self, branch: str, cwd: str, title: str) -> int | None:
        if branch in self.head:
            return self.head[branch]
        return self.by_number(branch) or self.by_number(cwd) or self.by_number(" ".join(re.findall(r"#\d+", title)))


# ---------------------------------------------------------------- build


def day_index(ts: datetime | None, days: list[date], tz) -> int | None:
    if ts is None:
        return None
    d = ts.astimezone(tz).date()
    if d < days[0]:
        return -1
    if d > days[-1]:
        return len(days)
    return (d - days[0]).days


def machine_name() -> str:
    """The short host name: the `@<machine>` an agent signature names on this box (aos-tag.sh)."""
    return socket.gethostname().split(".")[0] or "this machine"


def build(repo: Path, since: datetime, until: datetime, now: datetime, jobs: int, machine: str) -> dict:
    tz = since.tzinfo
    root = primary_root(repo)
    cfg = aos_env.config(repo)
    span = until - since
    p_since = since - span
    view = json.loads(gh("repo", "view", "--json", "nameWithOwner,url", repo=repo))
    nwo = view["nameWithOwner"]
    owner, name = nwo.split("/", 1)
    parked_labels = (cfg.get("AOS_PARKED") or "").split()

    prs_all = paged(PR_QUERY, "pullRequests", p_since, owner, name, repo)
    issues_all = paged(ISSUE_QUERY, "issues", p_since, owner, name, repo)
    open_now, parked = open_counts(owner, name, parked_labels, repo)

    last_day = (until - timedelta(microseconds=1)).astimezone(tz).date()
    first_day = since.astimezone(tz).date()
    days = [first_day + timedelta(days=i) for i in range((last_day - first_day).days + 1)]
    n_days = len(days)

    def ts(v):
        return tx.parse_ts(v)

    def in_win(t, a=since, b=until):
        return t is not None and a <= t < b

    # Tokens.
    start, end = p_since.timestamp(), until.timestamp()
    files = transcript_files(root, cfg, start)
    link = Linker(prs_all)
    tok = [[0.0] * len(ROLES) for _ in range(n_days)]
    cost_day = [0.0] * n_days
    pr_tok: dict[int, list[float]] = defaultdict(lambda: [0.0] * n_days)
    pr_cost: dict[int, float] = defaultdict(float)
    prior = {"tok": 0.0, "cost": 0.0, "pr_tok": defaultdict(float)}
    cache_read = total = linked = 0.0
    with ProcessPoolExecutor(max_workers=max(1, jobs)) as ex:
        results = ex.map(scan_file, [(str(f), start, end) for f in files], chunksize=8)
        for res in results:
            g = role_group(res["role"])
            for t, n, cr, c, branch, cwd in res["msgs"]:
                pr = link(branch, cwd, res["title"])
                when = datetime.fromtimestamp(t, timezone.utc)
                if when < since:
                    prior["tok"] += n
                    prior["cost"] += c
                    if pr:
                        prior["pr_tok"][pr] += n
                    continue
                i = day_index(when, days, tz)
                tok[i][g] += n
                cost_day[i] += c
                total += n
                cache_read += cr
                if pr:
                    pr_tok[pr][i] += n
                    pr_cost[pr] += c
                    linked += n

    # PRs: state as of `until`.
    def state_at(p):
        m, c = ts(p["mergedAt"]), ts(p["closedAt"])
        if m and m < until:
            return "merged", m
        if c and c < until:
            return "closed", c
        return "open", None

    def keep(p, a, b, toks):
        created = ts(p["createdAt"])
        st, at = state_at(p)
        return created < b and (in_win(created, a, b) or (at and in_win(at, a, b)) or toks.get(p["number"]))

    cur = [p for p in prs_all if keep(p, since, until, pr_tok)]
    rounds = review_rounds([p["number"] for p in cur], owner, name, repo) if cur else {}
    out_prs = []
    for p in cur:
        created = ts(p["createdAt"])
        st, at = state_at(p)
        ttm = round((at - created).total_seconds() / 3600, 2) if st == "merged" else None
        end_i = day_index(at, days, tz) if at and at >= since else None
        out_prs.append({
            "n": p["number"], "title": p["title"], "url": p["url"], "state": st, "draft": p["isDraft"],
            "opened": day_index(created, days, tz), "openedAt": p["createdAt"],
            "end": end_i, "ttm": ttm, "rounds": rounds.get(p["number"], 0),
            "issues": len(p["closingIssuesReferences"]["nodes"]),
            "tok": [round(v / 1e6, 4) for v in pr_tok.get(p["number"], [0.0] * n_days)],
            "cost": round(pr_cost.get(p["number"], 0.0), 2),
        })  # fmt: skip

    # Issues.
    filed = [0] * n_days
    closed = [0] * n_days
    created_after_until = closed_after_until = 0
    for it in issues_all:
        c, x = ts(it["createdAt"]), ts(it["closedAt"])
        if in_win(c):
            filed[day_index(c, days, tz)] += 1
        if in_win(x):
            closed[day_index(x, days, tz)] += 1
        created_after_until += c >= until
        closed_after_until += bool(x and x >= until and c < until)
    open_until = open_now - created_after_until + closed_after_until
    open_eod = [0] * n_days
    o = open_until
    for i in reversed(range(n_days)):
        open_eod[i] = o
        o = o - filed[i] + closed[i]
    open_start = o

    # The window before, for the comparisons.
    p_prs = [p for p in prs_all if keep(p, p_since, since, prior["pr_tok"])]
    p_merged = [p for p in p_prs if p["mergedAt"] and in_win(ts(p["mergedAt"]), p_since, since)]
    p_touched = [p for p in p_prs if prior["pr_tok"].get(p["number"])]
    p_ttm = [(ts(p["mergedAt"]) - ts(p["createdAt"])).total_seconds() / 3600 for p in p_merged]
    p_total_pr_tok = sum(prior["pr_tok"].get(p["number"], 0) for p in p_touched)
    prior_out = {
        "opened": sum(1 for p in p_prs if in_win(ts(p["createdAt"]), p_since, since)),
        "merged": len(p_merged),
        "closedNm": sum(1 for p in p_prs if not p["mergedAt"] and p["closedAt"] and in_win(ts(p["closedAt"]), p_since, since)),
        "ttm": round(statistics.median(p_ttm), 2) if p_ttm else None,
        "issuesPerPr": round(sum(len(p["closingIssuesReferences"]["nodes"]) for p in p_merged) / len(p_merged), 3) if p_merged else None,
        "filed": sum(1 for it in issues_all if in_win(ts(it["createdAt"]), p_since, since)),
        "issClosed": sum(1 for it in issues_all if in_win(ts(it["closedAt"]), p_since, since)),
        "tok": round(prior["tok"] / 1e6, 3),
        "cost": round(prior["cost"], 2),
        "tokPerPr": round(p_total_pr_tok / len(p_touched) / 1e6, 3) if p_touched else None,
    }  # fmt: skip

    return {
        "kind": KIND,
        "repo": nwo,
        "repoUrl": view["url"],
        "machine": machine,
        "generated": now.isoformat(timespec="seconds"),
        "since": since.isoformat(timespec="seconds"),
        "until": until.isoformat(timespec="seconds"),
        "tz": str(tz),
        "days": [d.isoformat() for d in days],
        "filed": filed, "issClosed": closed, "openEod": open_eod, "openStart": open_start,
        "roles": ROLE_NAMES,
        "tok": [[round(v / 1e6, 4) for v in row] for row in tok],
        "cost": [round(c, 2) for c in cost_day],
        "cacheShare": round(cache_read / total, 3) if total else 0,
        "linkedShare": round(linked / total, 3) if total else 0,
        "transcripts": len(files),
        "prior": prior_out,
        "parked": [[i["number"], i["title"], (until - ts(i["createdAt"])).days] for i in parked],
        "parkedLabels": parked_labels,
        "prs": sorted(out_prs, key=lambda p: -sum(p["tok"])),
    }  # fmt: skip


def numbers(data: dict) -> dict:
    """The window's headline numbers, as the page's top cards show them."""
    prs = data["prs"]
    merged = [p for p in prs if p["state"] == "merged" and p["end"] is not None]
    tok = sum(sum(r) for r in data["tok"])
    return {
        "since": data["since"], "until": data["until"],
        "prs_opened": sum(1 for p in prs if p["opened"] >= 0),
        "prs_merged": len(merged),
        "prs_closed_unmerged": sum(1 for p in prs if p["state"] == "closed" and p["end"] is not None),
        "median_merge_h": round(statistics.median(p["ttm"] for p in merged), 1) if merged else "-",
        "issues_filed": sum(data["filed"]), "issues_closed": sum(data["issClosed"]),
        "issues_open": data["openEod"][-1],
        "machine": data["machine"], "tokens_m": round(tok, 1), "cost_usd": round(sum(data["cost"])),
    }  # fmt: skip


def render(data: dict) -> str:
    return TEMPLATE.read_text().replace("__DATA__", json.dumps(data).replace("</", "<\\/"))


# ---------------------------------------------------------------- commands


def cmd_generate(a, repo: Path, now: datetime) -> int:
    cfg = aos_env.config(repo)
    d = store_dir(repo, cfg, make=True)
    rows = reports(d)
    ids = {r["id"] for r in rows}
    for rid in a.replace:
        if rid not in ids:
            raise Refuse(f"--replace {rid}: no such report in {d}")
    last_until = datetime.fromisoformat(rows[0]["until"]) if rows else None
    since, until = window(a.since, a.until, now, last_until)
    if since >= until:
        raise Refuse(f"empty window: {since.isoformat()} to {until.isoformat()}")
    data = build(repo, since, until, now, a.jobs, a.machine or machine_name())
    rid = now.strftime("%Y-%m-%dT%H%M")
    k = 2
    while (d / f"{rid}.json").exists() and rid not in a.replace:
        rid = f"{now.strftime('%Y-%m-%dT%H%M')}-{k}"
        k += 1
    data["id"] = rid
    (d / f"{rid}.json").write_text(json.dumps(data, indent=1))
    (d / f"{rid}.html").write_text(render(data))
    for old in a.replace:
        if old == rid:
            continue
        for ext in (".html", ".json"):
            (d / f"{old}{ext}").unlink(missing_ok=True)
    write_manifest(d)
    print(f"REPORT|{d / (rid + '.html')}")
    print("NUMBERS|" + " ".join(f"{k}={v}" for k, v in numbers(data).items()))
    for old in a.replace:
        if old != rid:
            print(f"REPLACED|{old}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pr-report.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("plan", "generate", "list"):
        p = sub.add_parser(name)
        p.add_argument("--repo", default=".", help="any checkout of the repo (default: the cwd)")
        p.add_argument("--now", help=argparse.SUPPRESS)  # tests: a fixed clock
        if name == "generate":
            p.add_argument("--since", default="7d")
            p.add_argument("--until")
            p.add_argument("--replace", action="append", default=[], metavar="ID")
            p.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 2))
            p.add_argument("--machine", help="the name the report gives this machine (default: the short host name)")
    a = ap.parse_args(argv)
    tz = local_tz()
    now = (parse_when(a.now, tz) if a.now else datetime.now(tz)).astimezone(tz)
    repo = Path(a.repo).resolve()
    try:
        if a.cmd == "generate":
            return cmd_generate(a, repo, now)
        d = store_dir(repo, aos_env.config(repo))
        rows = reports(d)
        if a.cmd == "plan":
            print(f"REPORTS|{len(rows)}|{d}")
            print("\n".join(plan(rows, now)))
        else:
            for r in rows:
                print(f"{r['id']}|{r['since']}|{r['until']}|{r['days']}d|{d / r['file']}")
        return 0
    except Refuse as e:
        print(f"pr-report: {e}", file=sys.stderr)
        return 1
    except Instrument as e:
        print(f"pr-report: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
