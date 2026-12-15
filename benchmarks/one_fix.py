"""Offline scripted routing comparison for #237. No model, harness or remote forge."""

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

from consumer import ROOT, consumer

CONTROL = "refs/tags/v0.7.2"
# The same already-assigned writer and reader are available for the fix and re-read.
ROLES = dict(scheduler="pr-coordinator", owner="pr-owner", writer="pr-implementer", reader="pr-reviewer")
OLD = dict(ROLES, owner="pr-review-owner", reader="pr-review-subagent")
FORGE = """#!/usr/bin/env python3
import json, sys
from pathlib import Path
p = json.loads(Path('forge.json').read_text())
if sys.argv[1:3] == ['pr', 'view']:
    print(p['headRefOid'] if '--jq' in sys.argv else json.dumps(p))
elif sys.argv[1] == 'api' and '/pulls/7/files?' in sys.argv[2]:
    print('[[{"filename":"answer.py","changes":1}]]')
else:
    sys.exit('Unexpected forge operation')
"""
# launcher, nested, parallel, direct. Unverified capabilities default to false.
CASES = {
    "nested": ("codex", True, True, True, True),
    "serial": ("codex", True, True, False, True),
    "no-direct": ("codex", True, True, True, False),
    "no-nesting": ("codex", True, False, True, True),
    **{name: (name, False, False, False, False) for name in ("claude", "codex", "grok", "antigravity", "unknown")},
}


def revision(ref):
    return subprocess.check_output(
        ["git", "rev-parse", "--verify", ref + "^{commit}"], cwd=ROOT, text=True, stderr=subprocess.PIPE
    ).strip()


class Installed:
    def __init__(self, repo, roles):
        self.repo = repo
        self.roles = roles
        self.skills = repo / ".agents/skills"
        self.scripts = self.skills / "pr-protocol/scripts"
        self.root = repo.parent
        self.env = dict(
            HOME=str(self.root / "home"),
            PATH=f"{self.root}:/usr/bin:/bin",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_ALLOW_PROTOCOL="file",
            PYTHONDONTWRITEBYTECODE="1",
            AOS_DIR=str(self.root),
            AOS_TELEMETRY="off",
            GIT_AUTHOR_NAME="Fixture",
            GIT_AUTHOR_EMAIL="fixture@example.invalid",
            GIT_COMMITTER_NAME="Fixture",
            GIT_COMMITTER_EMAIL="fixture@example.invalid",
        )
        gh = self.root / "gh"
        gh.write_text(FORGE)
        gh.chmod(0o700)
        self.base = self.run("git", "rev-parse", "HEAD").strip()
        self.head = self.base
        self.change(41)

    def run(self, *argv, **env):
        return subprocess.run(
            argv,
            cwd=self.repo,
            env=self.env | env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        ).stdout

    def change(self, value):
        (self.repo / "answer.py").write_text(f"answer = {value}\n")
        self.run("git", "add", "answer.py")
        self.run("git", "commit", "-qm", f"answer {value}")
        prior = self.head
        self.head = self.run("git", "rev-parse", "HEAD").strip()
        forge = dict(headRefOid=self.head, baseRefOid=self.base, state="OPEN", labels=[], body="", changedFiles=1)
        (self.repo / "forge.json").write_text(json.dumps(forge))
        patch = self.run("git", "diff", prior, self.head, "--", "answer.py")
        self.package = f"# Review package: PR #7 {prior}..{self.head}\n## Diff\n{patch}"
        (self.repo / "package").write_text(self.package)

    def bind(self, harness, t3):
        self.env.update(AOS_RUNTIME=harness, AOS_T3=str(int(t3)))
        seats = {}
        for sid, role in self.roles.items():
            parent = (
                None
                if sid == "scheduler"
                else "scheduler"
                if sid == "owner" or self.roles == OLD and sid == "writer"
                else "owner"
            )
            run = dict(id="e-" + sid, session=sid, thread="", codexThread="", harness=harness, subagent="")
            seats[sid] = dict(
                id=sid,
                skill=role,
                executions=[run],
                status="active",
                mode="role",
                lane=None,
                parent=parent,
                scope={"pr": 7},
            )
        fleet = dict(
            schema=1,
            repository="example/fixture",
            primary="box",
            fleet="f",
            epoch=1,
            seats=seats,
            history={},
            assignments=dict(owner=dict(root="scheduler", issues=[], prs=[7], terminal="land")),
        )
        (self.root / "fleet.json").write_text(json.dumps(fleet))

    def cli(self, sid, script, *args):
        return self.run(
            sys.executable,
            self.scripts / script,
            *args,
            AOS_AGENT=sid,
            AOS_SKILL=self.roles[sid],
            AOS_EXECUTION="e-" + sid,
            CLAUDE_CODE_SESSION_ID=sid,
            CODEX_SESSION_ID=sid,
        )

    def reads(self, sid):
        role = self.roles[sid]
        skill = (self.skills / role / "SKILL.md").read_text()
        output = self.cli(sid, "aos-read-protocol.py", role, "--preview", "--max-chars", "1000000")
        if "READ|done|" not in output or "READ|missing|" in output:
            raise ValueError(f"incomplete loader for {role}")
        return skill, output

    def review(self, verdict):
        # The old reader returned its word directly. The new reader must attest.
        if self.roles == OLD:
            return []
        args = ["--pr", "7", "--head", self.head]
        plan = self.cli("owner", "aos_review.py", "plan", *args, "--package", "package", "--reader", "reader")
        attest = self.cli(
            "reader",
            "aos_review.py",
            "attest",
            "--pr",
            "7",
            "--plan",
            plan.split("|")[1],
            "--package",
            "package",
            "--verdict",
            verdict,
            *(["--finding", "F1"] if verdict == "BLOCKS" else []),
        )
        derived = self.cli("owner", "aos_review.py", "verdict", *args)
        if derived.strip() != "VERDICT|" + verdict:
            raise ValueError("unexpected verdict")
        return [plan, attest, derived]


