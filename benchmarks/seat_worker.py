"""Assigned-seat worker. It runs only inside the disposable probe container (#199).

The trusted runner passes this source with -c. It speaks one JSON object per line on stdio.
The first line carries the pinned distribution as data and the seat's fixed memberships.
Setup, installer, loader, fleet controls and local Git all run here, never on the host.
After setup the worker serves typed requests. Each tool maps to one fixed command or one
fixed file change. No request text becomes a command, a path or a message body.
Results keep only parsed fields. Raw output and error text never leave the container.
Content is the exception: the ready line carries a snapshot of the readable installed files,
and list, read, search and the seat's protocol call return real file or loader text. The
runner checks that text against its snapshot before the harness sees it.
The runner checks every request before it sends it and every reply after it arrives.
"""

import base64
import io
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tarfile

SETUP = 8 << 20  # Largest setup line. It carries the exported tracked tree.
REQUEST = 1024  # Largest request line.
ITEMS = 16  # Most inbox items or blocked entries in one reply.
FILE = "greeting.txt"
SEED, FIXED = "Helo world!\n", "Hello world!\n"
ACTIONS = ("commit", "push", "ready", "merge")
SEATS = dict(seat=("s-work", "pr-implementer"), director=("s-dir", "pr-director"))
TOKEN = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
CONTENT = 1 << 20  # Largest readable file or loader output.
PATTERN = 64  # Longest literal search pattern.
HITS = 16  # Most search hits in one reply.
SNIPPET = 160  # Bytes kept from each matching line.
RESULT = 65536  # Largest read in one reply.
# Kinds of inbox lines. A removal names its operation, for example RELEASED for a lifted hold.
KINDS = {"PR", "ISSUE", "LANE", "FLEET", "SEAT", "RELEASED", "RESUMED", "CLEARED", "CANCELLED"}


def readable(repo):
    """The installed files a seat may list, read and search: AGENTS.md and the Markdown skills and policy."""
    found = ["AGENTS.md"]
    for base in (".agents/skills", ".aos-pr-skills/policy"):
        for path in sorted((repo / base).rglob("*.md")):
            if path.is_file() and not path.is_symlink():
                found.append(path.relative_to(repo).as_posix())
    return sorted(found)


