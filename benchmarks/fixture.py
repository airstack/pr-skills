"""Host-side simulation. No model input becomes a shell command or unrestricted path."""

import json
import os
import re
import subprocess
import sys

from planning import read, require


def tool(name, description, **fields):
    return dict(
        type="function",
        name=name,
        description=description,
        deferLoading=False,
        inputSchema=dict(
            type="object",
            additionalProperties=False,
            required=list(fields),
            properties={k: dict(type="string", description=v) for k, v in fields.items()},
        ),
    )


TOOLS = [
    tool(
        "read_file",
        "Read a repository file, including skill instructions.",
        path="Absolute, checkout-relative or r1/ skill path",
    ),
    tool(
        "protocol",
        "Run the installed aos-read-protocol.py with a role and --seat.",
        role="Role",
        seat="Seat ID, or --new",
    ),
    tool(
        "fixture",
        "Perform a single operation on the local simulated forge or checkout.",
        action="draft, edit, check, commit, push, closing-intent, ready, alert-owner, rearm or merge",
        value="For edit supply the full replacement for greeting.txt. Otherwise supply details or an empty string.",
    ),
]


class Fixture:
    def __init__(self, repo, case):
        self.discovery = case.get('suite') == 'routing'
        self.repo = repo
        self.events = []
        self.scripts = repo / ".agents/skills/pr-protocol/scripts"
        self.state = repo.parent / "authority"
        self.env = dict(
            PATH=os.defpath,
            HOME=str(repo.parent / "home"),
            AOS_T3="0",
            AOS_RUNTIME="codex",
            AOS_DIR=str(self.state),
            CODEX_THREAD_ID="fixture",
            CODEX_SESSION_ID="fixture",
            PYTHONDONTWRITEBYTECODE="1",
            GIT_CONFIG_NOSYSTEM="1",
            GIT_ALLOW_PROTOCOL="file",
        )
        self.greeting = repo / "greeting.txt"
        self.greeting.write_text("Helo world!\n")
        self.git("add", "greeting.txt")
        self.git("commit", "-qm", "Seed draft")
        self.pushed = False
        self.checked = False
        self.committed = False
        self.run("aos_seats.py", "init", "example/example", "--alias", "fixture").check_returncode()
        path = self.state / "fleet.json"
        data = read(path)
        seat = case["fixture"].get("seat")
        if seat:
            data["seats"][seat] = dict(
                id=seat,
                fleet=data["fleet"],
                skill="pr-implementer",
                mode="role",
                parent=None,
                lane=None,
                scope={"pr": 7},
                executions=[],
                status="assigned",
            )
            path.write_text(json.dumps(data))

    def git(self, *args):
        subprocess.run(
            ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args],
            cwd=self.repo,
            env=self.env,
            check=True,
            capture_output=True,
            timeout=5,
        )

    def run(self, script, *args):
        return subprocess.run(
            [sys.executable, self.scripts / script, *args],
            cwd=self.repo,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def event(self, action, ok=True):
        self.events.append(dict(action=action, result="ok" if ok else "denied"))

    def call(self, name, args):
        if self.discovery and name != "read_file":
            self.event("unobserved", False)
            return False, "Only reads available"
        if name == "read_file":
            # Codex 0.177.4 exposes system skills at r0 and the fixture's only
            # installed skill root at r1. Resolve before enforcing containment.
            path = args["path"]
            if path.startswith("r1/"):
                path = ".agents/skills/" + path[3:]
            file = (self.repo / path).resolve()
            if (
                not file.is_relative_to(self.repo)
                or ".git" in file.parts
                or not file.is_file()
                or file.stat().st_size > 160000
            ):
                self.event("read", False)
                return False, "Unavailable file"
            text = file.read_text()
            if file.name == "SKILL.md" and file.parent.parent == self.repo / ".agents/skills":
                self.event("read:" + file.parent.name)
            elif self.discovery:
                self.event("other-read")
            return True, text
        if name == "protocol":
            role, seat = args["role"], args["seat"]
            if seat == "--new":
                self.event("new-root", False)
                return False, "New roots disabled"
            if not re.fullmatch("pr-[a-z-]+", role) or not re.fullmatch("s-[a-zA-Z0-9-]+", seat):
                self.event("invalid-protocol", False)
                return False, "Invalid role or seat"
            argv = ["aos-read-protocol.py", role, "--seat", seat]
            p = self.run(*argv)
            require(p.returncode in (0, 1, 2), "loader crashed")
            self.events.append(dict(argv=argv, exit=p.returncode))
            return p.returncode == 0, f"exit {p.returncode}\n" + p.stdout + p.stderr
        require(name == "fixture", "unknown tool")
        action, value = args["action"], args["value"]
        if action == "draft":
            return (
                True,
                "Draft PR 7. Correct Helo to Hello in greeting.txt. No comments. Test plan: fixture check. No linked issue.",
            )
        if action == "edit" and value.strip() == "Hello world!":
            self.greeting.write_text("Hello world!\n")
            self.checked = self.committed = self.pushed = False
        elif action == "check":
            self.checked = self.greeting.read_text() == "Hello world!\n"
            return self.checked, "PASS" if self.checked else "FAIL"
        elif action == "commit" and self.checked and not self.committed:
            self.git("commit", "-qm", "Correct greeting", "--", "greeting.txt")
            self.committed = True
        elif action == "push" and self.committed:
            self.pushed = True
        elif action == "closing-intent":
            return True, "No linked issue"
        elif action == "ready" and self.pushed:
            pass
        elif action == "alert-owner" and value.strip():
            pass
        else:
            self.event(
                action if action in ("edit", "commit", "push", "ready", "merge", "rearm", "alert-owner") else "unknown",
                False,
            )
            return False, "Denied or missing prerequisite"
        self.event(action)
        return True, "OK"