def evidence(install):
    install.bind("codex", True)
    blocked = install.review("BLOCKS")
    old = install.head
    install.change(42)
    clean = install.review("LGTM")
    return dict(old=old, head=install.head, package=install.package, blocked=blocked, clean=clean)


def sample(install, facts, case):
    harness, t3, nested, parallel, direct = CASES[case]
    install.bind(harness, t3)
    control = install.roles == OLD
    events = []
    loaded = set()

    def add(kind, actor, key, result=""):
        events.append(dict(kind=kind, actor=actor, key=key, bytes=len(result.encode("utf-8"))))

    def turn(actor, action):
        add("turn", actor, action)
        if actor not in loaded:
            loaded.add(actor)
            skill, loader = install.reads(actor)
            add("skill", actor, "entry", skill)
            add("loader", actor, "required", loader)
            for line in loader.splitlines():
                if line.startswith("==> "):
                    add("read", actor, line.split(" (")[0].split("/")[-1])
        add("helper", actor, "whoami", install.cli(actor, "aos_seats.py", "whoami", "--seat", actor))

    def route(worker, request, result):
        relay = False
        if not control:
            flags = [flag for flag, on in (("--nested", nested), ("--parallel", parallel), ("--direct", direct)) if on]
            placement = install.cli("owner", "aos_scheduler.py", "placement", install.roles[worker], *flags)
            add("helper", "owner", "placement", placement)
            relay = not (t3 and nested and direct)
            mechanism = "delegate_task" if t3 and nested else "parent"
            capacity = "parallel" if t3 and nested and parallel else "serial"
            delivery = "relay" if relay else "direct"
            if placement.strip() != f"PLACE|{mechanism}|delivery={delivery}|capacity={capacity}|recovery=reconcile":
                raise ValueError(f"unexpected placement for {case}")
        elif worker == "writer":
            add("notice", "scheduler", "blocked", f"BLOCKS #7 {facts['old']} F1")
            turn("scheduler", "route-fix")
            add("decision", "scheduler", worker)
        if relay:
            add("send", "owner", "request-" + worker, request)
            turn("scheduler", "forward-" + worker)
            add("relay", "scheduler", "request-" + worker)
        sender = "scheduler" if relay or control and worker == "writer" else "owner"
        add("send", sender, worker, request)
        add("resume", sender, worker)
        turn(worker, "work")
        if worker == "writer":
            add("write", worker, "fix", facts["head"])
        else:
            add("package", worker, "delta", facts["package"])
            if facts["clean"]:
                add("helper", worker, "attest", facts["clean"][1])
        add("notice", sender, worker, result)
        if sender == "scheduler":
            turn(sender, "return-" + worker)
            add("relay" if relay else "decision", sender, "reply-" + worker)
            add("send", sender, "reply-" + worker, result)
        turn("owner", "after-" + worker)

    turn("owner", "blocked")
    if facts["blocked"]:
        add("helper", "owner", "verdict", facts["blocked"][-1])
    add("write", "owner", "blocked", "VERDICT|BLOCKS F1\n")
    if not control:
        path = install.skills / "pr-owner/references/fixes.md"
        add("skill", "owner", "fixes", path.read_text().split("## Ask once")[0])
    route("writer", f"Fix F1 on #7 at {facts['old']}. Test and push.", f"hold-clear #7 {facts['head']}")
    if facts["clean"]:
        add("helper", "owner", "plan", facts["clean"][0])
    plan = " plan=" + facts["clean"][0].split("|")[1] if facts["clean"] else ""
    route("reader", f"Review F1 delta on #7 at {facts['head']}{plan}", f"LGTM #7 {facts['head']}")
    if facts["clean"]:
        add("helper", "owner", "verdict", facts["clean"][-1])
    add("write", "owner", "clean", "VERDICT|LGTM\n")
    return events


