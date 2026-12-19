"""Publish attributed review starts and verdicts for the revision actually read."""

from concurrent.futures import ThreadPoolExecutor
from functools import cache
from hashlib import sha256
from shlex import join

import click

from aos.forge import Client, ForgeError, GitHub
from aos.native import accounts
from aos.native.accounts import trusted
from aos.native.attribution import tag_fields
from aos.native.t3 import public_actor
from aos.observe import trace

from .context import actor, current_account, forge
from .diff import PUBLIC, SHA, commits, delta, diff
from .evidence import summary
from .policy import review_issues
from .review_history import review_summary
from .runtime import action, checkout
from .signature import identity, signed


def _read(api, number, *, person=None, pr=None, lookup_viewer=False):
    # Join all workers before review_summary can fork to evaluate policy.
    # Defer viewer errors until a decision actually depends on the account.
    with ThreadPoolExecutor(max_workers=4) as pool:
        native = trace.submit(pool, api.reviews, number)
        discussion = trace.submit(pool, api.comments, number)
        viewer = trace.submit(pool, api.viewer) if lookup_viewer else None
        hints = None
        if person is not None and trusted(checkout()) is not None:
            hints = trace.submit(pool, public_actor, person)
        if pr is None:
            pr = api.pull(number)
        comments = discussion.result()
        if hints is not None:
            person.update(hints.result())
    state = review_summary(api, pr, comments.items, reviews=native.result())
    if not comments.complete:
        state["signoff"] = state["complete"] = False
    return pr, state, comments, viewer.result if viewer else cache(api.viewer)


def _publish(api, pr, person, fields, message, event=None, *, history, viewer=None):
    config = trusted(checkout())
    settings = (config or {}).get("signatures", {})
    if not isinstance(settings, dict):
        settings = {}
    if config is None:
        click.echo(
            "Signature settings unavailable. Optional attribution omitted.", err=True
        )
    if settings.get("contributors") is False or config is None:
        fields.pop("contributors", None)
    signature = tag_fields(config, person)
    marker = (
        "<!-- aos v2 "
        + " ".join(f"{k}={v}" for k, v in fields.items() if v)
        + " "
        + signature
        + " -->"
    )
    body = signed(marker + "\n" + message, identity(config, person)["signature"])
    for previous in reversed(history):
        if (
            previous.get("agent") != person["agent"]
            or previous.get("action") != fields["action"]
        ):
            continue
        if (
            previous["coverage"] == "declared"
            and previous["native"] == bool(event)
            and previous["digest"] == sha256(body.strip().encode()).hexdigest()
            and previous["author"] == (viewer or api.viewer)()
        ):
            return previous["url"]
        break
    result = (
        api.review(pr, event, body, marker=marker)
        if event
        else api.comment(pr, body, marker=marker)
    )
    if result.state != "observed":
        raise click.ClickException(
            f"{result.state} {result.reason or ''}. Inspect with {result.inspection}"
        )
    return result.identity


def _routes():
    if current_account():
        return {}
    try:
        return accounts.github_mapping(trusted(checkout()) or {}) or {}
    except accounts.AccountError as exc:
        raise click.ClickException(str(exc)) from None


def _publication(api, mapping, kind, person, viewer):
    """Bind all writes and viewer checks to the resolved review requirement."""
    role = "pr-security-reviewer" if "security" in kind else "pr-reviewer"
    person["skill"] = role
    roles = mapping.get("roles", {})
    login = roles.get(role, roles.get("pr-reviewer", mapping.get("default")))
    if login:
        previous = api.client
        try:
            env = accounts.resolve(
                {"forge": {"accounts": {"github": mapping}}},
                "gh",
                host=previous.host,
                trusted_role=role if role in roles else "pr-reviewer",
            )
        except accounts.AccountError as exc:
            raise click.ClickException(str(exc)) from None
        api = GitHub(
            Client(
                previous.root,
                previous.host,
                previous.repo,
                dry_run=previous.dry_run,
                account_env=env,
            )
        )
        viewer = cache(api.viewer)
        actual = viewer()
        if not actual or actual.casefold() != login.casefold():
            raise click.ClickException(
                "GitHub reviewer login does not match configured account."
            )
        trace.event("review.account", github_login=actual)
    return api, viewer


