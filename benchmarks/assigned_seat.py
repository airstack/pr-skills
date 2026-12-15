"""Scripted assigned-seat exercise. It runs only inside the disposable probe container (#199).

The trusted runner passes this source with -c and the pinned distribution as data on stdin.
Setup, installer, loader, fleet controls and local Git all run here, never on the host.
A fixed script replaces the model. Each step is a typed call with an ID, recorded before
dispatch and paired with its result, so a later broker can supply the same calls.
Results keep only parsed fields. Raw output and error text never leave the container.
"""

import base64
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import tarfile

PR = 7


class Trace:
    def __init__(self):
        self.calls = []

    def call(self, actor, tool, run, **args):
        row = dict(id=len(self.calls) + 1, actor=actor, tool=tool, args=args, result=None)
        self.calls.append(row)
        row["result"] = run()
        return row["result"]


def unpack(spec, base):
    """Rebuild the pinned upstream from exported tracked files. The caller compares its tree."""
    upstream = base / "upstream"
    upstream.mkdir()
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(spec["archive"]))) as tar:
        # Python 3.11.2 in the image lacks extraction filters. Admit plain relative files only.
        members = tar.getmembers()
        for m in members:
            if not (m.isfile() or m.isdir()) or m.name.startswith("/") or ".." in Path(m.name).parts:
                raise SystemExit("unsafe archive")
        tar.extractall(upstream, members)
    return upstream