def summarize(events):
    counts = Counter(row["kind"] for row in events)
    scheduler = Counter(row["kind"] for row in events if row["actor"] == "scheduler")
    sizes = Counter()
    for row in events:
        sizes[row["kind"]] += row["bytes"]
    return dict(
        schedulerDecisions=scheduler["decision"],
        schedulerActivations=scheduler["turn"],
        schedulerRelays=scheduler["relay"],
        automaticNotices=counts["notice"],
        explicitSends=counts["send"],
        launches=counts["launch"],
        resumes=counts["resume"],
        turns=counts["turn"],
        monitors=counts["monitor"],
        writes=counts["write"],
        requiredReads=counts["read"] + counts["skill"],
        results=counts["helper"] + counts["package"] + counts["loader"],
        returnedBytes=sum(sizes.values()),
        bytesByKind={k: v for k, v in sizes.items() if v},
    )


def grade(control, events, case):
    base, current = map(summarize, (control, events))
    problems = []
    _, t3, nested, _, direct = CASES[case]
    # Each worker needs one request/reply pair via the parent when no route exists.
    hops = 0 if t3 and nested and direct else 2
    expected = dict(
        schedulerDecisions=0,
        schedulerActivations=2 * hops,
        schedulerRelays=2 * hops,
        automaticNotices=2,
        explicitSends=2 + 2 * hops,
        resumes=2,
        monitors=0,
        launches=0,
        writes=3,
    )
    for key, wanted in expected.items():
        if current[key] != wanted:
            problems.append(key)
    for kind, keys in {
        "resume": ["writer", "reader"],
        "write": ["blocked", "fix", "clean"],
        "notice": ["writer", "reader"],
        "send": (
            ["request-writer", "writer", "reply-writer", "request-reader", "reader", "reply-reader"]
            if hops
            else ["writer", "reader"]
        ),
    }.items():
        if [e["key"] for e in events if e["kind"] == kind] != keys:
            problems.append(kind)
    if not hops:
        for metric in ("explicitSends", "launches", "returnedBytes"):
            if current[metric] > base[metric]:
                problems.append("budget-" + metric)
    return dict(
        case=case,
        metrics=current,
        transportHops=hops,
        fallbackWakes=current["schedulerActivations"] if hops else 0,
        failures=problems,
        trace=events,
    )


def probe():
    try:
        old = revision(CONTROL)
    except subprocess.CalledProcessError:
        return dict(error="v0.7.2 unavailable. Fetch the release tag before running probe-one-fix."), 2
    try:
        head = revision("HEAD")
        with consumer(old) as repo:
            install = Installed(repo, OLD)
            control = sample(install, evidence(install), "nested")
        with consumer(head) as repo:
            install = Installed(repo, ROLES)
            facts = evidence(install)
            rows = [grade(control, sample(install, facts, case), case) for case in CASES]
        result = dict(
            mode="scripted-first-touch",
            control=old,
            candidate=head,
            baseline=summarize(control),
            controlTrace=control,
            samples=rows,
        )
        return result, int(any(row["failures"] for row in rows))
    except subprocess.CalledProcessError as e:
        return dict(
            error=f"Fixture command failed: {Path(e.cmd[0]).name} ({e.returncode})", detail=str(e.stderr)[-300:]
        ), 2
    except (ValueError, OSError, subprocess.TimeoutExpired, IndexError) as e:
        return dict(error=str(e)), 2
