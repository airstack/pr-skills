#!/usr/bin/env python3
"""Rehearse the v0.8.3 to v0.9.0 upgrade in a disposable consumer.

Only read the source checkout. Pin HEAD and the released predecessor locally.
No real fleet, CLI login, upstream tag write, network fetch or provider request.
"""

import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1]
OLD, NEW = "v0.8.3", "v0.9.0"
SCRIPTS = Path(".agents/skills/pr-protocol/scripts")
UPDATER = "aos-skills-update.py"
LOCK = Path(".aos-pr-skills/config/pr-skills.lock")
REPO = "example/fixture"

# Crash inside the target merge operation, after one real write and before its lock update.
INTERRUPT = """
import os, runpy, sys
from pathlib import Path
sys.path.insert(0,str(Path(sys.argv[1]).parent))
module=runpy.run_path(sys.argv[1])
def interrupted(*args):
    module["put"](*args)
    os._exit(86)
module["main"].__globals__["put"] = interrupted
sys.exit(module["main"](["merge",sys.argv[2]]))
"""

FORGE = """#!/usr/bin/env python3
import json,os,sys
from pathlib import Path
args=sys.argv[1:3]
if args==["issue","list"]: print('[{"number":99,"createdAt":"2026-01-01"}]')
elif args==["issue","view"]: print(Path(os.environ["BOARD"]).read_text())
elif args==["pr","view"]: print('{"number":7,"state":"OPEN"}')
elif args==["repo","view"]: print("example/fixture")
elif args==["api","graphql"]:
    pr=dict(number=7,title="pending",isDraft=False,labels=dict(nodes=[]),body="Closes #42",
            createdAt="2026-01-01",headRefOid="a"*40,headRefName="fix",baseRefName="main")
    rows=dict(nodes=[pr],pageInfo=dict(hasNextPage=False,endCursor=None))
    print(json.dumps(dict(data=dict(repository=dict(pullRequests=rows)))))
else: sys.exit("Unexpected forge operation")
"""


def require(test, reason):
    if not test:
        raise SystemExit(reason)


