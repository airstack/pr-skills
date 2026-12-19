"""Optional append-only planning issue, selected per repository in local Git config."""

import subprocess
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from time import time
from uuid import uuid4

import click

from aos.forge import ForgeError
from aos.observe import trace

from . import board_templates, decisions
from .cache import Cache
from .context import actor, forge
from .runtime import action

_BOARD = "<!-- scoped-board:v1 -->"
_NUMBER = click.IntRange(1, 2147483647)


def _config(api, number=None):
    client = api.client
    identity = f"{client.host}/{client.repo.casefold()}"
    key = "aos.scopedBoard" + sha256(identity.encode()).hexdigest()
    args = ["--get", key] if number is None else [key, f"{api.repository.id} {number}"]
    try:
        result = subprocess.run(
            ["git", "config", "--local", "--no-includes", *args],
            cwd=client.root,
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
        if number is None and result.returncode == 1:
            return None
        result.check_returncode()
        if number is None:
            repo, issue = result.stdout.split()
            return repo, _NUMBER.convert(issue, None, None)
    except (OSError, subprocess.SubprocessError, ValueError, click.BadParameter) as exc:
        raise ForgeError("Cannot access the local board setting.") from exc


def _issue(api, number):
    item = api.issue(number)
    if item.number != number or item.body.splitlines()[:1] != [_BOARD]:
        raise ForgeError(
            "Expected a dedicated scoped board issue. Inspect with aos issue view "
            + str(number)
        )
    return item


def _cache(api, repo):
    return Cache.for_checkout(api.client.root, f"{api.client.host}/{repo}")


def _local(cache):
    raw = (cache.routing("local-deferrals") or {}).get("records", [])
    if not isinstance(raw, list):
        return []
    result = []
    for row in raw:
        try:
            if decisions.validate(row)["action"] == "defer" and row["until"] > time():
                result.append(row)
        except ValueError:
            continue
    return result


def snapshot(api, *, include_local=True):
    result = {
        "configured": True,
        "complete": False,
        "records": [],
        "conflicts": [],
        "warnings": [],
    }
    cache = None
    try:
        config = _config(api)
        if config is None:
            result.update(configured=False, complete=True)
            cache = _cache(api, api.repository.id)
        else:
            repo, number = config
            cache = _cache(api, repo)
            result["number"] = number
            if repo != api.repository.id:
                raise ForgeError("Repository identity changed. Check board setup.")
            _issue(api, number)
            comments = api.comments(number)
            result.update(decisions.replay(comments.items))
            result["complete"] &= comments.complete
    except ForgeError as exc:
        result["warnings"].append(str(exc))
    if cache and result.get("number"):
        key = f"board/{result['number']}"
        if result["complete"]:
            cache.save_routing(key, {"records": result["records"], "at": int(time())})
        else:
            previous = cache.routing(key) or {}
            rows = previous.get("records")
            if isinstance(rows, list):
                try:
                    known = {decisions.validate(r)["id"]: r for r in rows}
                    known.update((r["id"], r) for r in result["records"])
                    result.update(
                        records=list(known.values()), last_known=previous.get("at")
                    )
                except ValueError:
                    result["warnings"].append("Invalid cached board.")
    if not result["complete"]:
        result["warnings"].append(
            "Board incomplete. Pause status uncertain. Alert supervisor and retry aos report --fleet."
        )
    if include_local and cache and (local := _local(cache)):
        remote = {r["id"] for r in result["records"]}
        result["records"].extend(r for r in local if r["id"] not in remote)
        result["warnings"].append("Local deferrals apply only to this checkout.")
    return result


def append(api, record):
    state = snapshot(api, include_local=False)
    try:
        row = decisions.prepare(
            record, state["records"], time(), actor().get("agent", "unknown")
        )
    except ValueError as exc:
        return {"recorded": False, "warnings": [str(exc)]}
    result = {"recorded": False, "handoff": row, "warnings": state["warnings"]}
    for observed in state["records"]:
        if observed["id"] == row["id"]:
            result["recorded"] = row == observed
            if not result["recorded"]:
                result["warnings"].append(
                    "Decision ID already used for different fields."
                )
            return result
    if not state["configured"]:
        result["warnings"].append(
            "No board configured. Share the handoff directly or run aos board init."
        )
    elif state.get("number"):
        try:
            number = state["number"]
            if _config(api) != (api.repository.id, number):
                raise ForgeError("Board selection changed.")
            issue = _issue(api, number)
            marker = decisions.encode(row)
            body = board_templates.publication(api.client.root, marker, row)
            outcome = api.comment(issue, body, marker=marker)
            result.update(
                recorded=outcome.state == "observed",
                state=outcome.state,
                inspection=outcome.inspection,
                url=outcome.identity,
            )
            if result["recorded"] and state["complete"]:
                # Preserve a just-observed pause even if the next read fails.
                _cache(api, repo=api.repository.id).save_routing(
                    f"board/{number}",
                    {"records": [*state["records"], row], "at": int(time())},
                )
                trace.event(
                    "board.committed",
                    action=row.get("action", "unknown"),
                    outcome="committed",
                )
            if not result["recorded"]:
                trace.event(
                    "board.write",
                    action=row.get("action", "unknown"),
                    outcome=outcome.state,
                )
                result["warnings"].append(
                    f"{outcome.state} {outcome.reason or ''}. Inspect with {outcome.inspection}"
                )
        except ForgeError as exc:
            result["warnings"].append(str(exc))
    if row["action"] == "defer":
        try:
            config = _config(api)
            cache = _cache(api, config[0] if config else api.repository.id)
            rows = [r for r in _local(cache) if r["subject"] != row["subject"]]
            if result["recorded"]:
                if not cache.save_routing("local-deferrals", {"records": rows}):
                    result["warnings"].append(
                        "Could not clear earlier local deferrals."
                    )
                return result
            result["local"] = cache.save_routing(
                "local-deferrals", {"records": [*rows, row]}
            )
        except ForgeError:
            result["local"] = False
        if result["recorded"]:
            result["warnings"].append("Could not clear earlier local deferrals.")
        elif result["local"]:
            result["warnings"].append("Deferred locally only.")
        else:
            result["warnings"].append("Deferral unsaved.")
            dependencies = "".join(f" --depends {n}" for n in row.get("depends", []))
            result["next"] = (
                f"aos watch --pr {row['pr']} --defer-until {row['until']}{dependencies}"
            )
    return result


@action("board.setup", write=True)
@click.argument("number", type=_NUMBER)
def setup(number):
    """Select a dedicated scoped board in this clone."""
    api = forge()
    issue = _issue(api, number)
    _config(api, number)
    return {
        "configured": True,
        "number": number,
        "url": issue.url,
        "next": "aos report --fleet",
    }


@action("board.init", write=True)
def init():
    """Create a dedicated scoped planning issue and select it locally."""
    api = forge()
    if _config(api):
        return snapshot(api)
    marker = f"<!-- scoped-creation {uuid4().hex} -->"
    body = board_templates.publication(api.client.root, f"{_BOARD}\n{marker}")
    outcome = api.create_issue("Scoped work decisions", body, marker=marker)
    if outcome.state != "observed":
        return {
            "configured": False,
            "state": outcome.state,
            "inspection": outcome.inspection,
            "reason": outcome.reason,
        }
    try:
        number = _NUMBER.convert(
            outcome.identity.rstrip("/").split("/")[-1], None, None
        )
        return setup.callback(number)
    except (ForgeError, click.BadParameter):
        return {
            "configured": False,
            "url": outcome.identity,
            "warnings": ["Issue created. Select it with aos board setup ISSUE."],
        }


def _scope(fn):
    fn = click.option("--lane")(fn)
    fn = click.option("--issue", "issues", multiple=True, type=_NUMBER)(fn)
    fn = click.option("--pr", type=_NUMBER)(fn)
    return click.option("--fleet", is_flag=True)(fn)


def _timed(fn):
    return click.option("--until", help="UTC HH:MMZ or an ISO timestamp with offset.")(
        fn
    )


def _deadline(value, seconds):
    now = datetime.now(UTC)
    if not value:
        return int(now.timestamp()) + seconds
    try:
        if len(value) == 6 and value.endswith("Z"):
            stamp = datetime.combine(
                now.date(), datetime.strptime(value, "%H:%MZ").time(), UTC
            )
            if stamp <= now:
                stamp += timedelta(days=1)
        else:
            stamp = datetime.fromisoformat(value)
            if not stamp.tzinfo or stamp <= now:
                raise ValueError
        return int(stamp.timestamp())
    except (ValueError, OverflowError) as exc:
        raise click.BadParameter(
            "Use a future time such as 18:00Z or an ISO timestamp with offset."
        ) from exc


def _save(kind, *, fleet=False, issues=(), depends=(), **fields):
    targets = sum(
        bool(x) for x in (fleet, issues, fields.get("pr"), fields.get("lane"))
    )
    if kind not in ("plan", "group") and targets != 1:
        raise click.UsageError(
            "Choose one of --fleet, --lane, --pr or repeated --issue."
        )
    if issues:
        fields["issues"] = sorted(set(issues))
    if depends:
        fields["depends"] = sorted(set(depends))
    if "until" in fields:
        fields["until"] = _deadline(fields["until"], 900 if kind == "defer" else 3600)
    if kind == "drain":
        fields["review_at"] = fields["until"] + 3600
    result = append(forge(), dict(action=kind, **fields))
    if fields.get("until"):
        result["until_utc"] = datetime.fromtimestamp(fields["until"], UTC).isoformat()
    if kind == "resume":
        result["delivery"] = (
            "Process receipt unknown. Check coverage with aos report --fleet."
        )
    if kind in ("release", "handoff"):
        result["warnings"].append(
            "Check for overlapping edits and unpublished work with the previous assignee."
        )
    result.setdefault("next", "aos report --fleet")
    return result


def _plan(kind):
    @action("board." + kind, write=True)
    @click.argument("issues", nargs=-1, required=True, type=_NUMBER)
    @click.option("--pr", type=_NUMBER)
    @click.option("--lane")
    @click.option("--priority", type=click.IntRange(0))
    @click.option("--depends", multiple=True, type=_NUMBER)
    def command(**fields):
        """Plan related issues. Repeat --depends for prerequisite PRs."""
        return _save(kind, **fields)

    return command


def _assignment(kind):
    @action("board." + kind, write=True)
    @_scope
    @click.option("--role", default="owner")
    @click.option("--owner", required=True, help="Public alias.")
    @_timed
    def command(**fields):
        """Delegate responsibility. The progress deadline defaults to one hour from now."""
        return _save(kind, **fields)

    return command


@action("board.release", write=True)
@_scope
@click.option("--role", default="owner")
def release(**fields):
    """Release one responsibility."""
    return _save("release", **fields)


@action("board.priority", write=True)
@_scope
@click.argument("priority", type=click.IntRange(0))
def priority(**fields):
    """Set priority. Zero is highest."""
    return _save("priority", **fields)


def _freeze(kind):
    @action("board." + kind, write=True)
    @_scope
    @_timed
    @click.option("--condition", default="confirmation", help="Public condition code.")
    @click.option("--user", is_flag=True, help="Reflects a user instruction.")
    def command(**fields):
        """Set a review deadline or drain cutoff. Expiry never resumes work."""
        return _save(kind, **fields)

    return command


@action("board.resume", write=True)
@_scope
@click.option("--reason", required=True)
def resume(reason, **fields):
    """Request resume. The private reason stays local."""
    if not reason.strip():
        raise click.UsageError("Provide a reason.")
    result = _save("resume", **fields)
    if result["recorded"]:
        api = forge()
        cache = _cache(api, api.repository.id)
        result["reason_saved_locally"] = cache.save_receipt(
            result["handoff"]["id"], {"reason": reason}
        )
    return result


@action("board.defer", write=True)
@click.option("--pr", required=True, type=_NUMBER)
@click.option("--depends", multiple=True, type=_NUMBER)
@_timed
def defer(**fields):
    """Reconsider at predecessor completion or reminder, whichever comes first."""
    return _save("defer", **fields)


@action("board.ruling", write=True)
@_scope
@click.argument("topic")
@click.option("--owner", required=True)
@click.option("--default", required=True)
@click.option("--decision")
@_timed
def ruling(**fields):
    """Record a judgment or pending question using public codes."""
    return _save("ruling", **fields)


ACTIONS = [
    board_templates.preview,
    init,
    setup,
    _plan("plan"),
    _plan("group"),
    _assignment("assign"),
    _assignment("handoff"),
    release,
    priority,
    _freeze("hold"),
    _freeze("pause"),
    _freeze("drain"),
    resume,
    defer,
    ruling,
]