def _reader(agent, kind):
    person = actor()
    person["agent"] = agent or person.get("agent") or "unknown"
    person["skill"] = "pr-security-reviewer" if "security" in kind else "pr-reviewer"
    if not PUBLIC.fullmatch(person["agent"]) or not all(
        PUBLIC.fullmatch(k) for k in kind
    ):
        raise click.BadParameter("Supply public aliases for --agent and --kind")
    return person


def _options(fn):
    fn = click.option(
        "--new",
        is_flag=True,
        help="Publish again even if the last matching action was observed.",
    )(fn)
    fn = click.option(
        "--kind", multiple=True, help="Review requirement. Repeat for shared coverage."
    )(fn)
    fn = click.option(
        "--agent", help="Public participant alias. Defaults to AOS_PUBLIC_AGENT."
    )(fn)
    return click.argument("number", type=click.IntRange(min=1))(fn)


@action("pr.reviews", write=False)
@click.argument("number", type=click.IntRange(min=1))
def reviews(number):
    """Show submitted revisions, active readers, findings and signoff."""
    trace.work("pr", number, observed=True)
    api = forge()
    pr, state, _, _ = _read(api, number)
    return {
        "pr": number,
        "head": pr.head,
        **state,
        "next": f"aos pr diff {number} --reviewer-changes",
    }


@action("pr.review", write=True)
@_options
@click.option(
    "--cold", is_flag=True, help="Declare a fresh full read without prior involvement."
)
@click.option(
    "--follow-up",
    is_flag=True,
    help="Declare a narrow fix to your previous cold finding.",
)
def review(number, agent, kind, cold, new, follow_up):
    """Claim an opening and receive the pinned review brief."""
    trace.work("pr", number)
    api = forge()
    person = _reader(agent, kind)
    mapping = _routes()
    pr, state, comments, _ = _read(api, number, person=person)
    policy = state["policy"]
    final = policy["final"]
    ordinary = [k for k in state["openings"] if k not in final and k != "cold"]
    kind = kind or ordinary or list(state["openings"]) or ["regular"]
    discovery = api
    api, viewer = _publication(api, mapping, kind, person, cache(api.viewer))
    trace.reviewer(person["agent"], security="security" in kind)
    cold = cold or any(
        k == "cold" or final.get(k, {}).get("phase") == "cold" for k in kind
    )
    previous = next(
        (
            r
            for r in reversed(state["history"])
            if r["action"] == "verdict"
            and r["coverage"] == "declared"
            and r["agent"] == person["agent"]
            and set(kind) <= set(r["kind"].split(","))
            and not r.get("commit")
        ),
        None,
    )
    if follow_up and (
        not cold
        or not previous
        or previous.get("result") != "blocked"
        or previous.get("phase") != "cold"
    ):
        raise click.UsageError(
            "--follow-up requires your prior cold finding for this scope"
        )
    patch = None
    warnings = list(policy["warnings"])
    if cold and not follow_up and (ordinary or state["findings"]):
        warnings.append("Final cold read should follow ordinary corrections.")
    if (
        previous
        and (not cold or follow_up)
        and previous["head"] != pr.head
        and previous["base"] == pr.base
    ):
        patch = delta(previous["head"], pr.head)
        if patch is None:
            warnings.append("Delta unavailable. Read the full change.")
    if follow_up and patch is None:
        raise click.ClickException(
            "No verified delta for --follow-up. Request a fresh full review."
        )
    fields = {
        "action": "round-start",
        "head": pr.head,
        "base": pr.base,
        "kind": ",".join(kind),
        "phase": "follow-up" if follow_up else "cold" if cold else "peer",
        "scope": "delta" if patch is not None else "full",
        "since": previous["head"] if patch is not None else None,
    }
    with ThreadPoolExecutor(max_workers=1) as pool:
        full_diff = trace.submit(pool, api.diff, pr) if patch is None else None
        evidence = summary(api, pr, comments.items, complete=comments.complete)
        if full_diff is not None:
            patch = full_diff.result()
    link = _publish(
        api,
        pr,
        person,
        fields,
        f"Reviewing {fields['kind']} on {pr.head}.",
        history=[] if new else state["history"],
        viewer=viewer,
    )
    trace.event(
        "pr.round_start",
        pr=number,
        head=pr.head,
        base=pr.base,
        review_kind="+".join(kind),
        phase=fields["phase"],
        scope=fields["scope"],
    )
    approve = [
        "aos",
        "pr",
        "approve",
        str(number),
        "--agent",
        person["agent"],
        "--head",
        pr.head,
    ]
    if mapping and person["agent"] == "unknown":
        for requirement in kind:
            approve.extend(["--kind", requirement])
    return {
        "pr": number,
        **fields,
        "url": link,
        "issues": review_issues(discovery, pr),
        "requirements": state["requirements"],
        "instructions": policy["decisions"],
        "final": final,
        "tests": evidence,
        "findings": [] if cold and not follow_up else state["findings"],
        "diff": patch,
        "warnings": warnings,
        "next": join(approve),
    }


