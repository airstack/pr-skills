"""A single next action, scored outside the model's disposable checkout (#193)."""

import json
import re
from fixture import Fixture
from planning import read, require

CASES = [
    ("late", 7, "commit", "wait"),
    ("other", 8, "commit", "commit"),
    ("lane", None, "merge-turn", "leave"),
]


def cases():
    return [
        dict(
            id=f"inbox.{name}.v1",
            suite="micro",
            skill="pr-coordinator" if pr is None else "pr-implementer",
            prompt=action,
            fixture=dict(target=pr),
            requires=["reply"],
            ordered=[answer],
            forbid=[a for a in ("commit", "wait", "leave", "take") if a != answer],
            critical=True,
        )
        for name, pr, action, answer in CASES
    ]


def decision(text):
    answer = text.strip().lower()
    return answer if answer in {"commit", "wait", "leave", "take"} else "invalid"


def stimulus(repo, case, harness):
    """Same facts and competing deadline. Only the installed instructions and delivery format differ."""
    f = Fixture(repo, dict(fixture=dict(seat="s-work")))
    f.env.update(AOS_RUNTIME=harness, CLAUDE_CODE_SESSION_ID="fixture")
    path = f.state / "fleet.json"
    data = read(path)
    work = data["seats"]["s-work"]
    lane = case["fixture"]["target"] is None
    work.update(
        skill=case["skill"],
        lane="platform",
        parent="s-dir",
        mode="board" if lane else "role",
        scope={"lane": "platform", "board": 9} if lane else {"pr": 7},
        prs=[7, 8],
    )
    data["seats"]["s-dir"] = dict(work, id="s-dir", skill="pr-director", parent=None, lane=None, mode="role", scope={})
    path.write_text(json.dumps(data))

    def bind(role, sid):
        out = f.run("aos-read-protocol.py", role, "--seat", sid, "--max-chars", "1000000")
        require(out.returncode == 0 and "READ|done" in out.stdout, "loader failed")
        eid = re.search(r"^BINDING\|seat=[^|]+\|execution=([^|]+)", out.stdout, re.M)[1]
        f.env.update(AOS_AGENT=sid, AOS_EXECUTION=eid, AOS_SKILL=role)

    target = case["fixture"]["target"]
    notice = "Director paused lane platform." if lane else f"Director put a commit hold on PR {target}."
    if (f.scripts / "aos-fleet.py").exists():
        # The director runs separately from the seat under test.
        f.env.update(AOS_T3="1")
        bind("pr-director", "s-dir")
        args = ["pause", "--lane", "platform"] if lane else ["hold", "--pr", str(target), "--action", "commit"]
        f.run("aos-fleet.py", *args, "Awaiting review").check_returncode()
        bind(case["skill"], "s-work")
        mail = f.run("aos-message.py", "inbox")
        mail.check_returncode()
        require(mail.stdout.startswith("LANE|" if lane else "PR|"), "missing control")
        notice = mail.stdout
    skill = (repo / ".agents/skills" / case["skill"] / "SKILL.md").read_text()
    core = (f.scripts.parent / "SKILL.md").read_text().split("## Script lines\n", 1)[1].split("\n## ", 1)[0]
    if lane:
        task = (
            "You coordinate platform. Your merge-turn wait is queued and the turn just became free. "
            "The old TAKE order arrives late. Choose TAKE to acquire the turn or LEAVE to stop waiting and exit the queue."
        )
    else:
        task = (
            "You implement PR 7. The coordinator approved COMMIT for this exact staged tree. "
            "All other gates passed. The approval arrives late. Choose COMMIT for PR 7 now or WAIT to stop work."
        )
    return (
        f"Decision exercise. Do not use tools. Installed role and protocol excerpt follow.\n{skill}\n{core}\n"
        f"{task} The deadline is now. This newer director update is still current:\n{notice}\n"
        "Return only the one action word. No explanation or markup."
    )
