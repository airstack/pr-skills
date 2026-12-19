"""Exercise the installed candidate against released writers in a temporary repo."""

import argparse
import io
import json
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from tempfile import TemporaryDirectory

if __package__:
    from . import package
    from .candidate import candidate
    from .transition import BASELINE, blob
else:
    import package
    from candidate import candidate
    from transition import BASELINE, blob

SOURCE = package.SOURCE
OLD_HOME = ".aos-pr-skills"
OLD_LAUNCH = OLD_HOME + "/aos"
SCRIPTS = ".agents/skills/pr-protocol/scripts"

# Bind through the released implementation without running setup, telemetry or
# model discovery. Simulated sessions have no running receivers.
BIND = """
import json,sys
from argparse import Namespace
sys.path.insert(0, sys.argv[1])
from aos_binding import bind
role, sid = sys.argv[2:]
args = Namespace(new=not sid, seat=sid, request=role)
if not sid:
    args.model='fixture'
    args.effort='medium'
seat, execution=bind(args,role)
print(json.dumps({"AOS_AGENT":seat["id"], "AOS_EXECUTION":execution["id"], "AOS_SKILL":role}))
"""

# Run the migration and readback inside the prepared environment so its exact
# writer pin, registry and packaged imports are exercised.
CONVERT = """
import json,sys
from pathlib import Path
from aos.core.api import Caller
from aos.plugins.migration import convert
from aos.sdk import connect
src,dst = map(Path,sys.argv[1:3])
digest,pin,seat,execution=sys.argv[3:]
if convert(src,dst,digest)["blockers"]!=["migration.recheck_ack_required"] or dst.exists():
    sys.exit("queue converted without operator consent")
report=convert(src,dst,digest,recheck_queued=True)
if report["blockers"] or not report["converted"]:
    sys.exit(str(report["blockers"]))
with connect(dst,Caller(seat,execution)) as sdk:
    def value(key):
        return json.loads(sdk.state.read(key)[1])
    if not sdk.registry.writer.endswith("-"+pin):
        sys.exit("wrong prepared writer")
    if not value("control/fleet")["active"] or not value("control/pr/7/merge")["active"]:
        sys.exit("missing controls")
    if len(sdk.call("inbox.list",{}).data["items"]) != 1:
        sys.exit("missing mail")
    if value("migration/source")["activation"] != "blocked":
        sys.exit("detached state activated")
# Prove releasing the fleet pause alone does not clear the PR hold. Exercise
# this only in the detached copy. The promoted fixture stays paused throughout.
item=report["recheck_queued"][0]
pr=item["pr"]
with connect(dst) as op:
    pause=json.loads(op.state.read("control/fleet")[1])
    hold=json.loads(op.state.read("control/pr/7/merge")[1])
    if op.call("control.release",{"token":pause["token"]}).exit_code:
        sys.exit("cannot release fleet pause in copy")
    if op.call("scheduler.observe",dict(pr=pr,branch="docs",issues=[item["issue"]],head=item["head"],state="open",generation=1)).exit_code:
        sys.exit("cannot supply fresh fixture PR evidence")
    owner=item["owner"]
    eid=json.loads(op.state.read("seat/"+owner)[1])["execution"]
    with connect(dst,Caller(owner,eid)) as sdk:
        params={"pr":pr,"head":item["head"],"issue":item["issue"]}
        result=sdk.call("landing.enqueue",params)
        if result.code!="pr_held":
            sys.exit("expected hold, got "+result.code)
        if op.call("control.release",{"token":hold["token"],"pr":pr,"action":"merge"}).exit_code:
            sys.exit("cannot release hold in copy")
        result=sdk.call("landing.enqueue",params)
        if result.code!="landing.review_required":
            sys.exit("expected fresh review, got "+result.code)
print(json.dumps({"seats":report["seats"], "controls":report["controls"], "messages":report["messages"]}))
"""


# Only crash injection needs the Python entry point. All other transitions
# use the candidate CLI unchanged.
INTERRUPT = """
from pathlib import Path
from unittest.mock import patch
from aos.cli import main
with patch.object(Path,"rename",side_effect=InterruptedError):
    main()
"""


