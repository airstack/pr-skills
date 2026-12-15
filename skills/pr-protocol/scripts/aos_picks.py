"""aos_picks.py — `pick --use`: a recorded deviation from the default `pick` gives (#125), and the pick log.

`pick` gives the default. A seat may start an agent on another model, effort or harness when the owner asked for it
(`--source owner`, or `owner-relayed` with `--from <signature>`), or for a reason it can state in one line
(`--source seat`), within the limits below. `pick --use` resolves the route as usual, prints the `PICK|` lines with
the override and a `NOTE|deviation|…` line, records the used route in filled.json, and appends to the pick log.

Limits by source:
  owner, owner-relayed  any change, any `--for` and `--scope`
  seat                  lower the effort any amount, or raise it one step, for one dispatch. A model or harness
                        change, a raise of more than one step, `--for sitting|until=`, `--scope fleet`, a `need: all`
                        change that leaves fewer distinct models, or one that breaks `differFrom`: refused (exit 1).
                        A seat with no signature cannot use it.
Kept overrides (`--for sitting` = AOS_APPROVAL_UNTIL from now, default 24h; `--for until=<time>`) live in
working.json `overrides`, bound to `role_hash()` like an approval, for the asking seat's lane (`--scope lane`, the
default; refused when the seat has no lane) or every lane (`--scope fleet`). A later `pick` of that role in scope
applies it and prints the same `NOTE|deviation|` line.

The pick log, `<state>/models/picks.jsonl` (gitignored), gets one JSON line per `pick`: `at`, `role`, `pr`, `lane`,
`seat`, `lines`, and `kind` (`policy`, `fallback`, `approval` or `deviation`). A deviation adds `default`, `used`,
`source`, `from`, `why`, `for` and `scope`. The default is what `pick` printed then: a fallback is not a deviation.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, replace
from pathlib import Path

import aos_models as M

USE_KEYS = ("model", "effort", "harness", "replace")
SOURCES = ("owner", "owner-relayed", "seat")
LOG = "picks.jsonl"
# The role key's skill, as pick_role names a transcript; a read on pr-reviewer is review-reader or
# security-reader. A role with no skill (council, security-slice, reader) cannot be matched to a session.
REPORT_SKILL = {**{r: s for r, (_, s) in M.ROLES.items() if s}, "security-reader": "pr-reviewer"}


class Usage(Exception):
    """A malformed `--use` command: exit 2."""


class Refused(Exception):
    """An invalid role or a forbidden deviation: exit 1."""


def pick_key(name: str) -> str:
    """Resolve a unique role before reading policy or recording a pick (#172)."""
    if name in M.ROLES:
        return name
    roles = [role for role, skill in REPORT_SKILL.items() if skill == name]
    if len(roles) == 1:
        return roles[0]
    if roles:
        raise Refused(f"ambiguous skill {name}. Use {' or '.join(roles)}")
    safe = name if name.isprintable() and "|" not in name else ascii(name).replace("|", r"\x7c")
    raise Refused(f"unknown role key {safe}. Use one of {', '.join(M.ROLES)}")


@dataclass
class Use:
    fields: dict
    why: str
    source: str
    frm: str = ""
    keep: str = "dispatch"  # dispatch, sitting, or an ISO time
    scope: str = "lane"


def parse_use(text: str) -> dict:
    """`model=<id>,effort=<e>,harness=<h>,replace=<model>` as a dict. Raises Usage."""
    out: dict = {}
    for part in [p for p in (text or "").split(",") if p.strip()]:
        key, eq, val = part.partition("=")
        key, val = key.strip(), val.strip()
        if not eq or key not in USE_KEYS or not val:
            raise Usage(f"--use: {part.strip()!r} is not one of {', '.join(k + '=<value>' for k in USE_KEYS)}")
        if key in out:
            raise Usage(f"--use: {key} given twice")
        out[key] = val
    if not out or set(out) == {"replace"}:
        raise Usage("--use needs model=, effort= or harness=")
    if "effort" in out and out["effort"] not in M.EFFORTS:
        raise Usage(f"--use: effort must be one of {', '.join(M.EFFORTS)}")
    if "replace" in out and "model" not in out:
        raise Usage("--use: replace= goes with model=")
    return out


def parse_keep(text: str) -> str:
    """`dispatch`, `sitting` or `until=<time>` → "dispatch", "sitting" or the expiry. Raises Usage."""
    if text in ("dispatch", "sitting"):
        return text
    if text.startswith("until="):
        t = M.parse_until(text.removeprefix("until="))
        if t is None or t <= M.now():
            raise Usage(f"--for {text}: not a time in the future")
        return M.fmt(t)
    raise Usage("--for is dispatch, sitting or until=<time>")


def asker(env=None) -> tuple[str, str]:
    """(signature, lane) of the seat that runs `pick`: the identity record under T3, else AOS_AGENT; the lane from
    the record, else AOS_LANE. "" for either when unknown."""
    import aos_seats

    e = dict(os.environ if env is None else env)
    try:
        rec = aos_seats.identity(e)
    except Exception:  # noqa: BLE001 - fail open: no record
        rec = {}
    agent = e.get("AOS_AGENT") or rec.get("agent") or ""
    lane = rec.get("lane") or e.get("AOS_LANE") or ""
    return agent, lane


def label(picked: M.Picked) -> str:
    """`<model>:<effort>`, `+` between the lines of a need-all pick."""
    models = picked.models or ["-"]
    return "+".join(f"{m}:{picked.effort or '-'}" for m in models)


def _entry_for(ctx: M.Ctx, role: str, default: M.Picked, f: dict) -> dict:
    entry = dict(M.role_entry(ctx.policy, role)) if role in M.ROLES else dict(M.BUILTIN_ENTRY)
    if "effort" in f:
        entry["effort"] = f["effort"]
    need = entry.get("need", "first")
    if "model" in f:
        cat = ctx.catalog
        if need == "all" and M.ROLES.get(role, ("seat",))[0] == "read":
            if "replace" not in f:
                raise Usage(f"{role} is need: all: a model change names the line it replaces (replace=<model>)")
            gone = M.canonical(f["replace"], cat)
            lines = [M.canonical(m, cat) for m in default.models]
            if gone not in lines:
                raise Usage(f"replace={f['replace']}: no line of pick {role} is on that model ({', '.join(lines)})")
            entry["models"] = [M.canonical(f["model"], cat) if m == gone else m for m in lines]
        else:
            entry["models"] = [M.canonical(f["model"], cat)]
    if "harness" in f:
        if need == "all" and M.ROLES.get(role, ("seat",))[0] == "read":
            raise Usage(f"{role} is need: all: harness= is for need-first roles")
        entry["via"] = [f["harness"]] + [v for v in entry.get("via") or [] if v != f["harness"]]
    return entry


def _on_harness(ctx: M.Ctx, picked: M.Picked, h: str) -> bool:
    r = picked.first
    if r is None:
        return picked.self_pick and h in (ctx.harness, M.own_instance(ctx))
    if r.kind == "t3":
        inst = M._instances(ctx).get(r.where, {})
        return M.names_instance(h, r.where, inst)
    return r.where == h


def check_limits(ctx: M.Ctx, role: str, pr: str | None, use: Use, default: M.Picked, used: M.Picked,
                 seat: str, lane: str) -> list[str]:  # fmt: skip
    """The notes a deviation adds. Raises Refused for a change the source may not make."""
    notes: list[str] = []
    f = use.fields
    if use.source == "seat":
        if not seat:
            raise Refused("--source seat needs your signature (AOS_AGENT, or the identity record)")
        if "model" in f or "harness" in f:
            raise Refused("a model or harness change needs the owner (--source owner or owner-relayed)")
        if use.keep != "dispatch" or use.scope != "lane":
            raise Refused(
                "a seat's own reason covers one dispatch: --for sitting|until= and --scope fleet need the owner"
            )
        if "effort" in f and default.effort in M.EFFORTS:
            up = M.EFFORTS.index(f["effort"]) - M.EFFORTS.index(default.effort)
            if up > 1:
                raise Refused(f"a seat may raise the effort one step ({default.effort} → "
                              f"{M.EFFORTS[M.EFFORTS.index(default.effort) + 1]}); more needs the owner")  # fmt: skip
    if use.keep != "dispatch" and use.scope == "lane" and not lane:
        raise Refused("no lane for this seat (identity --lane, or AOS_LANE): use --scope fleet or --for dispatch")
    if "model" in f and len(default.models) > 1:
        before, after = len(set(default.models)), len(set(used.models))
        if after < before:
            if use.source == "seat":
                raise Refused(f"need: all would run {after} distinct models, not {before}")
            notes.append(f"NOTE|{role}: need: all now runs {after} distinct models, not {before} (#91)")
    entry = M.role_entry(ctx.policy, role) if role in M.ROLES else {}
    diff = entry.get("differFrom")
    if diff and pr and used.models and isinstance(ctx.filled, dict):
        rec = ctx.filled.get(f"{pr}/{diff}")
        rv = rec.get("vendor") if isinstance(rec, dict) else ""
        cat = ctx.catalog
        now_v = M.vendor(used.models[0], cat)
        was_v = M.vendor(default.models[0], cat) if default.models else ""
        if rv and now_v == rv and was_v != rv:
            if use.source == "seat":
                raise Refused(f"{used.models[0]} breaks differFrom {diff} on PR {pr} ({rv})")
            notes.append(f"NOTE|differ-broken|role={role}|differFrom={diff}|pr={pr}|vendor={rv}")
    return notes


def deviate(ctx: M.Ctx, role: str, pr: str | None, use: Use, seat: str, lane: str) -> tuple[M.Picked, M.Picked]:
    """(default, used). Raises Usage or Refused."""
    default = M.pick(ctx, role, pr)
    f = use.fields
    if ctx.machine is None and ("model" in f or "harness" in f):
        want = f.get("model") or (default.models[0] if default.models else "self")
        used = M.Picked([f"GAP|{role}|wanted={want}|candidates=none|ask=owner",
                         f"NOTE|{role}: no config.local.json: a model or harness change cannot resolve a route here"
                         " (run /pr-setup-machine)"], effort=f.get("effort") or default.effort, models=[want])  # fmt: skip
        return default, used
    entry = _entry_for(ctx, role, default, f)
    roles = dict((ctx.policy or {}).get("roles") or {})
    roles[role] = entry
    ctx2 = replace(ctx, policy={**(ctx.policy or {"schema": M.SCHEMA}), "roles": roles})
    used = M.pick(ctx2, role, pr)
    if "harness" in f and not _on_harness(ctx2, used, f["harness"]):
        model = used.models[0] if used.models else f.get("model", "-")
        used = M.Picked([f"GAP|{role}|wanted={model}|candidates=none|ask=owner|harness={f['harness']}",
                         f"NOTE|{role}: no route to {model} on {f['harness']} here"],
                        effort=used.effort, models=[model])  # fmt: skip
    used.lines = (
        [ln for ln in used.lines if not ln.startswith("NOTE|")]
        + check_limits(ctx, role, pr, use, default, used, seat, lane)
        + [ln for ln in used.lines if ln.startswith("NOTE|")]
    )
    return default, used


def deviation_line(role: str, default: M.Picked, used: M.Picked, use: Use) -> str:
    line = f"NOTE|deviation|role={role}|default={label(default)}|used={label(used)}|source={use.source}"
    if use.frm:
        line += f"|from={use.frm}"
    if use.keep != "dispatch":
        line += f"|for={use.keep}|scope={use.scope}"
    return line


# --- kept overrides ---------------------------------------------------------------------------------------------


def keep(ctx: M.Ctx, role: str, use: Use, seat: str, lane: str) -> None:
    until = use.keep if use.keep != "sitting" else M.fmt(
        M.parse_until(M.setting("AOS_APPROVAL_UNTIL", "24h", ctx.base)) or M.now())  # fmt: skip
    rec = {"role": role, "use": use.fields, "source": use.source, "from": use.frm, "why": use.why,
           "for": "sitting" if use.keep == "sitting" else "until", "until": until, "seat": seat or "-",
           "lane": "*" if use.scope == "fleet" else lane, "roleHash": M.role_hash(ctx.policy, role),
           "at": M.fmt(M.now())}  # fmt: skip

    def change(d: dict) -> None:
        M.prune(d)
        kept = [o for o in d.get("overrides") or [] if isinstance(o, dict) and M.active(o) and o.get("until")]
        d["overrides"] = [o for o in kept if not (o.get("role") == role and o.get("lane") == rec["lane"])] + [rec]

    M.locked_update(M.state_path("working.json", ctx.base), change)


def kept(ctx: M.Ctx, role: str, lane: str) -> Use | None:
    """The newest kept override for this role in this lane (or the fleet) that still stands."""
    h = M.role_hash(ctx.policy, role)
    found = [o for o in ctx.working.get("overrides") or [] if isinstance(o, dict) and o.get("role") == role
             and o.get("roleHash") == h and M.active(o, ctx.at) and o.get("until")
             and (o.get("lane") == "*" or (lane and o.get("lane") == lane))]  # fmt: skip
    if not found:
        return None
    o = found[-1]
    return Use(dict(o.get("use") or {}), str(o.get("why") or ""), str(o.get("source") or "owner"),
               str(o.get("from") or ""), "sitting" if o.get("for") == "sitting" else str(o.get("until")),
               "fleet" if o.get("lane") == "*" else "lane")  # fmt: skip


# --- the log ----------------------------------------------------------------------------------------------------


def kind_of(picked: M.Picked) -> str:
    if any("(approved " in ln for ln in picked.lines):
        return "approval"
    return "fallback" if picked.fallback else "policy"


def log(ctx: M.Ctx, role: str, pr: str | None, seat: str, lane: str, picked: M.Picked,
        dev: tuple[M.Picked, Use] | None = None) -> None:  # fmt: skip
    rec = {"at": M.fmt(M.now()), "role": role, "pr": pr or "-", "lane": lane or "-", "seat": seat or "-",
           "lines": [ln for ln in picked.lines if ln.startswith(("PICK|", "GAP|", "NOTE|"))],
           "kind": "deviation" if dev else kind_of(picked)}  # fmt: skip
    if dev:
        default, use = dev
        rec |= {"default": label(default), "used": label(picked), "source": use.source, "from": use.frm or "-",
                "why": use.why, "for": use.keep, "scope": use.scope}  # fmt: skip
    path = M.state_path(LOG, ctx.base)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(rec, separators=(",", ":")) + "\n")


