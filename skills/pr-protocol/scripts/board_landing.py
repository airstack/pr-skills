"""#237. One FIFO and one fenced merger grant per fleet, including work with no board."""

from __future__ import annotations

import os
import re
import time

import aos_binding as binding
import aos_handoff
import aos_mail_store as mail
import aos_state as state
from aos_state import Refused
from board_core import gh_json, locked, read_main_red, repo

OFFER_SECONDS = 60


def required(condition, message):
    if not condition:
        raise Refused(message)


def receiver(data, sid):
    seat = data["seats"].get(sid)
    run = seat and binding.active(seat)
    if run and any(run.get(k) for k in ("thread", "session", "codexThread", "subagent")):
        return run["id"]
    return None


def context(data, row, actions=("merge",)):
    """Local evidence only. Re-read the authority and all applicable controls at every boundary."""
    import aos_review

    owner, root, pr = row["owner"], row["root"], row["pr"]
    work = data["assignments"].get(owner)
    required(
        work
        and work["root"] == root
        and root in data["roots"]
        and not aos_handoff.frozen(data, owner)
        and work["terminal"] == "land"
        and pr in work["prs"]
        and row["issues"] == sorted(work["issues"]),
        "assignment changed or landing not authorized",
    )
    seat = data["seats"][owner]
    required(seat["lane"] == row["lane"] and binding.active(seat), "owner inactive or moved")
    required(not binding.legacy_paused(), "director paused")
    for target in (seat, data["seats"][root]):
        mail.check_locked(data, target, actions, pr=pr, issues=row["issues"], lane=row["lane"])
    aos_review.verify(data, owner, pr, row["head"])


def init():
    return {"queue": [], "skipped": [], "revision": 0}


def line(landing):
    lease = landing.get("lease", {})
    parts = [
        f"{name}={lease.get(name) or 'none'}" for name in ("root", "generation", "merger", "pr", "head", "execution")
    ]
    return "|".join(
        [
            "LANDING",
            lease.get("phase", "idle"),
            *parts,
            f"queued={len(landing['queue'])}",
            f"revision={landing['revision']}",
        ]
    )


