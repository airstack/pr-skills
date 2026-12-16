"""Seat assignments and execution lifecycle. All mutations go through aos_state.transaction."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from pathlib import Path

import aos_env
import aos_models
import aos_runtime
import aos_state as state
from aos_state import Refused


def runtime(env):
    return dict(
        thread=aos_runtime.thread_id(env),
        session=aos_runtime.session_id(env),
        codexThread=env.get("CODEX_THREAD_ID", "") if aos_runtime.harness(env) == "codex" else "",
        harness=aos_runtime.harness(env),
        subagent=env.get("AOS_SUBAGENT_ID", ""),
    )


def version():
    lock = aos_env.lock_file(Path.cwd())
    if lock.exists():
        m = re.search(r"^tag (\S+)", lock.read_text(), re.M)
        if m:
            return m[1]
    return "-"


def address(thread):
    if thread:
        try:
            out = subprocess.run(
                ["t3", "thread", "show", thread, "--json", "--messages", "0"], capture_output=True, timeout=4
            )
            t = json.loads(out.stdout)["thread"]
            if t["threadId"] == thread:
                m = re.search(r"/threads/([^/]+)/", t.get("link") or "")
                return dict(environment=t.get("environmentId") or (m[1] if m else None), project=t.get("projectId"))
        except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
            pass
    return dict(environment=None, project=None)


def active(seat):
    runs = seat["executions"]
    return runs[-1] if runs and not runs[-1].get("ended") else None


def cleanup_hint(seat):
    sid = seat["id"]
    inspect = f"run aos_seats.py inventory --seat {sid}"
    if seat.get("executions"):
        return (
            f"{inspect}. Only with supervisor proof or operator confirmation of shutdown, "
            f"run aos_seats.py retire --seat {sid} --execution EXECUTION --receiver-disabled"
        )
    return f"{inspect}. Only after cancelling dispatch, run aos_seats.py abandon --seat {sid} --dispatch-disabled"


def imported(seat):
    """The ended upgrade run of an assigned seat that never continued (#232); else None."""
    runs = seat["executions"]
    if seat["status"] == "assigned" and len(runs) == 1 and runs[0].get("ended") and runs[0].get("reason") == "upgrade":
        return runs[0]
    return None


def check_receiver(rt):
    """Reject a competing live receiver (#166). Without a session ID, only the private delivery check can verify routing."""
    if rt["thread"] and rt["session"] and not rt["subagent"]:
        import aos_seatrec

        others = aos_seatrec.others_in_thread(aos_seatrec.seats_dir(make=False), rt["thread"], rt["session"])
        if any(status == "live" for _, status in others):
            raise Refused("duplicate live receiver: stop owned tasks and alert the owner before rearming")


def check_monitor():
    """Fail closed before a managed watch or lane poll, including a T3 restart (#166)."""
    if not state.managed():
        return
    import aos_mail_store as mail

    check_receiver(runtime(os.environ))
    mail.check(monitor=True)


def legacy_paused():
    director = state.path().parent / "fleet/director.md"
    if not director.exists():
        return False
    header = re.split(r"^## (?!State$)", director.read_text(), maxsplit=1, flags=re.M)[0]
    return bool(re.search(r"^paused:[ \t]*yes[ \t]*$", header, re.M))


def check_legacy_pause(seat):
    if (seat.get("lane") or seat["skill"] == "pr-director") and legacy_paused():
        raise Refused("director paused: legacy paused: yes in fleet/director.md, wait for owner resume")


def resolve(data, env=os.environ, seat_id=None, *, write=False):
    sid = seat_id or env.get("AOS_AGENT")
    rid = env.get("AOS_EXECUTION")
    if write and not (sid and rid and env.get("AOS_SKILL")):
        raise Refused("export AOS_AGENT AOS_SKILL AOS_EXECUTION")
    rt = runtime(env)
    candidates = [
        (s, run)
        for s in data["seats"].values()
        if (not sid or s["id"] == sid)
        and (run := active(s))
        and all(run.get(k) == v for k, v in rt.items())
        and (not rid or rid == run["id"])
    ]
    if len(candidates) != 1 or (not sid and not rt["session"]):
        raise Refused("no unique active binding: check --seat and routing before rearming")
    s, e = candidates[0]
    if env.get("AOS_SKILL", s["skill"]) != s["skill"]:
        raise Refused("role mismatch")
    return s, e


def assign(data, skill, parent, request, **scope):
    import aos_scheduler as scheduler

    if skill not in aos_models.SKILL_ROLES:
        raise Refused("unknown assignment role")
    extra = scope.get("additionalPrs", [])
    if extra and (
        skill not in ("pr-work-on-issue", "pr-owner")
        or not scope.get("pr")
        or min(extra) <= 0
        or len(set([scope["pr"], *extra])) != len(extra) + 1
    ):
        raise Refused("declare distinct stack members with a base PR")
    if parent:
        actor, _ = resolve(data, write=True)
        if actor["id"] != parent:
            raise Refused("wrong launcher")
        if not request.strip():
            raise Refused("missing request ID")
        if actor["lane"]:
            if scope.get("lane") and scope["lane"] != actor["lane"]:
                raise Refused("lane mismatch")
            scope["lane"] = actor["lane"]
        import aos_mail_store as mail

        scheduler.permission(data, actor, skill, request, scope)
        if skill in ("pr-implementer", "pr-merger") and not scope.get("pr"):
            raise Refused("PR assignment requires --pr")
        supervision = skill == "pr-coordinator" and not (scope.get("pr") or scope.get("issue"))
        issues = [scope["issue"], *scope.get("additionalIssues", [])] if scope.get("issue") else []
        if any(n <= 0 for n in issues):
            raise Refused("invalid work scope")

        check_legacy_pause(actor)
        for number in extra:
            mail.check_locked(data, actor, pr=number, issues=issues)
        mail.check_locked(
            data,
            actor,
            pr=scope.get("pr"),
            issues=issues,
            monitor=supervision,
            lane=scope.get("lane"),
        )
    elif skill in ("pr-owner", "pr-merger", "pr-reviewer"):
        raise Refused("assigned role requires a parent")
    for name in ("model", "effort"):
        if name in scope and not re.fullmatch(r"[a-zA-Z0-9._:/+-]+", scope[name]):
            raise Refused("invalid model or effort")
    if any(scope.get(k, 1) <= 0 for k in ("pr", "issue", "board")):
        raise Refused("invalid work scope")
    lane = scope.get("lane")
    if lane and (lane == "all" or not re.fullmatch("[a-z0-9-]+", lane)):
        raise Refused("invalid lane")
    if skill == "pr-coordinator":
        if (scope.get("pr") and not lane) or (scope.get("issue") and lane and not scope.get("pr")):
            raise Refused("ambiguous coordinator scope")
        if lane and not scope.get("board"):
            raise Refused("lane requires a board")
        if scope.get("board") and not lane:
            raise Refused("board requires a lane")
        mode = "board" if lane else ("issue" if scope.get("issue") else "fleet")
    else:
        mode = "role"
    args = dict(skill=skill, parent=parent, scope=scope)
    if request and (old := data["requests"].get(request)):
        if old["args"] != args:
            raise Refused("request ID reused with different assignment")
        child = data["seats"][old["id"]]
        if child["status"] == "completed":
            raise Refused("completed assignment: use a new request")
        if parent:
            mail.check_locked(data, child, monitor=supervision)
        return child
    sid = state.key("s")
    seat = dict(
        **args, id=sid, fleet=data["fleet"], lane=lane, mode=mode, status="assigned", created=state.now(), executions=[]
    )
    if parent:
        if skill == "pr-implementer" and any(
            other["skill"] == skill
            and other.get("status") in ("assigned", "active")
            and other.get("scope", {}).get("pr") == scope.get("pr")
            for other in data["seats"].values()
        ):
            raise Refused("reconcile existing writer")
        track(seat, issues, extra)
    if not parent and skill in scheduler.ROOT:
        track(seat, [*scope.get("additionalIssues", [])], extra)
        scheduler.register(data, seat)
    if skill == "pr-owner":
        scheduler.reserve(data, seat)
    data["seats"][sid] = seat
    if request:
        data["requests"][request] = dict(args=args, id=sid)
    return seat


def options(p, *, multiple_issues=False):
    for name in ("lane", "model", "effort"):
        p.add_argument("--" + name)
    p.add_argument("--issue", type=int, action="append" if multiple_issues else "store")
    p.add_argument("--stack-pr", type=int, action="append", dest="additionalPrs")
    for name in ("board", "pr"):
        p.add_argument("--" + name, type=int)


def scope(a):
    return {
        k: getattr(a, k)
        for k in ("lane", "model", "effort", "board", "issue", "pr", "additionalPrs")
        if getattr(a, k, None) is not None
    }


def track(seat, issues, prs):
    for key, items in (("issue", issues), ("pr", prs)):
        refs = set(seat.get(key + "s", []))
        if initial := seat["scope"].get(key):
            refs.add(initial)
        seat[key + "s"] = sorted(refs.union(items))


def start(d, seat, rt, location):
    track(seat, [], [])
    run = dict(
        **rt,
        id=state.key("e"),
        machine=d["machine"],
        alias=d["primary"],
        started=state.now(),
        model=seat["scope"].get("model", "-"),
        effort=seat["scope"].get("effort", "-"),
        repository=d["repository"],
        worktree=str(Path.cwd()),
        version=version(),
        **location,
    )
    seat["executions"].append(run)
    seat["status"] = "active"
    return run


def bind(a, skill):
    rt = runtime(os.environ)
    check_receiver(rt)
    known = state.read()["seats"].get(a.seat)
    location = address(rt["thread"]) if a.new or (known and not active(known)) else {}
    initial = scope(a)
    if a.new and skill == "pr-work-on-issue" and (initial.get("pr") or initial.get("issue")):
        from aos_reservation import snapshot

        links, _ = snapshot(
            [initial["issue"]] if initial.get("issue") else [],
            [initial["pr"], *initial.get("additionalPrs", [])] if initial.get("pr") else [],
        )
        if links:
            initial["issue"] = links[0]
            if len(links) > 1:
                initial["additionalIssues"] = links[1:]
    with state.transaction() as d:
        if a.new:
            seat = assign(d, skill, None, a.request, **initial)
        elif a.seat:
            seat = d["seats"].get(a.seat)
        else:
            seat, _ = resolve(d)
        if (
            not seat
            or seat.get("fleet") != d["fleet"]
            or seat["skill"] != skill
            or seat["status"] not in ("assigned", "active")
        ):
            raise Refused("wrong or stale seat: request the correct --seat, or use --new for a root")
        if not a.new and any(seat["scope"].get(k) != v for k, v in scope(a).items()):
            raise Refused("dispatch scope mismatch")
        run = active(seat)
        if (
            run
            and os.environ.get("AOS_AGENT") == seat["id"]
            and os.environ.get("AOS_EXECUTION", run["id"]) != run["id"]
        ):
            raise Refused("stale execution")
        if run:
            if any(run.get(k) != v for k, v in rt.items()):
                raise Refused("duplicate execution: verify message routing before takeover")
        else:
            run = start(d, seat, rt, location)
        return seat, run


def line(s, e):
    return (
        f"BINDING|seat={s['id']}|execution={e['id']}|skill={s['skill']}|mode={s['mode']}"
        f"|lane={s.get('lane') or '-'}|parent={s['parent'] or '-'}"
    )


def cli(argv):
    p = argparse.ArgumentParser()
    commands = p.add_subparsers(dest="cmd", required=True)
    init = commands.add_parser("init")
    init.add_argument("repository")
    init.add_argument("--alias")
    child = commands.add_parser("assign")
    child.add_argument("skill")
    child.add_argument("--parent", required=True)
    child.add_argument("--request", required=True)
    options(child, multiple_issues=True)
    child.add_argument("--terminal", choices=["build", "review", "land"])
    attach = commands.add_parser("bind-pr")
    attach.add_argument("--pr", type=int, required=True)
    attach.add_argument("--branch", required=True)
    attach.add_argument("--issue", type=int, action="append", default=[])
    widen = commands.add_parser("reserve", allow_abbrev=False)
    widen.add_argument("--seat", required=True)
    widen.add_argument("--add-issue", type=int, action="append", required=True)
    add = commands.add_parser("track")
    add.add_argument("--issue", type=int, action="append", default=[])
    add.add_argument("--pr", type=int, action="append", default=[])
    guard_args = commands.add_parser("guard").add_mutually_exclusive_group()
    guard_args.add_argument("--lane")
    guard_args.add_argument("--update-pr", type=int)
    guard_args.add_argument("--merge-pr", type=int)
    guard_args.add_argument("--monitor", action="store_true")
    view = commands.add_parser("inventory", allow_abbrev=False).add_mutually_exclusive_group()
    view.add_argument("--after")
    view.add_argument("--seat")
    abandon = commands.add_parser("abandon", allow_abbrev=False)
    abandon.add_argument("--seat", required=True)
    abandon.add_argument("--dispatch-disabled", required=True, action="store_true")
    retire = commands.add_parser("retire")
    retire.add_argument("--seat", required=True)
    retire.add_argument("--execution", required=True)
    retire.add_argument("--receiver-disabled", required=True, action="store_true")
    for name in ("whoami", "show", "end", "continue"):
        q = commands.add_parser(name)
        if name == "show":
            group = q.add_mutually_exclusive_group(required=True)
            group.add_argument("--seat")
            group.add_argument("--execution")
        else:
            q.add_argument("--seat", required=name != "whoami")
        if name == "continue":
            q.add_argument("--execution", required=True)
            q.add_argument("--routing-verified", action="store_true", required=True)
            options(q)
    a = p.parse_args(argv)
    if a.cmd == "init":
        print("FLEET|" + state.init(a.repository, a.alias))
        import aos_telemetry

        aos_telemetry.register_quietly()
    elif a.cmd == "guard" and a.monitor:
        check_monitor()
    elif a.cmd == "guard" and (a.update_pr is not None or a.merge_pr is not None):
        if state.managed():
            from aos_mail_store import check_write

            check_write(a.update_pr if a.update_pr is not None else a.merge_pr, a.update_pr is not None)
    elif a.cmd == "guard":
        from board_core import guard, Instrument

        try:
            guard(lane=a.lane)
        except Instrument as exc:
            raise ValueError(str(exc)) from exc
    elif a.cmd == "track":
        if not (a.issue or a.pr) or min(a.issue + a.pr) <= 0:
            raise Refused("supply positive issue or PR numbers")
        with state.transaction() as d:
            seat, _ = resolve(d, write=True)
            track(seat, a.issue, a.pr)
        print("TRACKED|" + seat["id"])
    elif a.cmd == "reserve":
        import aos_reservation
        import board_core

        if min(a.add_issue) <= 0:
            raise Refused("supply positive issue numbers")
        data = state.read()
        resolve(data, write=True)
        owner = data.get("assignments", {}).get(a.seat)
        if not owner:
            raise Refused("active owner required")
        try:
            if board_core.repo().lower() != data["repository"].lower():
                raise Refused("wrong repository")
        except board_core.Instrument as exc:
            raise ValueError(str(exc)) from exc
        # Forge links before the lock: an issue that another open PR links needs reconciliation first.
        _, rows, done = aos_reservation.snapshot_owned(a.add_issue, owner["prs"])
        prs = [n for n in owner["prs"] if n not in done]
        with state.transaction() as d:
            actor, _ = resolve(d, write=True)
            aos_reservation.add_issues(d, actor, a.seat, a.add_issue, rows, prs, done)
            issues = d["assignments"][a.seat]["issues"]
        print(f"RESERVED|{a.seat}|issues={','.join(map(str, issues))}")
    elif a.cmd == "bind-pr":
        import aos_reservation

        data = state.read()
        actor, _ = resolve(data, write=True)
        prior = data.get("assignments", {}).get(actor["id"], {}).get("prs", [])
        _, rows, done = aos_reservation.snapshot_owned(a.issue, prior, [a.pr])
        with state.transaction() as d:
            actor, _ = resolve(d, write=True)
            aos_reservation.bind(d, actor, a.pr, a.branch, a.issue, rows, done)
        print(f"BOUND|{actor['id']}|pr={a.pr}" + (f"|released={','.join(map(str, done))}" if done else ""))
    elif a.cmd == "assign":
        work = scope(a)
        if a.terminal:
            if a.skill != "pr-owner":
                raise Refused("--terminal requires owner")
            work["terminal"] = a.terminal
        if a.skill == "pr-owner" and (a.issue or a.pr):
            from aos_reservation import snapshot

            a.issue, _ = snapshot(a.issue or [], [a.pr, *work.get("additionalPrs", [])] if a.pr else [])
        if a.issue:
            work["issue"] = a.issue[0]
            if len(a.issue) > 1:
                work["additionalIssues"] = a.issue[1:]
        with state.transaction() as d:
            seat = assign(d, a.skill, a.parent, a.request, **work)
        print("ASSIGNED|" + seat["id"])
    elif a.cmd == "inventory":
        from aos_receivers import inventory

        inventory(a)
    elif a.cmd == "whoami":
        check_receiver(runtime(os.environ))
        print(line(*resolve(state.read(), seat_id=a.seat)))
    elif a.cmd == "show":
        seats = state.read()["seats"]
        seat = (
            seats.get(a.seat)
            if a.seat
            else next((s for s in seats.values() if any(e["id"] == a.execution for e in s["executions"])), None)
        )
        if not seat:
            raise Refused("unknown seat")
        print(json.dumps(dict(schema=1, seat=seat)))
    else:
        rt = runtime(os.environ)
        location = address(rt["thread"]) if a.cmd == "continue" else {}
        root = state.path().parent
        state.read()
        (root / "board").mkdir(exist_ok=True)
        import aos_scheduler

        with state.board_lock(root), state.transaction() as d:
            if (d.get("landing", {}).get("lease") or {}).get("merger") == a.seat:
                raise Refused("confirm merger shutdown through board.py landing")
            if a.cmd in ("abandon", "retire", "end") and a.seat in d["seats"]:
                aos_scheduler.release(d, a.seat)
            if a.cmd == "abandon":
                seat = d["seats"].get(a.seat)
                if seat and active(seat):
                    raise Refused("expected an unbound assignment. " + cleanup_hint(seat))
                if not seat or seat["status"] != "assigned":
                    raise Refused("expected an unbound assignment")
                seat.update(status="completed", abandoned=state.now())
                print("ABANDONED|" + seat["id"])
                return 0
            if a.cmd == "end":
                seat, e = resolve(d, write=True)
                if a.seat != seat["id"]:
                    child = d["seats"].get(a.seat)
                    if child and child.get("parent") == seat["id"] and child.get("status") != "completed":
                        raise Refused("wrong seat. Only the bound seat can end itself. " + cleanup_hint(child))
                    raise Refused("wrong seat")
                seat["status"] = "completed"
            elif a.cmd == "retire" and (seat := d["seats"].get(a.seat)) and (e := imported(seat)):
                if e["id"] != a.execution:
                    raise Refused("stale takeover")
                # An upgrade import that never continued (#232): keep its run as imported.
                seat.update(status="completed", retired=state.now())
                print("ENDED|" + e["id"])
                return 0
            else:
                seat = d["seats"].get(a.seat)
                if not seat or not (e := active(seat)) or e["id"] != a.execution:
                    raise Refused("stale takeover")
                if a.cmd == "retire":
                    seat["status"] = "completed"
                    e.update(ended=state.now(), reason="operator-retired")
                    print("ENDED|" + e["id"])
                    return 0
                if any(seat["scope"].get(k) != v for k, v in scope(a).items() if k not in ("model", "effort")):
                    raise Refused("continuation cannot change work scope")
                seat["status"] = "assigned"
                seat["scope"].update({k: v for k, v in scope(a).items() if k in ("model", "effort")})
            e.update(ended=state.now(), reason=a.cmd)
            if a.cmd == "continue":
                replacement = start(d, seat, rt, location)
                lease = d.get("landing", {}).get("lease") or {}
                if lease.get("root") == a.seat and lease.get("phase") == "offered":
                    d["landing"].pop("lease", None)
                for owner, row in d.get("assignments", {}).items():
                    if d["seats"][owner]["parent"] == a.seat and seat["skill"] != "pr-director":
                        row["frozen"] = True
        print("ENDED|" + e["id"])
        if a.cmd == "continue":
            print(line(seat, replacement))
    return 0