def read_log(base: Path | None = None) -> list[dict]:
    """Every record of the pick log; a line that does not parse is skipped."""
    path = M.state_path(LOG, base)
    out = []
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for ln in lines:
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if isinstance(rec, dict):
            out.append(rec)
    return out


# --- the reports: which session a pick started (#120, #125) ------------------------------------------------------

MATCH_S = 900  # a seat or read starts within 15 minutes of the pick that named it


def printed(rec: dict) -> tuple[list[str], str]:
    """The models and the effort of the `PICK|` lines a log record holds. A `PICK|self` line is the asking seat's
    own model (from its signature), or "self"."""
    import re

    models, effort = [], ""
    for ln in rec.get("lines") or []:
        if not ln.startswith("PICK|") or ln.startswith("PICK|refused"):
            continue
        m = re.search(r"\|model=([^|]+)", ln)
        own = re.search(r"\[[^|\]]+\|([^:\]]+)", str(rec.get("seat") or ""))
        models.append(m.group(1) if m else (own.group(1) if own else "self"))
        e = re.search(r"\|(?:effort|opt\.effort|opt\.reasoning_effort)=([a-z]+)", ln)
        effort = effort or (e.group(1) if e else "")
    return models, effort


def at_of(rec: dict):
    return M.parse_time(rec.get("at"))