class Queue:
    """Called inside one board → fleet transaction. Never launch or contact the forge here."""

    def __init__(self, data, actor, run, red, now):
        self.data = data
        self.actor = actor
        self.sid = actor["id"]
        self.run = run
        self.red = red
        self.now = now
        self.store = data.setdefault("landing", init())
        self.rows = self.store["queue"]
        self.output = []

    @property
    def lease(self):
        return self.store.get("lease", {})

    def mutable(self, row):
        required(
            not self.lease or self.lease["phase"] == "offered" or self.lease["pr"] != row["pr"],
            "reconcile claimed landing first",
        )

    def withdraw(self, args):
        row = next((r for r in self.rows if r["pr"] == args.pr and r["head"] == args.head), None)
        required(row and self.sid in (row["root"], row["owner"]), "wrong owner, root or queued head")
        self.mutable(row)
        self.rows.remove(row)
        self.store["revision"] += 1
        # Withdrawal does not mean merged. Keep dependents blocked until
        # their owner corrects the dependency or the prerequisite lands.
        if not any(r["root"] == row["root"] for r in self.rows) and row["root"] in self.store["skipped"]:
            self.store["skipped"].remove(row["root"])
        self.select()

    def enqueue(self, args):
        required(self.actor["skill"] == "pr-owner", "only the assigned PR owner may enqueue")
        work = self.data.get("assignments", {}).get(self.sid)
        required(work and args.pr in work["prs"], "unassigned PR")
        required(re.fullmatch("[0-9a-f]{40}", args.head or ""), "need full reviewed head")
        required(all(n > 0 and n != args.pr for n in args.after), "invalid dependency")
        graph = {r["pr"]: r["after"] for r in self.rows}
        required(set(args.after) <= graph.keys(), "enqueue unresolved dependencies first")
        pending = set(args.after)
        seen = set()
        while pending:
            dep = pending.pop()
            required(dep != args.pr, "cyclic landing dependencies")
            seen.add(dep)
            pending.update(set(graph.get(dep, ())) - seen)
        entry = dict(
            owner=self.sid,
            root=work["root"],
            pr=args.pr,
            head=args.head,
            lane=self.actor["lane"],
            issues=sorted(work["issues"]),
            after=sorted(set(args.after)),
        )
        context(self.data, entry)
        if args.main_red_fix:
            required(self.red and self.red.get("issue") in entry["issues"], "main-red fix needs the marked issue")
        prior = next((r for r in self.rows if r["pr"] == args.pr), None)
        if prior:
            if prior == entry:
                return
            required(prior["owner"] == self.sid, "conflicting enqueue")
            self.mutable(prior)
            if prior["head"] == args.head:
                prior.update(entry)
                self.store["revision"] += 1
                return
            self.rows.remove(prior)
        self.rows.append(entry)
        self.store["revision"] += 1

    def eligible(self):
        for row in self.rows:
            root = row["root"]
            if root in self.store["skipped"] or not receiver(self.data, root):
                continue
            if self.red and self.red.get("issue") not in row["issues"]:
                continue
            if row["after"]:
                continue
            try:
                context(self.data, row)
            except Refused:
                continue
            yield row

    def select(self):
        """Only an unclaimed offer expires automatically. Reserve the place of silent roots."""
        current = self.lease
        if current and current["phase"] != "offered":
            return
        if current and self.now >= current["until"]:
            # A root selecting for itself is present. Re-offer under a fresh
            # generation only if no other eligible root is waiting.
            if current["root"] == self.sid and not any(r["root"] != self.sid for r in self.eligible()):
                self.store.pop("lease")
                current = None
            else:
                self.store["skipped"].append(current["root"])
                self.output.append(f"SKIPPED|{current['root']}|{current['generation']}")
        first = next(self.eligible(), None)
        if current and first and self.matches(first) and current["receiver"] == receiver(self.data, first["root"]):
            current["revision"] = self.store["revision"]
            return
        self.store.pop("lease", None)
        if first:
            key = state.key("g")
            self.store["lease"] = dict(
                root=first["root"],
                pr=first["pr"],
                head=first["head"],
                phase="offered",
                receiver=receiver(self.data, first["root"]),
                generation=key,
                until=self.now + OFFER_SECONDS,
                revision=self.store["revision"],
            )
            self.output.append(f"WAKE|{first['root']}|{key}")

    def matches(self, row):
        return row and all(row[k] == self.lease[k] for k in ("root", "pr", "head"))

    def claim(self, args):
        lease = self.lease
        required(
            lease["phase"] == "offered" and lease["root"] == self.sid and lease["receiver"] == self.run["id"],
            "offer belongs to another root or execution",
        )
        required(self.now < lease["until"] and self.matches(next(self.eligible(), None)), "expired or superseded offer")
        required(1 <= args.limit <= 100, "invalid grant limit")
        required(
            not any(
                s["skill"] == "pr-merger" and s.get("status") in ("assigned", "active")
                for s in self.data["seats"].values()
            ),
            "reconcile existing merger before launch",
        )
        batch = []
        for row in self.eligible():
            if row["root"] != self.sid or len(batch) == args.limit:
                break
            batch.append([row["pr"], row["head"]])
        lease.update(phase="launching", batch=batch, drain=args.drain)
        seat = binding.assign(self.data, "pr-merger", self.sid, "landing:" + args.generation, pr=lease["pr"])
        lease["merger"] = seat["id"]
        self.output.append(f"LAUNCH|{seat['id']}|{args.generation}|{lease['pr']}|{lease['head']}")
        if len(batch) > 1:
            self.output.extend(f"BATCH|{pr}|{head}" for pr, head in batch)

    def capture(self, kind):
        if self.data.get("activity"):
            import aos_activity
            from board_turn import TurnCapture

            if aos_activity.enabled(self.data):
                TurnCapture(self.data, self.actor, self.run).record(self.lease, kind)

    def stop(self):
        if self.lease["phase"] == "active":
            self.capture("turn-released")
        self.lease["phase"] = "stopping"

    def completed(self):
        row = next((r for r in self.rows if self.matches(r)), None)
        required(row, "queue head changed during landing")
        self.rows.remove(row)
        for later in self.rows:
            if row["pr"] in later["after"]:
                later["after"].remove(row["pr"])
        self.store["revision"] += 1

    def return_owner(self):
        row = next((r for r in self.rows if self.matches(r)), None)
        required(row, "queue head changed")
        self.rows.remove(row)
        self.store["revision"] += 1
        self.output.append(f"RETURN|{row['owner']}|{row['pr']}|{row['head']}")

    def confirm(self, args):
        lease = self.lease
        required(lease["phase"] in ("launching", "active", "stopping"), "no launch to reconcile")
        required(
            self.sid in self.data["roots"]
            and (self.sid == lease["root"] or any(r["root"] == self.sid for r in self.rows)),
            "only supervisor or queued root may reconcile",
        )
        required(
            self.sid == lease["root"] or not receiver(self.data, lease["root"]),
            "the live supervisor must confirm its own merger",
        )
        required(
            args.merger == lease["merger"] and args.receiver_disabled and args.reconciled,
            "verify exact merger shutdown and reconcile external writes, otherwise alert operator",
        )
        self.reconciled(args.merger)
        seat = self.data["seats"][args.merger]
        last = seat["executions"][-1] if seat["executions"] else None
        required(
            args.execution == (last["id"] if last else "none")
            and args.execution == lease.get("execution", args.execution),
            "wrong merger execution",
        )
        if lease["phase"] == "active":
            required(args.observed == (lease["pr"], lease["head"]), "re-read current merger before confirmation")
            if args.forge_state == "MERGED":
                self.completed()
            elif args.forge_state == "CLOSED":
                self.return_owner()
        if last and not last.get("ended"):
            last.update(ended=state.now(), reason="landing-shutdown")
        seat["status"] = "completed"
        self.store.pop("lease")
        self.select()

    def reconciled(self, merger):
        required(
            not any(r["seat"] == merger and r["state"] == "pending" for r in self.data.get("effects", {}).values()),
            "reconcile pending merger effects first",
        )

    def holder(self, args):
        lease = self.lease
        required(
            self.actor["skill"] == "pr-merger"
            and self.sid == lease.get("merger")
            and self.actor["parent"] == lease["root"],
            "wrong merger",
        )
        if args.op == "activate":
            required(lease["phase"] == "launching", "launch already consumed")
            lease.update(
                phase="active",
                execution=self.run["id"],
                agent=self.sid,
                turn_id=state.key("t"),
                at=state.now(),
                lane=None,
                prs=[lease["pr"]],
            )
        else:
            required(lease["phase"] == "active" and lease.get("execution") == self.run["id"], "stale merger")
        if args.op == "stop":
            if args.return_owner:
                self.reconciled(self.sid)
                self.return_owner()
            self.stop()
            return
        self.reconciled(self.sid)
        if args.op == "done":
            required(args.pr == lease["pr"] and args.head == lease["head"], "wrong completed item")
            self.completed()
            first = next(self.eligible(), None)
            if (
                aos_handoff.covering(self.data, self.sid)
                or not first
                or first["root"] != lease["root"]
                or (not lease["drain"] and [first["pr"], first["head"]] not in lease["batch"])
            ):
                self.stop()
                return
            lease.update(pr=first["pr"], head=first["head"])
            lease["prs"].append(first["pr"])
        if args.op != "activate":
            required(self.now < lease["until"], "expired merger, reconcile before reassignment")
        first = next(self.eligible(), None)
        required(self.matches(first), "landing eligibility changed, stop and reconcile")
        required(receiver(self.data, lease["root"]), "root unavailable")
        if args.op == "renew":
            required(
                args.pr == first["pr"] and (not args.head or args.head == first["head"]), "wrong PR or reviewed head"
            )
            required(not args.lane or args.lane == first["lane"], "wrong lane")
        actions = ("commit", "push") if args.update else ("merge",)
        if args.update:
            context(self.data, first, actions)
        mail.check_locked(self.data, self.actor, actions, pr=first["pr"], issues=first["issues"], lane=first["lane"])
        lease.update(
            at=state.now(), until=self.now + 60 * int(os.environ.get("AOS_MERGE_TURN_M", "120")), lane=first["lane"]
        )
        if args.revision:
            import aos_effects

            required(
                args.op == "renew" and args.head and re.fullmatch("[0-9a-f]{40}", args.revision), "invalid write intent"
            )
            key = aos_effects.prepare(
                self.data,
                self.actor,
                self.run,
                "update" if args.update else "merge",
                f"{args.generation}/{args.pr}",
                args.revision,
                0,
                pr=args.pr,
            )
            self.output.append("EFFECT|" + key)
        if args.op == "activate":
            self.capture("turn-acquired")

    def apply(self, args):
        # A frozen subtree may only withdraw, stop, confirm or record a completed merge.
        if args.op in ("enqueue", "select", "ready", "claim", "activate", "renew"):
            aos_handoff.check(self.data, self.actor)
        if args.op == "enqueue":
            self.enqueue(args)
            self.select()
        elif args.op == "withdraw":
            self.withdraw(args)
        elif args.op in ("select", "ready"):
            required(self.sid in self.data["roots"], "only a root can select")
            if args.op == "ready" and self.sid in self.store["skipped"]:
                self.store["skipped"].remove(self.sid)
            self.select()
        else:
            required(self.lease and self.lease["generation"] == args.generation, "stale landing generation")
            if args.op == "claim":
                self.claim(args)
            elif args.op == "confirm":
                self.confirm(args)
            else:
                self.holder(args)
        return [line(self.store), *self.output]


