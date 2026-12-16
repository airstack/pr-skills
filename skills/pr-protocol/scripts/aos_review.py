#!/usr/bin/env python3
"""Review plans and per-reader evidence for one assigned PR at one head (#237)."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

import aos_binding
import aos_decisions
import aos_env
import aos_mail_store
import aos_state
import aos_tokens
from aos_state import Refused

HERE = Path(__file__).resolve().parent
CLASSES = ("reports", "docs", "standard", "performance", "security")
VERDICTS = ("LGTM", "NON-BLOCKING", "BLOCKS")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def command(*args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=60)
    if result.returncode:
        raise ValueError(f"cannot read {Path(args[0]).name} evidence")
    return result.stdout


def policy():
    """Read the same committed policy in every worktree. Arbitrary prose requires a ruling."""
    root = aos_env.primary_root(Path.cwd()) or Path.cwd()
    cfg = aos_env.config(root)
    docs = {}
    key = "AOS_REVIEW_FINDINGS_ONLY"
    try:
        lines = (root / aos_env.ENV_REL).read_text().splitlines()
    except FileNotFoundError:
        lines = []
    values = [aos_env.LINE.fullmatch(line) for line in lines if re.match(rf"^\s*(?:export\s+)?{key}\b", line)]
    if len(values) > 1 or (values and not values[0]):
        raise ValueError(f'expected one {key}="..." setting')
    restricted = sorted(set(values[0][2].split())) if values else []
    if set(restricted) - set(CLASSES):
        raise ValueError("invalid AOS_REVIEW_FINDINGS_ONLY class")
    if restricted:
        docs["AOS_REVIEW_FINDINGS_ONLY"] = restricted
    for key in ("AOS_DOC_PR_REVIEW", "AOS_DOC_DOCS_ONLY_PRS"):
        path, _ = aos_tokens.split(aos_env.doc(root, key, cfg))
        source = root / path
        if not source.exists() and key not in cfg:
            docs[key] = ""
        else:
            docs[key] = source.read_text().strip()
    return docs, cfg.get("AOS_PRIORITIES", "P0 P1 P2").split()


def customized(docs, key):
    text = docs[key]
    default = HERE.parent / "references/templates" / Path(aos_tokens.default(key)).name
    return bool(text) and (not default.is_file() or text != default.read_text().strip())


def inputs(data, assignment, pr, head, *, reviewed=None):
    """Pin complete file evidence to the PR head. Do all forge reads outside the fleet lock."""
    repo = data["repository"]
    fields = "headRefOid,baseRefOid,changedFiles,body,labels,state"
    view = json.loads(command("gh", "pr", "view", str(pr), "-R", repo, "--json", fields))
    if view["headRefOid"] != head or view["state"] != "OPEN" or not re.fullmatch("[0-9a-f]{40}", head):
        raise Refused("wrong review head or closed PR")
    pages = json.loads(command("gh", "api", f"repos/{repo}/pulls/{pr}/files?per_page=100", "--paginate", "--slurp"))
    files = [(f["filename"], f.get("previous_filename"), f["changes"]) for page in pages for f in page]
    if not files or len(files) != view["changedFiles"] or len({row[0] for row in files}) != len(files):
        raise Refused("incomplete changed file list")
    docs, priorities = policy()
    labels = {label["name"] for label in view["labels"]}
    for issue in assignment["issues"]:
        info = json.loads(command("gh", "issue", "view", str(issue), "-R", repo, "--json", "labels"))
        labels.update(label["name"] for label in info["labels"])
    priority = next((p for p in priorities if p in labels), "")
    # Fingerprint only the Review depth lines, normalized, so other body edits keep the review inputs.
    lines = re.findall(r"(?im)^Review depth:[ \t]*([^\r\n]*)", view["body"] or "")
    depth = [" ".join(line.split()).lower() for line in lines]
    if command("gh", "pr", "view", str(pr), "-R", repo, "--json", "headRefOid", "--jq", ".headRefOid").strip() != head:
        raise Refused("PR changed during planning")
    return dict(
        revision=digest([pr, reviewed or head, files, priority, depth, assignment["issues"], docs, priorities]),
        policy=digest([docs, priorities]),
        base=view["baseRefOid"],
        files=files,
        urgent=bool(priority and priority == priorities[0]),
        depth=" ".join(depth),
        restricted=docs.get("AOS_REVIEW_FINDINGS_ONLY", []),
        custom=customized(docs, "AOS_DOC_PR_REVIEW"),
        exemption=customized(docs, "AOS_DOC_DOCS_ONLY_PRS"),
    )


def requirements(info, ruling):
    """A classification can interpret policy and add readers. It cannot lower a computed floor."""
    paths = [p.lower() for new, old, _ in info["files"] for p in (new, old) if p]
    depth = info["depth"]
    docs = all(p.endswith((".md", ".txt", ".rst")) for p in paths)
    security = any(re.search(r"(^|[/_.-])(auth|security|permissions|sandbox)([/_.-]|$)", p) for p in paths)
    size = sum(n for path, _, n in info["files"] if not path.lower().endswith((".md", ".txt", ".rst")))
    declared = [c for c in CLASSES if re.search(rf"\b{c}\b", depth)]
    if (info["custom"] or (depth and not declared)) and not ruling:
        raise Refused("classification required from assignment root")
    level = "docs" if docs else "standard"
    if ruling and ruling["level"] == "reports":
        if not info["exemption"] or not docs or "reports" not in declared:
            raise Refused("missing reports-only policy exemption")
        level = "reports"
    if security or info["urgent"]:
        level = "security"
    level = max([level, *declared, (ruling or {}).get("level", "reports")], key=CLASSES.index)
    readers = [int(n) for n in re.findall(r"\b(\d+)\s+(?:reads?|readers?|subagents?)\b", depth)]
    reads = max(int(level != "reports"), (ruling or {}).get("reads", 0), *readers)
    cold = max(
        int(level == "security" or size >= 300 or bool(re.search(r"\bcold\b", re.sub(r"\bno cold\b", "", depth)))),
        (ruling or {}).get("cold", 0),
    )
    if reads > 64 or cold > 64:
        raise Refused("invalid reader count")
    return dict(level=level, reads=reads, cold=cold, restricted=level in info.get("restricted", ()))


def package(path, pr, head):
    if not path:
        raise Refused("review package required")
    body = path.read_bytes()
    match = re.match(rb"# Review package: PR #(\d+) ([a-f0-9]{40})\.\.([a-f0-9]{40})(?: |\n)", body)
    if not match or int(match[1]) != pr or match[3].decode() != head or b"\n## Diff\n" not in body:
        raise Refused("package does not match PR and head")
    return hashlib.sha256(body).hexdigest(), match[2].decode()


def owner_of(data, pr):
    matches = [sid for sid, a in data.get("assignments", {}).items() if pr in a["prs"]]
    if len(matches) != 1:
        raise Refused("expected one assigned PR owner")
    if data["assignments"][matches[0]].get("frozen"):
        raise Refused("frozen review assignment")
    return matches[0]


def reviewer(data, owner, pr, sid):
    seat = data["seats"].get(sid)
    if not seat or seat["skill"] != "pr-reviewer" or seat["parent"] != owner or seat["scope"].get("pr") != pr:
        raise Refused("wrong reader role, supervisor or PR")


def identity(run):
    # A seat ID alone cannot distinguish two roles in one runtime.
    instance = run.get("thread") or run.get("codexThread") or run.get("session")
    if not instance and not run.get("subagent"):
        raise Refused("cannot distinguish review actors")
    return digest([instance, run.get("subagent", "")])


def independent(data, plan):
    seen = set(plan["editors"])
    for seat in data["seats"].values():
        if seat["id"] == plan["owner"] or (
            seat["skill"] == "pr-implementer" and plan["pr"] in aos_mail_store.targets(seat, "pr")
        ):
            seen.update(identity(run) for run in seat["executions"])
    for sid, result in plan["results"].items():
        if sid in plan.get("editorSeats", ()):
            raise Refused("reviewer edit requires a fresh reader")
        reviewer(data, plan["owner"], plan["pr"], sid)
        run = next((e for e in data["seats"][sid]["executions"] if e["id"] == result["execution"]), None)
        if not run or identity(run) in seen or identity(run) != result["actor"]:
            raise Refused("reader identity overlaps an author, owner or another reader")
        if sid in plan["cold"] and identity(run) in plan["prior"]:
            raise Refused("cold reader must be fresh")
        seen.add(identity(run))


def current(data, owner, pr, head=None):
    plan = data.get("reviews", {}).get(str(pr))
    if (
        owner_of(data, pr) != owner
        or not plan
        or plan["owner"] != owner
        or (head is not None and plan["head"] != head)
        or plan["policy"] != digest(policy())
        or plan["issues"] != data["assignments"][owner]["issues"]
    ):
        raise Refused("missing or stale review plan")
    return plan


def verdict(data, plan):
    results = plan["results"]
    # A blocking regular round stops before the cold pass, which follows a clean round.
    blocked = any(results.get(sid, {}).get("verdict") == "BLOCKS" for sid in plan["readers"])
    roster = plan["readers"] + ([] if blocked else plan["cold"])
    if (
        len(set(roster)) != len(roster)
        or set(results) != set(roster)
        or len(plan["readers"]) < plan["minimum"]["reads"]
        or len(plan["cold"]) < plan["minimum"]["cold"]
    ):
        raise Refused("missing independent reader evidence")
    independent(data, plan)
    for sid, result in results.items():
        expected = plan["coldPackage"] if sid in plan["cold"] else plan["package"]
        if result["plan"] != plan["id"] or result["package"] != expected or result["verdict"] not in VERDICTS:
            raise Refused("stale reader evidence")
    return max((r["verdict"] for r in results.values()), key=VERDICTS.index, default="LGTM")


def verify(data, owner_id, pr, head):
    """No forge calls. Used by the merger under the fleet lock."""
    if aos_decisions.pending(data, owner_id, pr):
        raise Refused("reconcile outstanding ruling")
    plan = current(data, owner_id, pr, head)
    if verdict(data, plan) == "BLOCKS":
        raise Refused("blocking review")


def classification(data, owner, pr, info):
    ruling = data.get("classifications", {}).get(str(pr))
    if not ruling:
        return "missing", None
    if ruling["revision"] != info["revision"] or ruling["owner"] != owner:
        return "stale", None
    return "current", ruling


def check_observer(data, owner, seat):
    worker = data["seats"][owner]
    if seat["id"] in (owner, data["assignments"][owner]["root"]):
        return
    if seat["skill"] != "pr-coordinator" or worker["parent"] != seat["id"] or worker["lane"] != seat["lane"]:
        raise Refused("assigned owner, supervising coordinator or root required")


def create(data, owner, args, info, regular, cold, base):
    key = str(args.pr)
    _, ruling = classification(data, owner, args.pr, info)
    minimum = requirements(info, ruling)
    roster = args.reader + args.cold
    if len(args.reader) < minimum["reads"] or len(args.cold) < minimum["cold"]:
        raise Refused(f"NEED|class={minimum['level']}|reads={minimum['reads']}|cold={minimum['cold']}")
    if len(set(roster)) != len(roster):
        raise Refused("duplicate reader")
    for sid in roster:
        reviewer(data, owner, args.pr, sid)
    reviews = data.setdefault("reviews", {})
    previous = reviews.get(key)
    if cold and cold[1] != base:
        raise Refused("cold read requires the full package")
    if (
        regular
        and regular[1] != base
        and (
            not previous
            or regular[1] != previous["head"]
            or previous["owner"] != owner
            or not set(previous["readers"]).issubset(previous["results"])
        )
    ):
        raise Refused("review package must cover the PR or the delta since the last round")
    scope = dict(
        pr=args.pr,
        owner=owner,
        head=args.head,
        revision=info["revision"],
        policy=info["policy"],
        issues=data["assignments"][owner]["issues"],
        minimum=minimum,
        readers=args.reader,
        cold=args.cold,
        package=regular[0] if regular else None,
        coldPackage=cold[0] if cold else None,
    )
    prior, editors, editor_seats = set(), set(), set()
    if previous:
        if all(previous[k] == v for k, v in scope.items()):
            return previous
        if previous["head"] == args.head and any(r["verdict"] == "BLOCKS" for r in previous["results"].values()):
            raise Refused("unresolved blocking review at this head")
        prior.update(previous["prior"])
        editors.update(previous["editors"])
        editor_seats.update(previous["editorSeats"])
        for sid, result in previous["results"].items():
            prior.add(result["actor"])
            if result["edited"]:
                editors.add(result["actor"])
                editor_seats.add(sid)
    reviews[key] = dict(
        **scope,
        id=aos_state.key("review"),
        results={},
        prior=sorted(prior),
        editors=sorted(editors),
        editorSeats=sorted(editor_seats),
    )
    return reviews[key]


def edit_mode(data, plan):
    if (
        plan["minimum"].get("restricted")
        or plan["editors"]
        or data["assignments"][plan["owner"]]["terminal"] == "review"
    ):
        return "findings-only"
    return "permission-required"


def check_reader_write(data, seat, pr):
    assigned = seat["scope"].get("pr")
    if not assigned or pr not in (None, assigned):
        raise Refused("wrong reader PR")
    plan = current(data, seat["parent"], assigned)
    if seat["id"] not in plan["readers"] + plan["cold"] or edit_mode(data, plan) == "findings-only":
        raise Refused("no reviewer edits: return a finding")


def attest(data, seat, run, args, pkg):
    plan = current(data, seat["parent"], args.pr, args.head)
    sid = seat["id"]
    if args.plan != plan["id"] or sid not in plan["readers"] + plan["cold"]:
        raise Refused("wrong review plan or reader")
    if sid in plan["cold"]:
        if any(r not in plan["results"] or plan["results"][r]["verdict"] == "BLOCKS" for r in plan["readers"]):
            raise Refused("cold read follows clean regular reads")
        expected = plan["coldPackage"]
    else:
        expected = plan["package"]
    if pkg != expected:
        raise Refused("wrong review package")
    if args.edited and edit_mode(data, plan) == "findings-only":
        raise Refused("no reviewer edits: return a finding")
    if args.verdict == "BLOCKS" and not args.finding:
        raise Refused("blocking review needs a finding reference")
    if any(not re.fullmatch(r"[A-Za-z0-9_.:#/-]{1,128}", ref) for ref in args.finding):
        raise Refused("invalid finding reference")
    result = dict(
        plan=plan["id"],
        package=pkg,
        execution=run["id"],
        actor=identity(run),
        verdict="BLOCKS" if args.edited else args.verdict,
        findings=args.finding,
        edited=args.edited,
    )
    changed = sid not in plan["results"]
    if not changed and plan["results"][sid] != result:
        raise Refused("reader result already recorded")
    plan["results"][sid] = result
    independent(data, plan)
    return result["verdict"], changed


def check_thread(pr, head, owner, word, *, reports):
    summary = command(str(HERE / "aos-status.sh"), str(pr))
    lines = dict(line.split(": ", 1) for line in summary.splitlines() if ": " in line)
    if lines["HEAD"] != f"{head} OPEN":
        raise Refused("stale signoff head")
    if not lines["FINDINGS"].startswith("open=none ") or lines["HOLD"].startswith("standing "):
        raise Refused("open finding or standing hold")
    if not reports and not lines["VERDICT"].startswith(f"{word} agent={owner} head={head} CURRENT "):
        raise Refused("current owner verdict required")


def guard_tag(data, seat, pr, action, head, body_file):
    """Signoff is a public write. Read the forge first, recheck the same plan under lock last."""
    owner = owner_of(data, pr)
    if seat["id"] != owner or seat["skill"] != "pr-owner":
        raise Refused("only the assigned owner publishes a review")
    plan = current(data, owner, pr, head)
    word = verdict(data, plan)
    if action == "verdict":
        body = Path(body_file).read_text().lstrip()
        if not re.match(rf"\*{{0,2}}{word}\b", body):
            raise Refused("public verdict must match reader dispositions")
    else:
        verify(data, owner, pr, head)
        check_thread(pr, head, owner, word, reports=not plan["readers"])
    info = inputs(data, data["assignments"][owner], pr, head)
    if info["revision"] != plan["revision"]:
        raise Refused("review inputs changed")
    with aos_mail_store.locked() as locked:
        actor, _ = aos_binding.resolve(locked, write=True)
        if current(locked, owner, pr, head) != plan or actor["id"] != owner:
            raise Refused("review changed before post")
        if action == "signoff":
            verify(locked, owner, pr, head)
        aos_binding.check_legacy_pause(actor)
        aos_mail_store.check_locked(locked, actor, pr=pr, issues=plan["issues"])


def parse(argv):
    ap = argparse.ArgumentParser(description=__doc__)
    commands = ap.add_subparsers(dest="cmd", required=True)
    for name in ("classify", "status", "plan", "attest", "verdict", "verify"):
        cmd = commands.add_parser(name)
        cmd.add_argument("--pr", type=int, required=True)
        if name != "attest":
            cmd.add_argument("--head", required=True)
        if name == "classify":
            cmd.add_argument("--class", dest="level", required=True, choices=CLASSES)
            cmd.add_argument("--reads", type=int, required=True)
            cmd.add_argument("--cold", type=int, required=True)
        if name == "plan":
            cmd.add_argument("--reader", action="append", default=[])
            cmd.add_argument("--cold", action="append", default=[])
            cmd.add_argument("--package", type=Path)
            cmd.add_argument("--cold-package", type=Path)
        if name == "attest":
            cmd.add_argument("--package", type=Path, required=True)
            cmd.add_argument("--plan", required=True)
            cmd.add_argument("--verdict", choices=VERDICTS, required=True)
            cmd.add_argument("--finding", action="append", default=[])
            cmd.add_argument("--edited", action="store_true")
        if name == "verify":
            cmd.add_argument("--exempt-head")
    return ap.parse_args(argv)


def main(argv):
    args = parse(argv)
    data = aos_state.read()
    seat, run = aos_binding.resolve(data, write=True)
    pr = args.pr
    owner = owner_of(data, pr)
    assignment = data["assignments"][owner]
    previous = data.get("reviews", {}).get(str(pr))
    if args.cmd == "classify":
        if seat["id"] != assignment["root"] or seat["id"] == owner:
            raise Refused("only the assignment root can classify prose policy")
        if min(args.reads, args.cold) < 0 or max(args.reads, args.cold) > 64:
            raise Refused("invalid reader count")
    elif args.cmd == "status":
        check_observer(data, owner, seat)
    elif args.cmd == "attest":
        reviewer(data, owner, pr, seat["id"])
        if not previous:
            raise Refused("missing plan")
        args.head = previous["head"]
        pkg, _ = package(args.package, pr, args.head)
        if (
            command(
                "gh", "pr", "view", str(pr), "-R", data["repository"], "--json", "headRefOid", "--jq", ".headRefOid"
            ).strip()
            != args.head
        ):
            raise Refused("review head moved")
    elif seat["id"] != owner and not (args.cmd == "verify" and seat["skill"] == "pr-merger"):
        raise Refused("assigned owner required")
    if args.cmd == "verdict":
        print("VERDICT|" + verdict(data, current(data, owner, pr, args.head)))
        return
    if args.cmd != "attest":
        info = inputs(data, assignment, pr, getattr(args, "exempt_head", None) or args.head, reviewed=args.head)
    if args.cmd == "verify":
        verify(data, owner, pr, args.head)
        if previous["revision"] != info["revision"]:
            raise Refused("review inputs changed")
        print(f"VERIFIED|{previous['id']}")
        return
    if args.cmd == "plan":
        regular = package(args.package, pr, args.head) if args.reader else None
        cold = package(args.cold_package or args.package, pr, args.head) if args.cold else None
        base = command("git", "merge-base", info["base"], args.head).strip() if regular or cold else None
    notice = None
    access = aos_state.transaction
    if args.cmd == "status":
        access = aos_mail_store.locked
    elif args.cmd == "classify":
        _, prior = classification(data, owner, pr, info)
        request = dict(level=args.level, reads=args.reads, cold=args.cold)
        if prior and all(prior[k] == v for k, v in request.items()):
            access = aos_mail_store.locked
    with access() as locked:
        actor, active = aos_binding.resolve(locked, write=True)
        if (
            owner_of(locked, pr) != owner
            or locked["assignments"][owner] != assignment
            or actor["id"] != seat["id"]
            or active["id"] != run["id"]
        ):
            raise Refused("assignment changed during review")
        if args.cmd == "status":
            check_observer(locked, owner, actor)
            if info["policy"] != digest(policy()):
                raise Refused("review policy changed")
            state, ruling = classification(locked, owner, pr, info)
            result = f"CLASSIFICATION|{pr}|{state}"
            if ruling:
                minimum = requirements(info, ruling)
                result += "|class={level}|reads={reads}|cold={cold}".format(**minimum)
            print(result)
            return
        aos_binding.check_legacy_pause(actor)
        aos_mail_store.check_locked(locked, actor, pr=pr, issues=assignment["issues"])
        if args.cmd == "attest":
            recorded_verdict, changed = attest(locked, actor, active, args, pkg)
            message = f"ATTESTED|{args.plan}"
        else:
            if locked.get("reviews", {}).get(str(pr)) != previous or info["policy"] != digest(policy()):
                raise Refused("review changed during planning")
            if args.cmd == "classify":
                _, saved = classification(locked, owner, pr, info)
                if not saved or any(saved[k] != v for k, v in request.items()):
                    if locked.get("classifications", {}).get(str(pr)) != data.get("classifications", {}).get(str(pr)):
                        raise Refused("classification changed during planning")
                    ruling = dict(**request, owner=owner, revision=info["revision"], execution=active["id"])
                    minimum = requirements(info, ruling)
                    locked.setdefault("classifications", {})[str(pr)] = ruling
                    if previous and previous["revision"] == info["revision"] and previous["minimum"] != minimum:
                        locked["reviews"][str(pr)]["policy"] = None
                    notice = f"NEXT|wake-owner|pr={pr}|head={args.head}|owner={owner}"
                message = f"CLASSIFIED|{pr}"
            else:
                plan = create(locked, owner, args, info, regular, cold, base)
                message = f"PLAN|{plan['id']}|class={plan['minimum']['level']}|reads={len(plan['readers'])}|cold={len(plan['cold'])}|edits={edit_mode(locked, plan)}"
    # Compare under the transaction lock, but emit only after the replacement succeeds.
    if args.cmd == "attest" and (channel := aos_env.shadow()):
        channel.review(pr, args.head, args.plan, actor["id"], recorded_verdict, changed)
    print(message)
    if notice:
        print(notice, file=sys.stderr)


if __name__ == "__main__":
    with aos_env.invocation("review"):
        try:
            main(sys.argv[1:])
        except Refused as exc:
            print(f"REFUSED|{exc}", file=sys.stderr)
            sys.exit(1)
        except (ValueError, TypeError, KeyError, OSError, TimeoutError, subprocess.SubprocessError) as exc:
            print(f"INSTRUMENT|{exc}", file=sys.stderr)
            sys.exit(2)
