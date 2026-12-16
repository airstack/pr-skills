#!/usr/bin/env python3
"""aos-models.py — which model and harness fill a role on this machine (#90). Policy and files: aos_models.py.

    aos-models.py pick <role> [--pr N]        the agents to start for the role (the default)
    aos-models.py pick <role> [--pr N] --use model=<id>,effort=<e>,harness=<h>[,replace=<model>] --why "<words>"
                  --source owner|owner-relayed|seat [--from <signature>] [--for dispatch|sitting|until=<time>]
                  [--scope lane|fleet]          a recorded deviation (#125; aos_picks.py has the limits)
    aos-models.py explain <role> [--pr N]     the chain behind the pick
    aos-models.py approve <role> <model> --quote "<owner's words>" [--until <time> | --machine] [--wanted <model>]
    aos-models.py avoid <harness> --until <time> --quote "<owner's words>"
    aos-models.py mark-failed <instance> <model> --class <class> --reason "<summary>" [--until <time>]
    aos-models.py catalog                     the merged model catalog
    aos-models.py lint <config.json>          check a policy draft (/pr-setup)
    aos-models.py save-machine <draft.json>   write config.local.json from a draft (/pr-setup-machine)

`pick` prints the default, and on success the caller starts one agent per `PICK|` line, with its fields (#125: the owner, or a
reason within the limits, may change it with `--use`; pr-protocol `references/models.md`, "The one rule"):
  PICK|t3|kind=<seat|read>|instance=<id>|model=<id>|opt.<key>=<value>...
  PICK|harness|kind=<seat|read>|model=<id>|effort=<effort>|slug=<the harness tool's model name>
  PICK|self|kind=<seat|read>|effort=<effort>
  NOTE|<role>: <text>                                      tell the user; start nothing
  GAP|<role>|wanted=<model>|candidates=<a,b|none>|ask=owner  start nothing for that model
  NOTE|deviation|role=<r>|default=<model>:<effort>|used=<model>:<effort>|source=<s>[|from=<sig>][|for=…|scope=…]
                                                           `--use`, or a kept override for this role and lane
  NOTE|differ-broken|role=<r>|differFrom=<d>|pr=<n>|vendor=<v>   an owner's `--use` broke the role's differFrom
  PICK|refused|<why>                                       invalid role or forbidden deviation (exit 1)
`pick` exits 0 in every config state: a broken or missing file gives the built-in policy or `PICK|self` with a NOTE.
For pick and explain, use a role key or a skill with one role (#172). Exit 1 refuses. Exit 2 means bad usage.
`pick --pr N` records the first route used in `<state>/models/filled.json`.
Every successful `pick` appends to `<state>/models/picks.jsonl`.

A time is `24h`, `90m`, `2d`, or an ISO time. `approve --until` defaults to `AOS_APPROVAL_UNTIL` (24h);
`mark-failed` to `AOS_QUOTA_RETRY` (24h). Classes: quota, not-in-plan, bad-id, disabled.
Other commands: exit 0 done, 1 refused (`<CMD>|refused|<why>`), 2 usage or a failed write.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aos_models as M  # noqa: E402
import aos_picks as P  # noqa: E402


def out(line: str) -> None:
    print(line, flush=True)


def use_arg(a: argparse.Namespace) -> P.Use | None:
    """The `--use` request, or None. Raises P.Usage."""
    extra = [f for f in ("why", "source", "frm", "keep", "scope") if getattr(a, f, None) is not None]
    if getattr(a, "use", None) is None:
        if extra:
            raise P.Usage("--why, --source, --from, --for and --scope go with --use")
        return None
    if not (a.why or "").strip():
        raise P.Usage("--use needs --why \"<the owner's words or your reason>\"")
    if a.source not in P.SOURCES:
        raise P.Usage(f"--use needs --source {'|'.join(P.SOURCES)}")
    if a.source == "owner-relayed" and not (a.frm or "").strip():
        raise P.Usage("--source owner-relayed needs --from <the signature of the seat that relayed it>")
    if a.scope not in (None, "lane", "fleet"):
        raise P.Usage("--scope is lane or fleet")
    return P.Use(P.parse_use(a.use), a.why.strip(), a.source, (a.frm or "").strip(), P.parse_keep(a.keep or "dispatch"),
                 a.scope or "lane")  # fmt: skip


def cmd_pick(a: argparse.Namespace, explain: bool = False) -> int:
    trace: list[str] | None = [] if explain else None
    try:
        use = use_arg(a)
    except P.Usage as e:
        print(f"aos-models.py pick: {e}", file=sys.stderr)
        return 2
    asked = use is not None
    dev = None
    try:
        a.role = P.pick_key(a.role)
        ctx = M.load()
        seat, lane = P.asker()
        if use is None and not explain:
            use = P.kept(ctx, a.role, lane)
        if use is not None:
            default, picked = P.deviate(ctx, a.role, a.pr, use, seat, lane)
            picked.lines.append(P.deviation_line(a.role, default, picked, use))
            dev = (default, use)
        else:
            picked = M.pick(ctx, a.role, a.pr, trace)
    except P.Usage as e:
        print(f"aos-models.py pick: {e}", file=sys.stderr)
        return 2
    except P.Refused as e:
        out(f"PICK|refused|{e}")
        return 1
    except Exception as e:  # noqa: BLE001 - pick never stops a seat: any failure is PICK|self with a note
        kind = M.ROLES[a.role][0]
        out(f"PICK|self|kind={kind}|effort=medium")
        out(f"NOTE|{a.role}: pick failed ({type(e).__name__}: {e}); PICK|self")
        return 0
    for line in trace or []:
        out(line)
    for line in picked.lines:
        out(line)
    if explain:
        return 0
    if asked and use.keep != "dispatch":
        try:
            P.keep(ctx, a.role, use, seat, lane)
        except OSError as e:
            out(f"NOTE|{a.role}: could not keep the override ({e}); it covers this dispatch only")
    if a.pr:
        try:
            M.record_fill(ctx, a.role, a.pr, picked)
        except OSError as e:
            out(f"NOTE|{a.role}: could not record the route for PR {a.pr} ({e})")
    try:
        P.log(ctx, a.role, a.pr, seat, lane, picked, dev)
    except OSError as e:
        out(f"NOTE|{a.role}: could not write the pick log ({e})")
    return 0


def until_arg(raw: str | None, key: str, default: str) -> tuple[str | None, str]:
    """(the expiry, "") or (None, why): a bad time, or one that is not in the future."""
    text = raw or M.setting(key, default)
    t = M.parse_until(text)
    if t is None:
        return None, f"bad time {text}"
    if t <= M.now():
        return None, f"time {text} is in the past"
    return M.fmt(t), ""


def cmd_approve(a: argparse.Namespace) -> int:
    if not a.quote.strip():
        out("APPROVE|refused|no quote: approve only with the owner's answer in this chat")
        return 1
    if a.role not in M.ROLES:
        out(f"APPROVE|refused|unknown role key {a.role}")
        return 1
    ctx = M.load()
    if ctx.machine is None:
        out(f"APPROVE|refused|no usable config.local.json ({ctx.machine_problem or 'missing'}): run /pr-setup-machine")
        return 1
    cat = ctx.catalog
    use = M.canonical(a.model, cat)
    if not M.listed_anywhere(ctx, use):
        out(f"APPROVE|refused|{use} is not reachable on this machine")
        return 1
    entry = M.role_entry(ctx.policy, a.role)
    trace: list[str] = []
    if not M.routes(ctx, use, [v for v in entry.get("via") or [] if isinstance(v, str)], trace):
        why = "; ".join(": ".join(t.split("|", 4)[3:]) for t in trace) or "not on a route this runtime can start"
        out(f"APPROVE|refused|{use} has no usable route here: {why}")
        return 1
    # An approval answers a gap: with none, `pick` would never use it.
    gaps = [ln.split("|")[2].removeprefix("wanted=") for ln in M.pick(ctx, a.role).lines if ln.startswith("GAP|")]
    if not gaps:
        out(f"APPROVE|refused|no gap to approve: pick {a.role} has a route here")
        return 1
    wanted = M.canonical(a.wanted, cat) if a.wanted else gaps[0]
    if wanted not in gaps:
        out(f"APPROVE|refused|no gap for {wanted}: the gaps are {','.join(gaps)}")
        return 1
    rec = {"role": a.role, "wanted": wanted, "use": use, "roleHash": M.role_hash(ctx.policy, a.role),
           "quote": a.quote, "at": M.fmt(M.now())}  # fmt: skip
    if a.machine:
        path = M.local_path(ctx.base)

        def change(d: dict) -> None:
            d.setdefault("approvals", [])
            d["approvals"] = [x for x in d["approvals"] if not (x.get("role") == a.role and x.get("wanted") == wanted)]
            d["approvals"].append(rec)

        M.locked_update(path, change, read=lambda p: M.read_json(p) or {})
        out(f"APPROVE|{a.role}|wanted={wanted}|use={use}|until=machine|file={path}")
        return 0
    until, why = until_arg(a.until, "AOS_APPROVAL_UNTIL", "24h")
    if until is None:
        out(f"APPROVE|refused|{why}")
        return 1
    rec["until"] = until
    path = M.state_path("working.json", ctx.base)

    def change_w(d: dict) -> None:
        M.prune(d)
        d["approvals"] = [x for x in d["approvals"] if not (x.get("role") == a.role and x.get("wanted") == wanted)]
        d["approvals"].append(rec)

    M.locked_update(path, change_w)
    out(f"APPROVE|{a.role}|wanted={wanted}|use={use}|until={until}|file={path}")
    return 0


def cmd_avoid(a: argparse.Namespace) -> int:
    if not a.quote.strip():
        out("AVOID|refused|no quote: avoid only on the owner's words in this chat")
        return 1
    until, why = until_arg(a.until, "", a.until)
    if until is None:
        out(f"AVOID|refused|{why}")
        return 1
    rec = {"harness": a.harness, "until": until, "quote": a.quote, "at": M.fmt(M.now())}
    path = M.state_path("working.json")

    def change(d: dict) -> None:
        M.prune(d)
        d["avoid"] = [x for x in d["avoid"] if x.get("harness") != a.harness] + [rec]

    M.locked_update(path, change)
    out(f"AVOID|{a.harness}|until={until}|file={path}")
    return 0


def cmd_mark_failed(a: argparse.Namespace) -> int:
    until, why = until_arg(a.until, "AOS_QUOTA_RETRY", "24h")
    if until is None:
        out(f"FAILED|refused|{why}")
        return 1
    rec = {"instance": a.instance, "model": a.model, "class": a.cls, "reason": " ".join(a.reason.split())[:300],
           "at": M.fmt(M.now()), "until": until}  # fmt: skip
    path = M.state_path("working.json")

    def change(d: dict) -> None:
        M.prune(d)
        d["failed"] = [x for x in d["failed"] if (x.get("instance"), x.get("model")) != (a.instance, a.model)]
        d["failed"].append(rec)

    M.locked_update(path, change)
    out(f"FAILED|{a.instance}|{a.model}|class={a.cls}|until={until}|file={path}")
    return 0


def cmd_catalog(a: argparse.Namespace) -> int:
    ctx = M.load()
    for mid, e in ctx.catalog.items():
        aliases = ",".join(e.get("aliases") or []) or "-"
        out(f"CATALOG|{mid}|vendor={e.get('vendor') or '?'}|tier={e.get('tier') or '?'}|aliases={aliases}"
            f"|layer={e.get('layer')}|here={'yes' if M.listed_anywhere(ctx, mid) else 'no'}")  # fmt: skip
    return 0


def cmd_lint(a: argparse.Namespace) -> int:
    """A policy draft: errors (exit 1), unknown models, and the roles this machine cannot meet (inform only)."""
    try:
        draft = M.read_json(Path(a.path))
    except M.Bad as e:
        out(f"LINT|error|-|{e}")
        return 1
    if draft is None:
        out(f"LINT|error|-|no file {a.path}")
        return 1
    errs = M.lint_policy(draft)
    for e in errs:
        role, _, what = e.partition(": ")
        out(f"LINT|error|{role}|{what}")
    for n in M.lint_notes(draft):
        role, _, what = n.partition(": ")
        out(f"LINT|note|{role}|{what}")
    ctx = M.load()
    ctx.policy, ctx.policy_problem = draft, ""
    cat = ctx.catalog
    for role, e in (draft.get("roles") or {}).items():
        for m in (e.get("models") or []) if isinstance(e, dict) else []:
            if isinstance(m, str) and m != "@top" and M.canonical(m, cat) not in cat and not M.listed_anywhere(ctx, m):
                out(f"LINT|unknown-model|{role}|{m}: in no catalog and on no instance here")
    if ctx.machine is not None and not errs:
        for role in M.ROLES:
            gaps = [ln for ln in M.pick(ctx, role).lines if ln.startswith("GAP|")]
            for g in gaps:
                out(f"LINT|unmet|{role}|{g}")
    if not errs:
        out("LINT|ok")
    return 1 if errs else 0


def stamp_quota(draft: dict, base: Path) -> None:
    """A quota entry with no `until` would never expire: give it now + AOS_QUOTA_RETRY."""
    until = M.fmt(M.parse_until(M.setting("AOS_QUOTA_RETRY", "24h", base)) or M.now() + M.timedelta(hours=24))
    entries = [u for inst in (draft.get("instances") or {}).values() for u in (inst.get("unusable") or {}).values()]
    entries += [e["unusable"] for es in (draft.get("harnessModels") or {}).values() for e in es if e.get("unusable")]
    for u in entries:
        if u.get("class") == "quota" and not u.get("until"):
            u["until"] = until
        u.setdefault("at", M.fmt(M.now()))


def cmd_save_machine(a: argparse.Namespace) -> int:
    """Write config.local.json from a draft: stamp `discoveredAt`, the pr-skills tag and the role hashes."""
    try:
        draft = json.loads(Path(a.draft).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        out(f"SAVE|refused|draft does not parse: {type(e).__name__}")
        return 1
    if not isinstance(draft, dict):
        out("SAVE|refused|draft is not a JSON object")
        return 1
    for key, kind in (("instances", dict), ("harnessModels", dict), ("options", dict), ("catalog", dict),
                      ("approvals", list)):  # fmt: skip
        if key in draft and not isinstance(draft[key], kind):
            out(f"SAVE|refused|{key} must be a JSON {'object' if kind is dict else 'array'}")
            return 1
    for cid, e in (draft.get("catalog") or {}).items():
        if not isinstance(e, dict) or e.get("tier") not in M.TIERS:
            out(f"SAVE|refused|catalog {cid}: tier must be one of {', '.join(M.TIERS)}")
            return 1
    if errs := M.machine_shape_errors(draft) or M.unusable_errors(draft):
        out(f"SAVE|refused|{errs[0]}")
        return 1
    base = M.here()
    stamp_quota(draft, base)
    policy = None
    try:
        policy = M.read_json(M.config_path(base))
    except M.Bad:
        pass
    draft["schema"] = M.SCHEMA
    draft["discoveredAt"] = M.fmt(M.now())
    if tag := M.lock_tag(base):
        draft["skills"] = tag
    draft["roleHashes"] = {r: M.role_hash(policy, r) for r in M.ROLES}
    path = M.local_path(base)
    if path is None:
        out("SAVE|refused|not in a git checkout")
        return 1
    M.locked_update(path, lambda _old: draft, read=lambda p: {})
    out(f"SAVE|{path}")
    return 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="aos-models.py", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("pick", "explain"):
        p = sub.add_parser(name)
        p.add_argument("role")
        p.add_argument("--pr", default=None)
        if name == "pick":
            p.add_argument("--use", default=None)
            p.add_argument("--why", default=None)
            p.add_argument("--source", default=None)
            p.add_argument("--from", dest="frm", default=None)
            p.add_argument("--for", dest="keep", default=None)
            p.add_argument("--scope", default=None)
    p = sub.add_parser("approve")
    p.add_argument("role")
    p.add_argument("model")
    p.add_argument("--quote", required=True)
    p.add_argument("--wanted", default=None)
    g = p.add_mutually_exclusive_group()
    g.add_argument("--until", default=None)
    g.add_argument("--machine", action="store_true")
    p = sub.add_parser("avoid")
    p.add_argument("harness")
    p.add_argument("--until", required=True)
    p.add_argument("--quote", required=True)
    p = sub.add_parser("mark-failed")
    p.add_argument("instance")
    p.add_argument("model")
    p.add_argument("--class", dest="cls", required=True, choices=M.CLASSES)
    p.add_argument("--reason", required=True)
    p.add_argument("--until", default=None)
    sub.add_parser("catalog")
    p = sub.add_parser("lint")
    p.add_argument("path")
    p = sub.add_parser("save-machine")
    p.add_argument("draft")
    a = ap.parse_args(argv)
    if a.cmd == "pick":
        return cmd_pick(a)
    if a.cmd == "explain":
        return cmd_pick(a, explain=True)
    try:
        return {"approve": cmd_approve, "avoid": cmd_avoid, "mark-failed": cmd_mark_failed, "catalog": cmd_catalog,
                "lint": cmd_lint, "save-machine": cmd_save_machine}[a.cmd](a)  # fmt: skip
    except (OSError, M.Bad) as e:
        out(f"{a.cmd.upper()}|error|{type(e).__name__}: {e}")
        return 2


if __name__ == "__main__":
    import aos_env

    with aos_env.invocation("models"):
        sys.exit(main(sys.argv[1:]))