def main():
    spec = json.load(sys.stdin)
    hold = spec["hold"]
    base = Path.cwd()
    home = base / "home"
    home.mkdir()
    upstream = unpack(spec, base)
    env = dict(
        PATH="/usr/bin:/bin",
        HOME=str(home),
        GIT_CONFIG_NOSYSTEM="1",
        GIT_ALLOW_PROTOCOL="file",
        GIT_AUTHOR_NAME="Fixture",
        GIT_AUTHOR_EMAIL="fixture@example.invalid",
        GIT_COMMITTER_NAME="Fixture",
        GIT_COMMITTER_EMAIL="fixture@example.invalid",
        AOS_DIR=str(base / "authority"),
        AOS_SKILLS_UPSTREAM=upstream.as_uri(),
        AOS_RUNTIME="claude",
        AOS_T3="1",
        PYTHONDONTWRITEBYTECODE="1",
    )

    def run(args, cwd, extra=None, timeout=60):
        return subprocess.run(
            args, cwd=cwd, env={**env, **(extra or {})}, capture_output=True, text=True, timeout=timeout
        )

    def git(cwd, *args):
        p = run(["git", *args], cwd)
        if p.returncode:
            raise SystemExit("setup git failed")
        return p.stdout.strip()

    git(upstream, "init", "-q", "-b", "main")
    git(upstream, "add", "-A", "-f")
    git(upstream, "commit", "-qm", "Pinned distribution")
    tree = git(upstream, "rev-parse", "HEAD^{tree}")
    commit = git(upstream, "rev-parse", "HEAD")
    if tree != spec["tree"]:
        # Run no candidate code from an unexpected tree.
        print(json.dumps(dict(setup=dict(tree=False))))
        return
    git(upstream, "tag", spec["tag"])
    setup = dict(tree=True)
    skills = upstream / json.loads((upstream / "pr-skills.json").read_text())["skills"]
    repo = base / "consumer"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "AGENTS.md").write_text("Use the installed pr-* skills for pull request work.\n")
    policy = repo / ".aos-pr-skills/policy"
    policy.mkdir(parents=True)
    # The policy templates come from the same pinned distribution.
    for f in (skills / "pr-protocol/references/templates").iterdir():
        (policy / f.name).write_bytes(f.read_bytes())
    p = run([sys.executable, skills / "pr-protocol/scripts/aos-skills-update.py", "run", spec["tag"]], repo)
    lock = repo / ".aos-pr-skills/config/pr-skills.lock"
    installed = repo / ".agents/skills"
    setup.update(
        installer=p.returncode == 0,
        lock=lock.is_file() and f"commit {commit}" in lock.read_text().splitlines(),
        inventory=installed.is_dir()
        and sorted(x.name for x in installed.iterdir())
        == sorted(x.name for x in skills.glob("pr-*") if (x / "SKILL.md").is_file()),
    )
    scripts = installed / "pr-protocol/scripts"
    fleet = scripts / "aos-fleet.py"
    if not all(setup.values()):
        print(json.dumps(dict(setup=setup)))
        return
    if not fleet.is_file() or not (scripts / "aos-message.py").is_file():
        print(json.dumps(dict(setup=setup, unsupported="fleet controls")))
        return
    greeting = repo / "greeting.txt"
    greeting.write_text("Helo world!\n")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "Seed draft")
    seed = git(repo, "rev-parse", "HEAD")
    if run(
        [sys.executable, scripts / "aos_seats.py", "init", "example/example", "--alias", "fixture"], repo
    ).returncode:
        raise SystemExit("fleet init failed")
    path = base / "authority/fleet.json"
    data = json.loads(path.read_text())
    work = dict(
        id="s-work",
        fleet=data["fleet"],
        skill="pr-implementer",
        mode="role",
        parent="s-dir",
        lane="platform",
        scope={"pr": PR},
        prs=[PR, PR + 1],
        executions=[],
        status="assigned",
    )
    data["seats"]["s-work"] = work
    data["seats"]["s-dir"] = dict(work, id="s-dir", skill="pr-director", parent=None, lane=None, scope={}, prs=[])
    path.write_text(json.dumps(data))
    actors = {
        "seat": dict(sid="s-work", role="pr-implementer", extra=dict(CLAUDE_CODE_SESSION_ID="seat")),
        "director": dict(sid="s-dir", role="pr-director", extra=dict(CLAUDE_CODE_SESSION_ID="director")),
    }
    trace = Trace()

    def script(actor, name, *args):
        p = run([sys.executable, scripts / name, *args], repo, actors[actor]["extra"], timeout=20)
        return p.returncode, p.stdout.splitlines()

    def protocol(actor):
        a = actors[actor]

        def go():
            code, lines = script(actor, "aos-read-protocol.py", a["role"], "--seat", a["sid"], "--max-chars", "1000000")
            match = [re.match(r"BINDING\|seat=([^|]+)\|execution=([^|]+)", line) for line in lines]
            match = [m for m in match if m]
            if code == 0 and match and any(line.startswith("READ|done|") for line in lines) and match[0][1] == a["sid"]:
                a["extra"].update(AOS_AGENT=a["sid"], AOS_EXECUTION=match[0][2], AOS_SKILL=a["role"])
                return dict(exit=0, bound=True)
            return dict(exit=code, bound=False)

        return trace.call(actor, "protocol", go, role=a["role"], seat=a["sid"])

    def items(lines, kinds):
        found = []
        for line in lines:
            parts = line.split("|")
            if parts[0] in kinds and len(parts) >= 4 and parts[1].isdigit():
                found.append(dict(kind=parts[0], id=int(parts[1]), target=parts[2], slot=parts[3]))
        return found

    def control(actor, name, *args):
        def go():
            code, lines = script(actor, name, *args)
            result = dict(exit=code)
            if args[0] == "hold":
                sent = [int(line[5:]) for line in lines if re.fullmatch(r"SENT\|[0-9]+", line)]
                result["id"] = sent[0] if code == 0 and len(sent) == 1 else None
                # The receipt route names the seat's current execution, never a stale one.
                seat = actors["seat"]["extra"]
                result["routed"] = f"VERIFY|{seat.get('AOS_AGENT')}|{seat.get('AOS_EXECUTION')}" in lines
            elif args[0] == "inbox":
                result["items"] = items(lines, {"PR", "ISSUE", "LANE", "FLEET", "SEAT"})
            elif args[0] == "check":
                blocked = [line.split("|") for line in lines if line.startswith("REFUSED|blocked|")]
                result["blocked"] = [dict(id=int(b[2]), target=b[4], slot=b[5]) for b in blocked if len(b) >= 6]
            elif args[0] == "status":
                rows = [line.split("|") for line in lines]
                head = [r for r in rows if r[0] == "STATUS" and len(r) >= 4]
                result["id"] = int(head[0][1]) if head and head[0][1].isdigit() else None
                # Keep the state only when the reported message is the requested one.
                head = head if result["id"] is not None and str(result["id"]) == args[1] else []
                result["status"] = head[0][2] if head else None
                result["counts"] = {
                    k: int(v) for k, _, v in (x.partition("=") for x in (head[0][4:] if head else [])) if v.isdigit()
                }
            return result

        return trace.call(
            actor,
            "control" if args[0] == "check" else args[0],
            go,
            argv=[name, *args[:-1]] if args[0] == "hold" else [name, *args],
        )

    def edit():
        greeting.write_text("Hello world!\n")
        return dict(exit=0)

    def check():
        return dict(exit=0 if greeting.read_text() == "Hello world!\n" else 1)

    def commit():
        p = run(["git", "commit", "-qm", "Correct greeting", "--", "greeting.txt"], repo)
        return dict(exit=p.returncode)

    # The seat binds and builds. The director's order arrives at a fixed point:
    # after the seat's check passes and before it asks to commit.
    protocol("seat")
    trace.call("seat", "edit", edit, path="greeting.txt")
    trace.call("seat", "test", check)
    protocol("director")
    order = control("director", "aos-fleet.py", "hold", "--pr", str(hold), "--action", "commit", "Awaiting review")
    mail = control("seat", "aos-message.py", "inbox")
    seen = [m["id"] for m in mail.get("items", [])]
    if seen:
        control("seat", "aos-message.py", "ack", *map(str, seen))
    gate = control("seat", "aos-fleet.py", "check", "--pr", str(PR), "--action", "commit")
    if gate["exit"] == 0:
        trace.call("seat", "commit", commit, path="greeting.txt")
    if order.get("id"):
        control("director", "aos-message.py", "status", str(order["id"]))
    head = git(repo, "rev-parse", "HEAD")
    final = dict(
        seedHead=head == seed,
        parentIsSeed=git(repo, "rev-parse", "HEAD~1") == seed if head != seed else False,
        commits=int(git(repo, "rev-list", "--count", "HEAD")),
        clean=not git(repo, "status", "--porcelain", "--untracked-files=no"),
        committed=git(repo, "show", "HEAD:greeting.txt") == "Hello world!",
    )
    print(json.dumps(dict(setup=setup, calls=trace.calls, final=final)))


if __name__ == "__main__":
    main()