def candidates(records: list[dict], skill: str, first) -> list[dict]:
    """The pick records for a role on `skill` made in the MATCH_S before a session's first turn, oldest first."""
    skill = {"pr-review-subagent": "pr-reviewer", "pr-review-owner": "pr-owner"}.get(skill, skill)
    low = first - M.timedelta(seconds=MATCH_S)
    found = [r for r in records if REPORT_SKILL.get(str(r.get("role"))) == skill and (t := at_of(r)) is not None
             and low <= t <= first]  # fmt: skip
    return sorted(found, key=at_of)


def route_of(rec: dict) -> tuple[list[str], str]:
    """The models and the effort a record names. A deviation record names its `used` route (`<model>:<effort>`, `+`
    between models); a record without one falls back to its `PICK|` lines."""
    used = str(rec.get("used") or "") if rec.get("kind") == "deviation" else ""
    if used and used != "-":
        parts = [p.rsplit(":", 1) for p in used.split("+")]
        models = [p[0] for p in parts if p[0] not in ("", "-")]
        effort = next((p[1] for p in parts if len(p) == 2 and p[1] not in ("", "-")), "")
        return models, effort
    return printed(rec)


def fits(rec: dict, model: str, effort: str) -> bool:
    """The session ran the model and the effort the record names. A side the record or the session leaves blank
    fits anything."""
    models, want = route_of(rec)
    if models and not any(same_model(m, model) for m in models):
        return False
    return not (want and effort and want != effort)


def match_picks(records: list[dict], sessions: list[tuple]) -> dict:
    """Pair each session with the pick record that started it (#143). `sessions` holds `(key, skill, first, model,
    effort)`. In order of first turn, a session takes the newest record that fits it and that no earlier session
    took, else the newest record that fits it. With no record that fits, it takes the newest record: the caller
    reports that pair as unrecorded. Returns `{key: record}`; a session with no record in its window is absent."""
    taken: set[int] = set()
    out = {}
    for key, skill, first, model, effort in sorted(sessions, key=lambda s: s[2]):
        found = candidates(records, skill, first)
        if not found:
            continue
        fitting = [r for r in found if fits(r, model, effort)]
        free = [r for r in fitting if id(r) not in taken]
        rec = (free or fitting or found)[-1]
        if fitting:  # a fallback pair did not start the session: a later session that fits the record may take it
            taken.add(id(rec))
        out[key] = rec
    return out


def same_model(wanted: str, ran: str) -> bool:
    """A model id from a pick and the model a transcript names: one holds the other (`claude-opus-5-5`,
    `claude-opus-5-5[1m]`). "self" matches anything."""
    if wanted in ("", "self", "-") or not ran:
        return True
    return wanted in ran or ran in wanted