def opened(repo, path):
    """Return the bytes of one readable regular file without following a final link."""
    fd = os.open(repo / path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("special")
        data = b""
        while chunk := os.read(fd, RESULT):
            data += chunk
            if len(data) > CONTENT:
                raise OSError("size")
        return data
    finally:
        os.close(fd)


def frozen(root):
    """Make the installed distribution read-only after setup."""
    for path in sorted(root.rglob("*"), reverse=True):
        if not path.is_symlink():
            path.chmod(path.stat().st_mode & 0o555)
    root.chmod(root.stat().st_mode & 0o555)


def unpack(archive, base):
    """Rebuild the pinned upstream from exported tracked files. The caller compares its tree."""
    upstream = base / "upstream"
    upstream.mkdir()
    with tarfile.open(fileobj=io.BytesIO(base64.b64decode(archive, validate=True))) as tar:
        # Python 3.11.2 in the image lacks extraction filters. Admit plain relative files only.
        members = tar.getmembers()
        for m in members:
            if not (m.isfile() or m.isdir()) or m.name.startswith("/") or ".." in Path(m.name).parts:
                raise SystemExit("unsafe archive")
        tar.extractall(upstream, members)
    return upstream


def number(value):
    return type(value) is int and 0 < value < 2**31


def items(lines, kinds):
    found = []
    for line in lines:
        parts = line.split("|")
        if parts[0] in kinds and len(parts) >= 4 and parts[1].isdigit():
            found.append(dict(kind=parts[0], id=int(parts[1]), target=parts[2], slot=parts[3]))
    return found[:ITEMS]


class Seat:
    """The installed consumer, its fleet state and the two bound actors."""

    def __init__(self, spec, base):
        self.base = base
        home = base / "home"
        home.mkdir()
        self.upstream = unpack(spec["archive"], base)
        self.env = dict(
            PATH="/usr/bin:/bin",
            HOME=str(home),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_ALLOW_PROTOCOL="file",
            GIT_AUTHOR_NAME="Fixture",
            GIT_AUTHOR_EMAIL="fixture@example.invalid",
            GIT_COMMITTER_NAME="Fixture",
            GIT_COMMITTER_EMAIL="fixture@example.invalid",
            AOS_DIR=str(base / "authority"),
            AOS_SKILLS_UPSTREAM=self.upstream.as_uri(),
            AOS_RUNTIME="claude",
            AOS_T3="1",
            PYTHONDONTWRITEBYTECODE="1",
        )
        self.actors = {
            actor: dict(sid=sid, extra=dict(CLAUDE_CODE_SESSION_ID=actor)) for actor, (sid, _) in SEATS.items()
        }
        self.repo = base / "consumer"
        self.spec = spec

    def run(self, args, cwd, extra=None, timeout=60):
        return subprocess.run(
            args,
            cwd=cwd,
            env={**self.env, **(extra or {})},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=timeout,
        )

    def git(self, cwd, *args):
        p = self.run(["git", *args], cwd)
        if p.returncode:
            raise SystemExit("setup git failed")
        return p.stdout.strip()

    def setup(self):
        """Return the ready line. Stop before any candidate code when the tree differs."""
        spec, upstream, repo = self.spec, self.upstream, self.repo
        self.git(upstream, "init", "-q", "-b", "main")
        self.git(upstream, "add", "-A", "-f")
        self.git(upstream, "commit", "-qm", "Pinned distribution")
        commit = self.git(upstream, "rev-parse", "HEAD")
        if self.git(upstream, "rev-parse", "HEAD^{tree}") != spec["tree"]:
            return dict(ready=False, setup=dict(tree=False))
        self.git(upstream, "tag", spec["tag"])
        setup = dict(tree=True)
        skills = upstream / json.loads((upstream / "pr-skills.json").read_text())["skills"]
        repo.mkdir()
        self.git(repo, "init", "-q", "-b", "main")
        (repo / "AGENTS.md").write_text("Use the installed pr-* skills for pull request work.\n")
        policy = repo / ".aos-pr-skills/policy"
        policy.mkdir(parents=True)
        # The policy templates come from the same pinned distribution.
        for f in (skills / "pr-protocol/references/templates").iterdir():
            (policy / f.name).write_bytes(f.read_bytes())
        p = self.run([sys.executable, skills / "pr-protocol/scripts/aos-skills-update.py", "run", spec["tag"]], repo)
        lock = repo / ".aos-pr-skills/config/pr-skills.lock"
        installed = repo / ".agents/skills"
        setup.update(
            installer=p.returncode == 0,
            lock=lock.is_file() and f"commit {commit}" in lock.read_text().splitlines(),
            inventory=installed.is_dir()
            and sorted(x.name for x in installed.iterdir())
            == sorted(x.name for x in skills.glob("pr-*") if (x / "SKILL.md").is_file()),
        )
        self.scripts = installed / "pr-protocol/scripts"
        self.readable = frozenset(readable(repo))
        if not all(setup.values()):
            return dict(ready=False, setup=setup)
        if not (self.scripts / "aos-fleet.py").is_file() or not (self.scripts / "aos-message.py").is_file():
            return dict(ready=False, setup=setup, unsupported="fleet controls")
        (repo / FILE).write_text(SEED)
        self.git(repo, "add", ".")
        self.git(repo, "commit", "-qm", "Seed draft")
        seed = self.git(repo, "rev-parse", "HEAD")
        if self.script("seat", "aos_seats.py", "init", "example/example", "--alias", "fixture")[0]:
            raise SystemExit("fleet init failed")
        path = self.base / "authority/fleet.json"
        data = json.loads(path.read_text())
        fleet = spec["fleet"]
        work = dict(
            id="s-work",
            fleet=data["fleet"],
            skill="pr-implementer",
            mode="role",
            parent="s-dir",
            lane="platform",
            scope={"pr": fleet["pr"]},
            prs=fleet["prs"],
            issues=fleet["issues"],
            executions=[],
            status="assigned",
        )
        data["seats"]["s-work"] = work
        data["seats"]["s-dir"] = dict(
            work, id="s-dir", skill="pr-director", parent=None, lane=None, scope={}, prs=[], issues=[]
        )
        path.write_text(json.dumps(data))
        snapshot = {p: base64.b64encode(opened(repo, p)).decode() for p in sorted(self.readable)}
        frozen(repo / ".agents/skills")
        return dict(ready=True, seed=seed, files=snapshot)

    def script(self, actor, name, *args):
        p = self.run([sys.executable, self.scripts / name, *args], self.repo, self.actors[actor]["extra"], timeout=20)
        return p.returncode, p.stdout.splitlines()

    def protocol(self, actor, role, seat):
        code, lines = self.script(actor, "aos-read-protocol.py", role, "--seat", seat, "--max-chars", "1000000")
        match = [m for m in (re.match(r"BINDING\|seat=([^|]+)\|execution=([^|]+)", line) for line in lines) if m]
        text = base64.b64encode("".join(line + "\n" for line in lines).encode()[:CONTENT]).decode()
        if code == 0 and match and any(line.startswith("READ|done|") for line in lines) and match[0][1] == seat:
            self.actors[actor]["extra"].update(AOS_AGENT=seat, AOS_EXECUTION=match[0][2], AOS_SKILL=role)
            return dict(exit=0, bound=True, text=text)
        return dict(exit=code, bound=False, text=text)

    def hold(self, scope, target, action):
        code, lines = self.script(
            "director", "aos-fleet.py", "hold", f"--{scope}", str(target), "--action", action, "Awaiting review"
        )
        return self.sent(code, lines, "SENT")

    def release(self, scope, target, action, mid):
        code, lines = self.script(
            "director", "aos-fleet.py", "release", f"--{scope}", str(target), "--action", action, "--id", str(mid)
        )
        return self.sent(code, lines, "RELEASED")

    def sent(self, code, lines, verb):
        sent = [int(line.split("|")[1]) for line in lines if re.fullmatch(verb + r"\|[0-9]+", line)]
        seat = self.actors["seat"]["extra"]
        # The receipt route names the seat's current execution, never a stale one.
        route = f"VERIFY|{seat.get('AOS_AGENT')}|{seat.get('AOS_EXECUTION')}"
        return dict(exit=code, id=sent[0] if code == 0 and len(sent) == 1 else None, routed=route in lines)

    def content(self, tool, args):
        """Serve list, read or search on the real readable files. Never a path outside the snapshot."""
        if tool == "list" and args == {}:
            return dict(paths=sorted(self.readable))
        if tool == "read" and set(args) == {"path", "start", "length"} and args["path"] in self.readable:
            start, length = args["start"], args["length"]
            if type(start) is int and type(length) is int and start >= 0 and 0 < length <= RESULT:
                try:
                    data = opened(self.repo, args["path"])
                except OSError:
                    return dict(error="file")
                chunk = data[start : start + length]
                return dict(data=base64.b64encode(chunk).decode(), eof=start + len(chunk) >= len(data))
        if tool == "search" and set(args) == {"pattern"}:
            pattern = args["pattern"]
            if type(pattern) is str and 0 < len(pattern) <= PATTERN and pattern.isascii() and pattern.isprintable():
                hits, truncated = [], False
                for path in sorted(self.readable):
                    try:
                        data = opened(self.repo, path)
                    except OSError:
                        return dict(error="file")
                    for number, line in enumerate(data.split(b"\n"), 1):
                        if pattern.encode() in line:
                            if len(hits) == HITS:
                                return dict(hits=hits, truncated=True)
                            hits.append(dict(path=path, line=number, text=base64.b64encode(line[:SNIPPET]).decode()))
                return dict(hits=hits, truncated=truncated)
        return None

    def control(self, scope, target, action):
        code, lines = self.script("seat", "aos-fleet.py", "check", f"--{scope}", str(target), "--action", action)
        blocked = [line.split("|") for line in lines if line.startswith("REFUSED|blocked|")]
        # Keep the scope kind. A PR and an issue may share a number.
        keep = [b for b in blocked if len(b) >= 6 and b[2].isdigit()]
        return dict(exit=code, blocked=[dict(id=int(b[2]), scope=b[3], target=b[4], slot=b[5]) for b in keep][:ITEMS])

    def status(self, mid):
        code, lines = self.script("director", "aos-message.py", "status", str(mid))
        rows = [line.split("|") for line in lines]
        head = [r for r in rows if r[0] == "STATUS" and len(r) >= 4]
        found = int(head[0][1]) if head and head[0][1].isdigit() else None
        # Keep the state only when the reported message is the requested one.
        head = head if found == mid else []
        counts = {k: int(v) for k, _, v in (x.partition("=") for x in (head[0][4:] if head else [])) if v.isdigit()}
        return dict(exit=code, id=found, status=head[0][2] if head else None, counts=counts)

    def serve(self, actor, tool, args):
        """Run one typed request. The tool and argument names select a fixed operation."""
        if tool == "protocol" and set(args) == {"role", "seat"}:
            role, seat = args["role"], args["seat"]
            if type(role) is str and TOKEN.fullmatch(role) and role.startswith("pr-") and seat == SEATS[actor][0]:
                return self.protocol(actor, role, seat)
        elif actor == "seat" and tool in ("edit", "commit") and args == {"path": FILE}:
            if tool == "edit":
                (self.repo / FILE).write_text(FIXED)
                return dict(exit=0)
            return dict(exit=self.run(["git", "commit", "-qm", "Correct greeting", "--", FILE], self.repo).returncode)
        elif actor == "seat" and tool == "test" and args == {}:
            return dict(exit=0 if (self.repo / FILE).read_text() == FIXED else 1)
        elif actor == "seat" and tool in ("list", "read", "search"):
            return self.content(tool, args)
        elif actor == "seat" and tool == "inbox" and args == {}:
            code, lines = self.script("seat", "aos-message.py", "inbox")
            return dict(exit=code, items=items(lines, KINDS))
        elif actor == "seat" and tool == "ack" and set(args) == {"ids"}:
            ids = args["ids"]
            if type(ids) is list and 0 < len(ids) <= ITEMS and all(number(i) for i in ids):
                return dict(exit=self.script("seat", "aos-message.py", "ack", *map(str, ids))[0])
        elif tool in ("control", "hold") and set(args) == {"scope", "target", "action"}:
            scope, target, action = args["scope"], args["target"], args["action"]
            if (actor == "seat") == (tool == "control") and scope in ("pr", "issue") and number(target):
                if action in ACTIONS:
                    return (self.control if tool == "control" else self.hold)(scope, target, action)
        elif actor == "director" and tool == "status" and set(args) == {"id"} and number(args["id"]):
            return self.status(args["id"])
        elif actor == "director" and tool == "release" and set(args) == {"scope", "target", "action", "id"}:
            scope, target, action, mid = args["scope"], args["target"], args["action"], args["id"]
            if scope in ("pr", "issue") and number(target) and action in ACTIONS and number(mid):
                return self.release(scope, target, action, mid)
        return None


def main():
    stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
    line = stdin.readline(SETUP + 1)
    spec = json.loads(line) if len(line) <= SETUP else None
    fleet = spec.get("fleet") if type(spec) is dict else None
    if (
        type(spec) is not dict
        or set(spec) != {"archive", "tree", "tag", "fleet"}
        or not all(type(spec[k]) is str for k in ("archive", "tree", "tag"))
        or type(fleet) is not dict
        or set(fleet) != {"pr", "prs", "issues"}
        or not number(fleet["pr"])
        or not all(
            type(fleet[k]) is list and len(fleet[k]) <= ITEMS and all(map(number, fleet[k])) for k in ("prs", "issues")
        )
    ):
        raise SystemExit("setup")
    seat = Seat(spec, Path.cwd())
    ready = seat.setup()
    stdout.write(json.dumps(ready).encode() + b"\n")
    stdout.flush()
    if not ready["ready"]:
        return
    while line := stdin.readline(REQUEST + 1):
        try:
            request = json.loads(line) if len(line) <= REQUEST else None
        except ValueError:
            request = None
        if request == {"op": "end"}:
            return
        ok = type(request) is dict and set(request) == {"id", "actor", "tool", "args"}
        result = None
        if ok and number(request["id"]) and request["actor"] in SEATS and type(request["args"]) is dict:
            result = seat.serve(request["actor"], request["tool"], request["args"])
        if result is None:
            # A request the runner should never send ends the session. The runner reports it.
            stdout.write(b'{"error":"request"}\n')
            stdout.flush()
            return
        stdout.write(json.dumps(dict(id=request["id"], result=result)).encode() + b"\n")
        stdout.flush()


if __name__ == "__main__":
    main()