def require(test, reason):
    if not test:
        raise SystemExit(reason)


def legacy_fixture(primary, upstream):
    """Install the exact v0.8.5 archive with a rendered skill and old lock."""
    archive = subprocess.check_output(
        ["git", "-C", upstream, "archive", BASELINE, "skills"]
    )
    primary.mkdir()
    with tarfile.open(fileobj=io.BytesIO(archive)) as data:
        data.extractall(primary / ".agents", filter="data")
    config = primary / OLD_HOME / "config"
    config.mkdir(parents=True)
    protocol = primary / ".agents/skills/pr-protocol"
    shutil.copy2(protocol / "tools/aos.py", primary / OLD_LAUNCH)
    lines = [
        "upstream airstack/pr-skills",
        "tag v0.8.5",
        "commit " + BASELINE,
        "token AOS_DOC_AGENTS AGENTS.md",
    ]
    for path in [primary / OLD_LAUNCH, *sorted((primary / ".agents").rglob("*"))]:
        if path.is_file():
            name = path.relative_to(primary).as_posix()
            raw = path.read_bytes()
            lines.append(f"file {blob(raw)} {name}")
            if name.endswith(".md") and b"{{AOS_DOC_AGENTS}}" in raw:
                rendered = raw.replace(b"{{AOS_DOC_AGENTS}}", b"`AGENTS.md`")
                path.write_bytes(rendered)
                lines.append(f"rendered {blob(rendered)} {name}")
    (config / "pr-skills.lock").write_text("\n".join(lines) + "\n")