def add_parser(sub):
    p = sub.add_parser("landing", help="inspect or advance the root-owned landing queue (#237)")
    p.add_argument(
        "op",
        choices=[
            "show",
            "guard",
            "enqueue",
            "withdraw",
            "select",
            "ready",
            "claim",
            "activate",
            "stop",
            "confirm",
            "done",
            "renew",
        ],
    )
    p.add_argument("--generation")
    p.add_argument("--merger")
    p.add_argument("--execution")
    p.add_argument("--receiver-disabled", action="store_true")
    p.add_argument("--return-owner", action="store_true", help="stop and return this head to its owner for changes")
    p.add_argument("--reconciled", action="store_true")
    p.add_argument("--pr", type=int)
    p.add_argument("--head")
    p.add_argument("--after", type=int, action="append", default=[])
    p.add_argument("--main-red-fix", action="store_true")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--drain", action="store_true")
    g.add_argument("--limit", type=int, default=1)
    p.add_argument("--update", action="store_true")
    p.add_argument("--revision", help="renew at write boundary: actual head after verified bring-forward")
    p.add_argument("--lane")


def landing(args):
    if args.op == "show":
        data = state.read()
        store = data.get("landing", init())
        print(line(store))
        for row in store["queue"]:
            print(f"QUEUED|{row['pr']}|{row['head']}|{row['owner']}|{row['root']}|{row['lane'] or 'none'}")
        return 0
    if args.op == "guard":
        # Explicit standalone landing. No grant creation, even when a fleet is configured.
        from aos_scheduler import admission

        _, action, target = admission("merge", [], [args.pr])
        required(action == "merge", f"ADMIT|{action}|seat={target}")
        return 0
    repository = repo()
    if args.op == "confirm":
        # T3 can settle a merger after GitHub accepts the merge but before
        # the worker reports done. Never offer the merged head a second time.
        args.observed = None
        lease = state.read().get("landing", {}).get("lease", {})
        if lease.get("phase") == "active" and lease["generation"] == args.generation:
            args.observed = (lease["pr"], lease["head"])
            observed = gh_json("pr", "view", str(lease["pr"]), "--json", "state")["state"]
            required(observed in ("OPEN", "MERGED", "CLOSED"), "unknown PR state")
            args.forge_state = observed
    if args.op == "done":
        required(
            args.pr and gh_json("pr", "view", str(args.pr), "--json", "state").get("state") == "MERGED",
            "verify merged state before completion",
        )
    # A PR referencing a red issue does not necessarily close it. Read links
    # before locking, then compare against the actual mark inside the lock.
    fixes = set()
    if args.op == "renew" and args.revision and read_main_red():
        links = gh_json("pr", "view", str(args.pr), "--json", "closingIssuesReferences")
        fixes = {r["number"] for r in links["closingIssuesReferences"]}
    with locked(), state.transaction() as data:
        required(repository.lower() == data["repository"].lower(), "wrong repository")
        actor, run = binding.resolve(data, write=True)
        red = read_main_red()
        if red and args.op == "renew" and args.revision:
            required(red.get("issue") in fixes, "main-red PR must close the marked issue")
        output = Queue(data, actor, run, red, int(time.time())).apply(args)
    for msg in output:
        print(msg)
    return 0