class Rehearsal:
    def __init__(self, root):
        self.root = root
        self.primary = root / "consumer"
        self.trees = (self.primary, root / "lane-a", root / "lane-b")
        self.state = self.primary / ".aos-pr-skills/state"
        self.upstream = root / "upstream"
        self.board = root / "board.json"
        home = root / "home"
        home.mkdir()
        self.env = dict(
            HOME=str(home),
            PATH=f"{root}:{Path(sys.executable).parent}:/usr/bin:/bin",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_ALLOW_PROTOCOL="file",
            GIT_TERMINAL_PROMPT="0",
            GIT_AUTHOR_NAME="Fixture",
            GIT_AUTHOR_EMAIL="fixture@example.invalid",
            GIT_COMMITTER_NAME="Fixture",
            GIT_COMMITTER_EMAIL="fixture@example.invalid",
            AOS_RUNTIME="claude",
            AOS_T3="1",
            AOS_TELEMETRY="off",
            AOS_SKILLS_LOCAL_EDITS="no",
            AOS_SKILLS_UPSTREAM=self.upstream.as_uri(),
            PYTHONDONTWRITEBYTECODE="1",
            GH_REPO=REPO,
            BOARD=str(self.board),
        )
        for name, script in (("gh", FORGE), ("t3", "#!/bin/sh\nexit 1\n"), ("pr-telemetry", "#!/bin/sh\nexit 1\n")):
            (root / name).write_text(script)
            (root / name).chmod(0o700)

    def run(self, cwd, *argv, actor=None, rc=0):
        p = subprocess.run(
            argv,
            cwd=cwd,
            env=self.env | (actor or {}),
            capture_output=True,
            text=True,
            timeout=90,
            stdin=subprocess.DEVNULL,
        )
        require(p.returncode == rc, f"{argv} expected {rc}, got {p.returncode}\n{p.stderr[-1000:]}\n{p.stdout[-1000:]}")
        return p.stdout.strip()

    def git(self, cwd, *args):
        return self.run(cwd, "git", *args)

    def cli(self, name, *args, cwd=None, **kwargs):
        cwd = cwd or self.primary
        return self.run(cwd, sys.executable, cwd / SCRIPTS / name, *args, **kwargs)

    def data(self):
        return json.loads((self.state / "fleet.json").read_text())

    def setup(self):
        self.head = self.git(SOURCE, "rev-parse", "--verify", "HEAD^{commit}")
        self.old = self.git(SOURCE, "rev-parse", "--verify", OLD + "^{commit}")
        self.git(self.root, "init", "-q", "-b", "main", str(self.upstream))
        self.git(
            self.upstream,
            "fetch",
            "--no-tags",
            str(SOURCE),
            f"{self.old}:refs/tags/{OLD}",
            f"{self.head}:refs/tags/{NEW}",
        )
        self.git(self.upstream, "checkout", "-q", "--detach", OLD)
        skills = self.upstream / json.loads((self.upstream / "pr-skills.json").read_text())["skills"]
        self.git(self.root, "init", "-q", "-b", "main", str(self.primary))
        (self.primary / "AGENTS.md").write_text("Fixture fleet for offline upgrade.\n")
        (self.primary / ".gitignore").write_text("/.aos-pr-skills/state/\n")
        cfg = self.primary / ".aos-pr-skills/config"
        cfg.mkdir(parents=True)
        shutil.copy(skills / "pr-protocol/tests/fixture.pr-skills.env", cfg / "pr-skills.env")
        shutil.copytree(skills / "pr-protocol/references/templates", cfg.parent / "policy")
        self.run(self.primary, sys.executable, skills / "pr-protocol/scripts" / UPDATER, "run", OLD)
        self.git(self.primary, "add", ".")
        self.git(self.primary, "commit", "-qm", "Install release")
        for tree in self.trees[1:]:
            self.git(self.primary, "worktree", "add", "-q", "--detach", str(tree))
        self.check(OLD)
        self.cli("aos_seats.py", "init", REPO, "--alias", "fixture")
        data = self.data()
        header = "<!-- aos fleet={fleet} primary={primary} epoch={epoch} schema=1 -->".format(**data)
        self.board.write_text(json.dumps(dict(number=99, state="OPEN", body="heartbeat\n" + header + "\nPlan: paused")))
        print(f"PASS baseline={self.old} candidate={self.head} checkouts=3 strict=yes", flush=True)

    def check(self, tag):
        sha = self.old if tag == OLD else self.head
        for tree in self.trees:
            check = self.cli(UPDATER, "check", cwd=tree)
            require(f"DONE|check tag={tag} local=0 patches=0 docs=0 strict=yes" in check, "strict check failed")
            require(f"commit {sha}" in (tree / LOCK).read_text().splitlines(), "wrong locked commit")
            layout = json.loads(self.git(self.upstream, "show", f"{tag}:pr-skills.json"))
            expected = set(
                self.git(self.upstream, "ls-tree", "-d", "--name-only", f"{tag}:{layout['skills']}").splitlines()
            )
            actual = {p.parent.name for p in (tree / ".agents/skills").glob("pr-*/SKILL.md")}
            require(actual == {name for name in expected if name.startswith("pr-")}, "skill inventory differs")
            for obsolete, wanted in (
                ("pr-review-owner", "pr-owner"),
                ("pr-review-subagent", "pr-reviewer"),
                ("pr-status", "pr-assistant"),
            ):
                installed = tree / ".agents/skills"
                require(
                    (installed / wanted / "SKILL.md").is_file() and not (installed / obsolete / "SKILL.md").exists(),
                    "wrong roles",
                )

    def bind(self, name, role, *args, cwd=None):
        actor = dict(CLAUDE_CODE_SESSION_ID=name, T3CODE_THREAD_ID="fixture-" + name)
        out = self.cli("aos-read-protocol.py", role, *args, "--max-chars", "1000000", actor=actor, cwd=cwd)
        m = re.search(r"^BINDING\|seat=([^|]+)\|execution=([^|]+)\|", out, re.M)
        require(m and "READ|done|" in out, "missing binding")
        return dict(**actor, AOS_AGENT=m[1], AOS_EXECUTION=m[2], AOS_SKILL=role)

    def director(self, name):
        return self.bind(name, "pr-director", "--new", "--model", "fixture", "--effort", "medium", "--request", name)

    def assign(self, actor, role, key, *args, rc=0):
        result = self.cli(
            "aos_seats.py", "assign", role, "--parent", actor["AOS_AGENT"], "--request", key, *args, actor=actor, rc=rc
        )
        if not rc:
            require(result.startswith("ASSIGNED|"), "assignment missing")
            return result.split("|")[1]

    def drain(self):
        self.old_root = self.director("old-director")
        lane = self.assign(self.old_root, "pr-coordinator", "old-lane", "--lane", "web", "--board", "99")
        actor = self.bind("old-lane", "pr-coordinator", "--seat", lane, cwd=self.trees[1])
        assigned = self.assign(actor, "pr-owner", "old-owner", "--pr", "7", "--terminal", "land")
        self.cli("aos-message.py", "send", "--seat", lane, "old GO", actor=self.old_root)
        order = self.cli("aos-message.py", "send", "--pr", "7", "--key", "brief", "old GO", actor=self.old_root)
        order_id = order.splitlines()[0].split("|")[1]
        self.hold = (
            self.cli("aos-fleet.py", "hold", "--pr", "7", "--action", "merge", "operator hold", actor=self.old_root)
            .splitlines()[0]
            .split("|")[1]
        )
        self.pause = (
            self.cli("aos-fleet.py", "pause", "--fleet", "cutover", actor=self.old_root).splitlines()[0].split("|")[1]
        )
        self.marker = self.state / "fleet/director.md"
        self.marker.parent.mkdir(exist_ok=True)
        self.marker.write_text("## State\npaused: yes\n")
        inventory = self.cli("aos_seats.py", "inventory", actor=self.old_root)
        require("active=2|assigned=1" in inventory, "missing active or assigned receiver")
        pending = self.cli("board.py", "landing", "show", actor=self.old_root)
        require(not self.data().get("landing"), "unexpected pending merge")
        (self.root / "handoff").write_text(
            inventory + "\n" + pending + f"\nhold={self.hold} pause={self.pause} recheck=7\n"
        )
        self.cli("aos-message.py", "clear", order_id, actor=self.old_root)
        self.cli("aos_seats.py", "abandon", "--seat", assigned, "--dispatch-disabled")
        for identity in (actor, self.old_root):
            self.cli(
                "aos_seats.py",
                "retire",
                "--seat",
                identity["AOS_AGENT"],
                "--execution",
                identity["AOS_EXECUTION"],
                "--receiver-disabled",
            )
        self.stopped = self.data()
        require(all(s["status"] == "completed" for s in self.stopped["seats"].values()), "old receiver still open")
        print(
            "PASS paused board, two active and one assigned, held PR 7 recorded, no lease and receivers fenced",
            flush=True,
        )

    def rollback(self):
        # Restore the installed distribution only. Restoring fleet state
        # from a backup here would mask a mutation by the installer.
        for tree in self.trees:
            shutil.rmtree(tree / ".agents/skills")
            (tree / ".aos-pr-skills/aos").unlink(missing_ok=True)
            self.git(tree, "restore", "--source=HEAD", "--", ".agents/skills", str(LOCK))
        self.check(OLD)
        for tree in self.trees:
            residue = self.git(tree, "status", "--porcelain", "--untracked-files=all")
            require(not residue, f"rollback left changes in {tree.name}: {residue}")
        require(self.data() == self.stopped, "authority rollback differs")
        self.controls()

    def controls(self):
        data = self.data()
        require(data["inbox"] == self.stopped["inbox"], "inbox generation changed")
        db_path = self.state / "inbox.sqlite3"
        with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
            require(db.execute("pragma integrity_check").fetchone() == ("ok",), "inbox corrupted")
            require(
                db.execute("select * from identity").fetchone() == (data["fleet"], data["epoch"], data["inbox"], 1),
                "wrong identity",
            )
            rows = set(db.execute("select id,scope,target,slot from live where op='control'"))
            require(
                rows == {(int(self.pause), "fleet", "*", "pause"), (int(self.hold), "pr", "7", "hold.merge")},
                "control drift",
            )

    def exercise(self):
        self.setup()
        self.drain()
        self.controls()
        self.git(self.upstream, "checkout", "-q", "--detach", NEW)
        layout = json.loads((self.upstream / "pr-skills.json").read_text())
        installer = self.upstream / layout["skills"] / "pr-protocol/scripts" / UPDATER
        path = ".agents/skills/pr-director/SKILL.md"
        edited = self.primary / path
        edited.write_text("Local override\n")
        preview = self.run(self.primary, sys.executable, installer, "preview", NEW)
        require(f"CONFLICT|path={path}" in preview, "missing conflict in preview")
        require(edited.read_bytes() == b"Local override\n", "preview changed local edit")
        blocked = self.run(self.primary, sys.executable, installer, "run", NEW, rc=1)
        require("RESULT|stopped|update" in blocked and f"CONFLICT|path={path}" in blocked, "missing conflict stop")
        require("<<<<<<< local\nLocal override\n=======\n" in edited.read_text(), "lost local side of conflict")
        self.rollback()
        print("PASS local edit preserved in conflict, clean rollback", flush=True)
        self.run(self.primary, sys.executable, "-c", INTERRUPT, str(installer), NEW, rc=86)
        # The old checker cannot see a newly added launcher outside the old lock.
        changed = self.git(
            self.primary, "status", "--porcelain", "--untracked-files=all", "--", ".agents/skills", ".aos-pr-skills/aos"
        )
        require(changed and f"tag {OLD}" in (self.primary / LOCK).read_text().splitlines(), "missed partial install")
        self.rollback()
        print("PASS interrupted update detected, matched rollback", flush=True)
        for tree in self.trees:
            self.run(tree, sys.executable, installer, "run", NEW)
        self.check(NEW)
        self.rollback()
        print("PASS complete upgrade rolled back without restoring state", flush=True)
        for tree in self.trees:
            self.run(tree, sys.executable, installer, "run", NEW)
        for tree, fault in zip(self.trees[1:], ("missing", "mode")):
            launcher = tree / ".aos-pr-skills/aos"
            if fault == "missing":
                launcher.unlink()
            else:
                launcher.chmod(0o644)
            out = self.cli(UPDATER, "check", cwd=tree, rc=1)
            require("LAUNCHER|missing-or-invalid" in out, "undetected launcher fault")
            self.cli(UPDATER, "run", NEW, cwd=tree)
        self.check(NEW)
        for tree in self.trees:
            result = self.run(tree, ".aos-pr-skills/aos", "fleet", "paused")
            require(result == "PAUSED|yes", "launcher missed pause")
        print("PASS strict upgrade, missing launcher and execute bit repaired, all checkouts paused", flush=True)
        self.controls()
        require(self.data() == self.stopped, "install changed authority")
        self.cli("aos_seats.py", "whoami", actor=self.old_root, rc=1)
        fresh = self.director("new-director")
        for tree in self.trees:
            self.cli("aos_seats.py", "whoami", actor=fresh, cwd=tree)
            require(self.cli("aos-fleet.py", "paused", cwd=tree) == "PAUSED|yes", "lost pause")
            self.cli("aos-fleet.py", "check", "--pr", "7", actor=fresh, rc=1, cwd=tree)
        self.assign(fresh, "pr-coordinator", "paused-lane", "--lane", "web", "--board", "99", rc=1)
        require("old GO" not in self.cli("aos-message.py", "inbox", "--all", actor=fresh), "old order replayed")
        report = self.cli("aos_scheduler.py", "admit", "status")
        require(
            "roots=1|owners=0" in report
            and "paused=1|controls=2" in report
            and f"ROOT|{fresh['AOS_AGENT']}|director|route=unique" in report,
            "unexpected fresh authority",
        )
        require(not self.data().get("landing"), "inherited merge grant")
        self.controls()
        print(
            "PASS fresh director while paused, same controls and authority from three checkouts, no inherited GO or merger",
            flush=True,
        )
        self.marker.write_text("## State\npaused: no\n")
        self.cli("aos-fleet.py", "resume", "--fleet", "--id", self.pause, "--owner-confirmed", actor=fresh)
        owner = self.assign(fresh, "pr-owner", "fresh-owner", "--pr", "7", "--terminal", "land")
        new = self.bind("fresh-owner", "pr-owner", "--seat", owner, cwd=self.trees[2])
        result = self.cli("aos-fleet.py", "check", "--action", "merge", "--pr", "7", actor=new, rc=1, cwd=self.trees[1])
        require("hold.merge" in result, "missing retained PR hold")
        self.cli("aos-fleet.py", "check", "--action", "merge", "--pr", "8", actor=fresh)
        require("old GO" not in self.cli("aos-message.py", "inbox", "--all", actor=new), "old owner order leaked")
        print("PASS simulated resume, fresh PR owner, held PR still blocked, unrelated PR clear", flush=True)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="fleet-rehearsal-") as temp:
        Rehearsal(Path(temp)).exercise()