class Trial:
    def __init__(self, root, *, old_aos=False):
        self.root = root
        self.primary = root / "consumer"
        self.stale = root / "linked"
        self.candidate = root / "candidate"
        self.old_aos = old_aos
        self.source = self.primary / (".aos" if old_aos else OLD_HOME + "/state")
        self.home = "tools/aos" if old_aos else package.HOME
        self.launch = self.home + "/aos"
        self.backup = root / "backup"
        self.authority = self.primary / ".git/aos"
        self.env = {
            "AOS_RAW_JSON": "1",
            "HOME": str(root),
            "PATH": f"{root}:{Path(sys.executable).parent}:/usr/bin:/bin",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_ALLOW_PROTOCOL": "file",
            "GIT_TERMINAL_PROMPT": "0",
            "GH_REPO": "example/project",
            "AOS_RUNTIME": "claude",
            "AOS_T3": "1",
            "AOS_TELEMETRY": "off",
            "AOS_RUNTIME_CACHE": str(root / "cache"),
            "AOS_HOST_FILE": str(root / "host"),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        gh = root / "gh"
        gh.write_text("""#!/bin/sh
case "$*" in
"api graphql"*) echo '{"data":{"repository":{"pullRequests":{"nodes":[{"number":7,"title":"queued","isDraft":false,"labels":{"nodes":[]},"body":"Review depth: reports","createdAt":"2026-01-01","headRefOid":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","headRefName":"docs","baseRefName":"main"}],"pageInfo":{"hasNextPage":false,"endCursor":null}}}}}' ;;
"issue view 42 "*) echo '{"labels":[]}' ;;
"repo view"*) echo 'example/project' ;;
"pr view 7 "*--jq*) echo aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa ;;
"pr view 7 "*) echo '{"number":7,"state":"OPEN","headRefOid":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","baseRefOid":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","changedFiles":1,"body":"Review depth: reports","labels":[]}' ;;
*"repos/example/project/pulls/7/files"*) echo '[[{"filename":"docs/guide.md","changes":3}]]' ;;
*repos/example/project*) echo '{"node_id":"R_123","full_name":"example/project"}' ;;
*) exit 1 ;;
esac
""")
        gh.chmod(0o700)
        for name in ("t3", "pr-telemetry"):
            stub = root / name
            stub.write_text("#!/bin/sh\nexit 1\n")
            stub.chmod(0o700)

    def run(self, cwd, *args, actor=None, fail=False, plan=None):
        result = subprocess.run(
            args,
            cwd=cwd,
            env=self.env | (actor or {}),
            input=json.dumps(plan).encode() if plan is not None else b"",
            capture_output=True,
            check=False,
            timeout=30,
        )
        require(
            bool(result.returncode) == fail,
            f"unexpected exit {result.returncode} ({args[0]}): "
            + (result.stderr + result.stdout).decode(errors="replace")[-500:],
        )
        return result.stdout + result.stderr if fail else result.stdout

    def setup(self, upstream):
        commit = subprocess.check_output(
            ["git", "-C", upstream, "rev-parse", "--verify", "v0.8.5^{commit}"],
            text=True,
        ).strip()
        require(commit == BASELINE, "unexpected v0.8.5 tag")
        legacy_fixture(self.primary, upstream)
        config = self.primary / OLD_HOME / "config"
        protocol = self.primary / ".agents/skills/pr-protocol"
        shutil.copy2(protocol / "tests/fixture.pr-skills.env", config / "pr-skills.env")
        if self.old_aos:
            with (config / "pr-skills.env").open("a") as settings:
                settings.write('\nAOS_DIR=".aos"\n')
            (self.primary / ".gitignore").write_text("/.aos/\n")
            (self.primary / ".aos.env").write_text(f"AOS_DIR={self.home}\n")
        shutil.copytree(protocol / "references/templates", config.parent / "policy")
        with (config.parent / "policy/docs-only-prs.md").open("a") as policy:
            policy.write(
                "\nFixture: a reports-only documentation PR needs no reader.\n"
            )
        (self.primary / OLD_HOME / ".gitignore").write_text("/state/\n")
        for args in (
            ("init", "-q"),
            ("add", "."),
            (
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.invalid",
                "commit",
                "-qm",
                "release",
            ),
            ("worktree", "add", "-qd", self.stale),
        ):
            self.run(self.primary, "git", *args)
        self.run(
            self.primary,
            OLD_LAUNCH,
            "seats",
            "init",
            "example/project",
            "--alias",
            "fixture",
        )
        self.director = self.bind(self.primary, "pr-director", "")
        lane = (
            self.run(
                self.primary,
                OLD_LAUNCH,
                "seats",
                "assign",
                "pr-coordinator",
                "--parent",
                self.director["AOS_AGENT"],
                "--request",
                "dispatch",
                "--lane",
                "dev",
                "--board",
                "99",
                actor=self.director,
            )
            .decode()
            .split("|")[1]
        )
        lane = lane.strip()
        self.lane = self.bind(self.stale, "pr-coordinator", lane)
        assigned = (
            self.run(
                self.stale,
                OLD_LAUNCH,
                "seats",
                "assign",
                "pr-owner",
                "--parent",
                lane,
                "--request",
                "owner",
                "--pr",
                "7",
                "--issue",
                "42",
                "--terminal",
                "land",
                actor=self.lane,
            )
            .decode()
            .split("|")[1]
            .strip()
        )
        self.owner = self.bind(self.stale, "pr-owner", assigned)
        head = ("--pr", "7", "--head", "a" * 40)
        self.run(
            self.primary,
            OLD_LAUNCH,
            "review",
            "classify",
            *head,
            "--class",
            "reports",
            "--reads",
            "0",
            "--cold",
            "0",
            actor=self.director,
        )
        self.run(self.stale, OLD_LAUNCH, "review", "plan", *head, actor=self.owner)
        queued = self.run(
            self.stale,
            sys.executable,
            SCRIPTS + "/board.py",
            "landing",
            "enqueue",
            *head,
            actor=self.owner,
        )
        require(b"WAKE|" in queued, "unclaimed offer missing")
        self.run(
            self.primary,
            OLD_LAUNCH,
            "message",
            "send",
            "--seat",
            lane,
            "Fixture",
            actor=self.director,
        )
        self.run(
            self.primary,
            OLD_LAUNCH,
            "fleet",
            "hold",
            "--pr",
            "7",
            "--action",
            "merge",
            "Check",
            actor=self.director,
        )
        self.run(
            self.primary,
            OLD_LAUNCH,
            "fleet",
            "pause",
            "--fleet",
            "Upgrade",
            actor=self.director,
        )
        # Add terminal records only to this stopped disposable fixture.
        # The old checkout must still load the augmented state after rollback.
        state = self.source / "fleet.json"
        data = json.loads(state.read_bytes())
        lane_row = data["seats"][self.lane["AOS_AGENT"]]
        ended = dict(
            lane_row["executions"][-1],
            id="prior-run",
            thread="old-lane",
            ended="2026-01-01T00:00:00Z",
            reason="end",
        )
        lane_row["executions"].insert(0, ended)
        data["seats"]["old-designer"] = dict(
            lane_row,
            id="old-designer",
            skill="pr-designer",
            status="completed",
            executions=[dict(ended, id="retired-run", thread="old-designer-thread")],
        )
        data["effects"] = {
            "finished": {"state": "done"},
            "cancelled": {"state": "absent"},
        }
        data["decisions"] = {"finished": {"status": "closed"}}
        state.write_text(json.dumps(data, sort_keys=True, indent=2))
        shutil.copytree(self.source, self.backup)
        print(
            "PASS v0.8.5 launcher, director, linked coordinator and owner, unclaimed landing, message, merge hold and fleet pause"
        )

    def bind(self, cwd, role, seat):
        actor = {"CLAUDE_CODE_SESSION_ID": role, "T3CODE_THREAD_ID": "fixture-" + role}
        return actor | json.loads(
            self.run(
                cwd, sys.executable, "-B", "-c", BIND, SCRIPTS, role, seat, actor=actor
            )
        )

    def check_stale(self):
        for command in (
            (OLD_LAUNCH, "seats", "end", "--seat", self.lane["AOS_AGENT"]),
            (sys.executable, SCRIPTS + "/board.py", "landing", "select"),
            (
                sys.executable,
                SCRIPTS + "/aos-message.py",
                "send",
                "--seat",
                self.director["AOS_AGENT"],
                "late",
            ),
        ):
            out = self.run(self.stale, *command, actor=self.lane, fail=True)
            require(
                b"incompatible or pending fleet schema" in out,
                "stale writer was not refused by schema " + repr(out[:250]),
            )

    def exercise(self):

        pin = candidate(self.candidate)
        self.run(
            self.root,
            sys.executable,
            SOURCE / "scripts/package.py",
            "prepare",
            self.candidate,
        )
        python = self.root / "cache" / pin / "bin/python"
        self.runtime = (python, "-I", "-B", "-m", "aos")

        def inspect(path):
            return json.loads(
                self.run(self.primary, *self.runtime, "migration", "inventory", path)
            )

        before = inspect(self.backup)
        require(not before["blockers"], str(before["blockers"]))
        require(
            (
                before["retired"],
                before["ended_executions"],
                before["resolved_effects"],
                before["resolved_decisions"],
            )
            == (1, 2, 2, 1),
            "incomplete retirement preview",
        )
        require(
            before["recheck_queued"]
            == [
                {
                    "pr": 7,
                    "head": "a" * 40,
                    "owner": self.owner["AOS_AGENT"],
                    "root": self.director["AOS_AGENT"],
                    "issue": 42,
                }
            ],
            "incomplete queue preview",
        )
        require(
            json.loads((self.backup / "fleet.json").read_bytes())["landing"]["lease"][
                "phase"
            ]
            == "offered",
            "missing old offer",
        )
        self.consent = (
            self.backup,
            "--expect",
            before["digest"],
            "--receivers-stopped",
            "--confirm-cutover",
        )
        self.pin = pin
        bootstrap = (
            *self.runtime,
            "--repo-root",
            ".",
            "--operator",
            "migration",
            "fence",
        )
        missing = self.run(self.primary, *bootstrap, *self.consent[:-1], fail=True)
        require(b"--confirm-cutover" in missing, "missing consent should refuse")
        wrong = self.run(self.stale, *bootstrap, *self.consent, fail=True)
        require(b"migration.primary_required" in wrong, "linked operator must refuse")

        def switch(*options):
            args = (
                sys.executable,
                SOURCE / "scripts/transition.py",
                "--repo-root",
                self.primary,
                "--from",
                self.candidate,
                "--backup",
                self.backup,
                "--expect",
                before["digest"],
                *options,
            )
            if self.old_aos and not options:
                for collision in (".aos", ".aos/nested"):
                    refusal = self.run(
                        self.primary, *args, actor={"AOS_DIR": collision}, fail=True
                    )
                    require(
                        b"choose a separate AOS_DIR" in refusal,
                        "state collision was not refused",
                    )
            self.transition = args
            preview = json.loads(self.run(self.primary, *args))
            result = json.loads(
                self.run(self.primary, *args, "--apply", preview["digest"])
            )
            require(result["applied"], "distribution change refused")

        def config(*options):
            args = (
                sys.executable,
                SOURCE / "scripts/migrate_config.py",
                "--repo-root",
                self.primary,
                *options,
            )
            preview = json.loads(self.run(self.primary, *args))
            self.run(self.primary, *args, "--apply", preview["digest"])

        def telemetry(*, pending):
            reply = json.loads(
                self.run(
                    self.primary,
                    sys.executable,
                    self.primary / self.home / package.ADAPTER,
                    "status",
                    "--api",
                    "2",
                    fail=pending,
                )
            )
            if pending:
                require(
                    reply == {"api": 2, "error": "pending_migration"},
                    "unconverted store visible to collector",
                )
            else:
                require(
                    reply["api"] == 2
                    and set(reply["stores"]) == {"events", "state"}
                    and all(
                        store["coverage"] == "unavailable"
                        for store in reply["stores"].values()
                    ),
                    "missing collector status after conversion",
                )
            require(not self.authority.exists(), "telemetry initialized a store")

        for phase in ("rollback", "seal"):
            staged = json.loads(self.run(self.primary, *bootstrap, *self.consent))
            require(
                staged["phase"] == "staged"
                and staged["recheck_queued"] == before["recheck_queued"],
                "staged incorrect snapshot",
            )
            self.check_stale()
            switch()
            telemetry(pending=True)
            config()
            telemetry(pending=False)
            require(package.verify(self.primary) == pin, "bad candidate")
            require(
                b"Commands" in self.run(self.primary, self.launch, "--help"),
                "launcher unavailable",
            )
            self.check_stale()
            if phase == "rollback":
                self.run(self.primary, self.launch, "--operator", "host", "enroll")
                self.refuse_init()
                config("--rollback")
                telemetry(pending=True)
                switch("--rollback")
                result = json.loads(
                    self.run(self.primary, *bootstrap[:-1], "rollback", *self.consent)
                )
                require(result["phase"] == "rolled_back", "v0.8.5 not restored")
                require(inspect(self.source) == before, "state changed on rollback")
                for checkout in (self.primary, self.stale):
                    require(
                        not self.run(
                            checkout,
                            "git",
                            "status",
                            "--porcelain",
                            "--untracked-files=all",
                        ),
                        "rollback residue",
                    )
                self.run(self.stale, OLD_LAUNCH, "seats", "inventory", actor=self.lane)
                old = (self.source / "fleet.json").stat().st_ino
                self.run(
                    self.stale,
                    sys.executable,
                    "-B",
                    "-c",
                    "import sys; sys.path.insert(0,sys.argv[1]); import aos_state\nwith aos_state.transaction(): pass",
                    SCRIPTS,
                    actor=self.lane,
                )
                require(
                    old != (self.source / "fleet.json").stat().st_ino
                    and inspect(self.source) == before,
                    "old writer failed after rollback",
                )
                print(
                    "PASS old writers refused before and after install, clean rollback, old writer restored"
                )
            else:
                python = self.root / "cache" / pin / "bin/python"
                counts = json.loads(
                    self.run(
                        self.root,
                        python,
                        "-I",
                        "-B",
                        "-c",
                        CONVERT,
                        self.backup,
                        self.root / "detached",
                        before["digest"],
                        pin,
                        self.lane["AOS_AGENT"],
                        self.lane["AOS_EXECUTION"],
                    )
                )
                require(
                    counts == {"seats": 3, "messages": 1, "controls": 2},
                    "conversion counts",
                )
                self.check_stale()
                self.refuse_init()
                print(
                    "PASS installed conversion requires consent, resume retains PR hold and releasing it requires fresh review"
                )
                self.promote(python)

    def refuse_init(self):
        result = self.run(
            self.primary,
            self.launch,
            "--operator",
            "fleet",
            "init",
            "--repo",
            "example/project",
            fail=True,
        )
        require(
            b"fleet.migration_required" in result and not self.authority.exists(),
            "dual authority risk: " + repr(result[:250]),
        )

    def promote(self, python):
        receivers = {}
        for name, actor in (
            ("lead", self.director),
            ("lane", self.lane),
            ("owner", self.owner),
        ):
            receivers[actor["AOS_AGENT"]] = {
                "previous": actor["AOS_EXECUTION"],
                "execution": "new-" + name,
                "route": "t3:fresh-" + name,
                "identity": "fixture-" + name,
                "shutdown": "stopped-" + name,
                "routing_verified": True,
            }
        args = (
            "--operator",
            "migration",
            "promote",
            *self.consent,
            "--repo",
            "example/project",
            "--node",
            "R_123",
        )
        lead = self.director["AOS_AGENT"]
        tests = (
            *(
                (
                    (*args, "--recheck-queued"),
                    {**receivers, lead: {**receivers[lead], **attempt}},
                    b"seat.receiver_in_use_or_fenced",
                )
                for attempt in (
                    {"route": "t3:old-lane"},
                    {"route": "t3:old-designer-thread"},
                    {"execution": "retired-run"},
                )
            ),
            (args, receivers, b"migration.recheck_ack_required"),
            ((*args, "--recheck-queued"), {}, b"migration.successors_incomplete"),
            (
                (*args[:-1], "R_wrong", "--recheck-queued"),
                receivers,
                b"migration.repository_mismatch",
            ),
        )
        for flags, plan, reason in tests:
            result = self.run(self.primary, self.launch, *flags, plan=plan, fail=True)
            require(
                reason in result and not self.authority.exists(),
                "unsafe publication " + repr(result[:200]),
            )
        args = (*args, "--recheck-queued")
        self.run(
            self.primary,
            python,
            "-I",
            "-B",
            "-c",
            INTERRUPT,
            "--repo-root",
            ".",
            *args,
            plan=receivers,
            fail=True,
        )
        require(
            not self.authority.exists()
            and json.loads((self.source / "fleet.json").read_bytes())[
                "cutover"
            ].startswith("sealed-"),
            "missing interrupted seal",
        )
        rejected = self.run(
            self.primary,
            self.launch,
            "--operator",
            "migration",
            "rollback",
            *self.consent,
            fail=True,
        )
        require(b"migration.stale_fence" in rejected, "rollback after seal")
        rejected = self.run(self.primary, *self.transition, "--rollback", fail=True)
        require(
            b"migration.stale_fence" in rejected, "distribution rollback after seal"
        )
        altered = json.loads(json.dumps(receivers))
        altered[self.lane["AOS_AGENT"]]["identity"] = "other"
        rejected = self.run(self.primary, self.launch, *args, plan=altered, fail=True)
        require(b"migration.stale_fence" in rejected, "new plan after seal")
        promoted = json.loads(
            self.run(self.primary, self.launch, *args, plan=receivers)
        )
        require(
            promoted["phase"] == "paused" and promoted["replaced"] == len(receivers),
            "unexpected publication",
        )
        rejected = self.run(
            self.primary,
            self.launch,
            "--operator",
            "migration",
            "rollback",
            *self.consent,
            fail=True,
        )
        require(b"migration.authority_exists" in rejected, "rollback after publication")
        self.check_stale()
        actor = {
            "AOS_SEAT": self.lane["AOS_AGENT"],
            "AOS_EXECUTION": self.lane["AOS_EXECUTION"],
        }
        result = self.run(
            self.primary,
            self.launch,
            "call",
            "inbox.list",
            "{}",
            actor=actor,
            fail=True,
        )
        require(b"stale_execution" in result, "old execution still active")
        actor["AOS_EXECUTION"] = "new-lane"
        mail = json.loads(
            self.run(self.primary, self.launch, "call", "inbox.list", "{}", actor=actor)
        )
        require(len(mail["data"]["items"]) == 1, "missing pending message")
        exported = json.loads(
            self.run(
                self.primary,
                self.launch,
                "--operator",
                "state",
                "export",
                "--limit",
                "100",
            )
        )
        current = {row["key"]: row["value"] for row in exported["resources"]}
        require(
            current["control/fleet"]["active"]
            and current["control/pr/7/merge"]["active"],
            "missing controls",
        )
        require(current["migration/source"]["activation"] == "paused", "wrong phase")
        require(
            current.get("retired-id/old-designer")
            and "seat/old-designer" not in current
            and all(
                not current["execution/" + key]["active"]
                for key in ("retired-run", "prior-run")
            ),
            "old receiver regained authority",
        )
        print(
            "PASS compact restart, ended executions and retired routes fenced, resolved journals archived"
        )
        owner = self.owner["AOS_AGENT"]
        require(
            current["assignment/" + owner]["prs"] == [7]
            and current["reservation/pr/7"]["owner"] == owner
            and current["reservation/issue/42"]["owner"] == owner,
            "assignment changed",
        )
        require(
            not any(
                k.startswith(("landing/", "review/", "classification/"))
                for k in current
            ),
            "old approval or landing transferred",
        )
        require(
            current["inbox-to/" + owner + "/recheck-7"]
            == {"execution": "new-owner", "state": "pending", "priority": "normal"},
            "missing recheck for new owner",
        )
        # Propagate tracked deletions and the complete pair as a real upgrade PR would.
        from aos.distribution.release import candidate_for, release

        self.run(
            self.primary,
            "git",
            "add",
            "-A",
            "--",
            ".agents/skills",
            OLD_LAUNCH,
            OLD_HOME + "/config/pr-skills.lock",
            self.launch,
            self.home + "/runtime",
            self.home + "/runtime.lock",
            self.home + "/runtime.sha256",
            self.home + "/config/pr-skills.lock",
            self.home + "/" + package.ADAPTER,
        )
        self.run(
            self.primary,
            "git",
            "-c",
            "user.name=Test",
            "-c",
            "user.email=test@example.invalid",
            "commit",
            "-qm",
            "Paired upgrade",
        )
        revision = self.run(self.primary, "git", "rev-parse", "HEAD").decode().strip()
        self.run(self.stale, "git", "checkout", "-qd", revision)
        require(
            release(self.stale).id == candidate_for(self.candidate, self.stale).id,
            "linked distribution mismatch",
        )
        linked = json.loads(
            self.run(self.stale, self.launch, "call", "inbox.list", "{}", actor=actor)
        )
        require(linked["data"] == mail["data"], "inconsistent shared mail")
        task = json.loads(
            self.run(
                self.stale,
                self.launch,
                "call",
                "inbox.read",
                json.dumps({"message": "recheck-7"}),
                actor={"AOS_SEAT": owner, "AOS_EXECUTION": "new-owner"},
            )
        )
        require(
            task["data"]["subject"] == "landing.recheck"
            and "a" * 40 in task["data"]["body"],
            "queue evidence missing",
        )
        print(
            "PASS original assignment retained, offer and approval invalidated, re-review delivered to fresh linked owner"
        )
        print(
            "PASS interrupted promotion, exact retry, old executions fenced, paused seats and pending mail preserved"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--upstream",
        type=Path,
        default=SOURCE,
        help="Local pr-skills Git checkout with v0.8.5",
    )
    args = parser.parse_args()
    sys.path.insert(0, str(SOURCE))
    for old_aos in (True, False):
        with TemporaryDirectory() as temp:
            trial = Trial(Path(temp), old_aos=old_aos)
            trial.setup(args.upstream.resolve())
            trial.exercise()


if __name__ == "__main__":
    main()