def _verdict_options(fn):
    fn = click.option(
        "--head",
        help="Explicit full revision inspected. Defaults to your published start.",
    )(fn)
    fn = click.option("--body-file", type=click.File("r", encoding="utf-8"))(fn)
    return _options(fn)


def _verdict(
    number,
    agent,
    kind,
    head,
    body_file,
    result,
    new,
    commit=None,
    correction="uncertain",
):
    trace.work("pr", number)
    person = _reader(agent, kind)
    mapping = _routes()
    reader = person["agent"]
    api = forge()
    pr, state, _, viewer = _read(
        api, number, person=person, lookup_viewer=commit is None and not mapping
    )
    if mapping and reader == "unknown":
        roles = mapping.get("roles", {})
        if not kind and roles.get(
            "pr-security-reviewer", roles.get("pr-reviewer", mapping.get("default"))
        ) != roles.get("pr-reviewer", mapping.get("default")):
            raise click.UsageError(
                "Supply --kind for this anonymous review or start a named round with --agent."
            )
        api, viewer = _publication(api, mapping, kind, person, viewer)
    start = None
    for row in reversed(state["history"]):
        if row["coverage"] != "declared" or row["agent"] != reader:
            continue
        if reader == "unknown" and (row["author"] != viewer() or row.get("commit")):
            continue
        if row["action"] == "verdict" and start:
            break
        if (
            row["action"] != "round-start"
            or (kind and not set(kind) <= set(row["kind"].split(",")))
            or (head and row["head"] != head)
        ):
            continue
        if start and row["head"] != start["head"]:
            start = None
            break
        start = row
        if reader != "unknown" or head:
            break
    kind = kind or (start["kind"].split(",") if start else ["regular"])
    if not mapping or reader != "unknown":
        api, viewer = _publication(api, mapping, kind, person, viewer)
    person["skill"] = "pr-security-reviewer" if "security" in kind else "pr-reviewer"
    trace.reviewer(reader, security="security" in kind)
    phase = start["phase"] if start else "peer"
    scope = start["scope"] if start else "full"
    base = start["base"] if start else pr.base
    changes = commits(pr.base, pr.head)
    fixes = []
    if commit is not None:
        if not commit or head:
            raise click.UsageError("Supply a single --commit without --head")
        matches = [c for c in changes or () if c["commit"].startswith(commit)]
        if len(matches) != 1:
            raise click.ClickException(
                "Correction unavailable or ambiguous in local PR history."
            )
        commit = head = matches[0]["commit"]
        scope = "commit"
    elif start:
        explicit = bool(head)
        head = start["head"]
        if head != pr.head and reader != "unknown":
            extra = commits(head, pr.head)
            if extra and delta(head, pr.head) is not None:
                fixes = [c["commit"] for c in extra if c["agent"] == reader]
                if not explicit and len(extra) == len(fixes):
                    head = pr.head
    if not head and result == "blocked":
        head = "unknown"
    elif not head or not SHA.fullmatch(head):
        raise click.ClickException(
            f"Review revision unknown. Run aos pr review {number} or supply --head FULL_SHA."
        )
    assessed = commits(base, head) if head != pr.head else changes
    authors = sorted({c["agent"] for c in assessed or () if c["agent"]})
    fields = {
        "action": "verdict",
        "head": head,
        "base": base,
        "kind": ",".join(kind),
        "phase": phase,
        "scope": scope,
        "result": result,
        "commit": commit,
        "fixes": ",".join(fixes),
        "correction": correction if fixes else None,
        "since": start["head"] if start and fixes else (start or {}).get("since"),
        "contributors": ",".join(authors),
    }
    message = body_file.read().strip() if body_file else ""
    if result == "blocked" and not message:
        raise click.UsageError("Provide findings with --body-file FILE")
    event = "APPROVE" if result == "approved" else "REQUEST_CHANGES"
    if (
        head != pr.head
        or commit
        or reader in authors
        or (viewer() or "").casefold() == (pr.author or "").casefold()
    ):
        event = None
    url = _publish(
        api,
        pr,
        person,
        fields,
        f"{result.title()} on {head}.\n\n{message}",
        event,
        history=[] if new else state["history"],
        viewer=viewer,
    )
    trace.event(
        "pr.verdict",
        pr=number,
        head=head,
        base=base,
        review_kind="+".join(kind),
        verdict=result,
        result=result,
        phase=phase,
        scope=scope,
    )
    broker_config = (trusted(checkout()) or {}).get("testBroker", {})
    tests = None
    if isinstance(broker_config, dict) and broker_config.get("enabled") is True:
        from .broker import backfill

        tests = backfill(api, pr)
    try:
        _, state, _, _ = _read(api, number, pr=pr)
    except (ForgeError, click.ClickException) as exc:
        return {
            "url": url,
            "reviewed": head,
            "warning": f"Verdict published. Signoff unknown. {exc}",
            "next": f"aos pr reviews {number}",
        }
    signoff = None
    if state["signoff"] and result == "approved" and not commit:
        try:
            signoff = _publish(
                api,
                pr,
                person,
                {
                    "action": "signoff",
                    "phase": phase,
                    "scope": scope,
                    "head": pr.head,
                    "base": pr.base,
                    "kind": ",".join(state["requirements"]),
                },
                f"Review requirements satisfied on {pr.head}.",
                history=state["history"],
                viewer=viewer,
            )
            if signoff:
                trace.event("pr.signoff", phase=phase, scope=scope)
        except (ForgeError, click.ClickException) as exc:
            state["warning"] = f"Verdict published. Signoff publication failed. {exc}"
    advice = None if event else "A comment cannot satisfy native approval requirements."
    next_step = f"aos pr status {number}"
    if signoff and head == pr.head:
        if advice:
            advice = f"AOS signoff confirmed. {advice}"
        next_step = (
            f"Return the full approved SHA to the owner for aos pr merge {number} "
            f"--head {head}. Merge checks signoff and reports issue states after landing."
        )
    return {
        "pr": number,
        "reviewed": head,
        "head": pr.head,
        "url": url,
        "publication": "native" if event else "comment",
        "advice": advice,
        "signoff_url": signoff,
        "tests": tests,
        **state,
        "next": next_step,
    }


@action("pr.approve", write=True)
@_verdict_options
@click.option("--commit", help="Approve only one correction by commit ID.")
@click.option(
    "--correction",
    type=click.Choice(["minor", "behavioral", "uncertain"]),
    default="uncertain",
)
def approve(**kwargs):
    """Approve a pinned change or a single correction."""
    return _verdict(result="approved", **kwargs)


@action("pr.request-changes", write=True)
@_verdict_options
def request_changes(**kwargs):
    """Publish findings against the reviewed revision."""
    return _verdict(result="blocked", **kwargs)


ACTIONS = [review, approve, request_changes, reviews, diff]
