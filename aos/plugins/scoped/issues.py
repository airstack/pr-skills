"""Issue briefs, ownership and explicit PR issue associations."""

import re
import shlex
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from urllib.parse import urlsplit
from uuid import uuid4

import click

from aos.core.api import Refused
from aos.core.invocation import current
from aos.core.invocation.values import plain
from aos.forge import ForgeError
from aos.native import accounts
from aos.observe import trace

from .context import actor, current_account, forge
from .runtime import action, checkout
from .signature import publisher, signed

_NUMBER = click.IntRange(1, 2147483647)
_START = "<!-- scoped-issues:v1 -->"
_END = "<!-- /scoped-issues -->"
_SECTION = re.compile(
    rf"^{_START}\r?\n((?:(?:Refs|Closes) #[1-9][0-9]{{0,9}}\r?\n)*){_END}(?=\r?$)",
    re.MULTILINE,
)


def _intent(body):
    section = _SECTION.search(body)
    if body.count(_START) != int(bool(section)) or body.count(_END) != int(
        bool(section)
    ):
        raise ValueError(
            "Ambiguous issue section. Inspect the PR body before editing links."
        )
    refs, closes = set(), set()
    if section:
        for line in section[1].splitlines():
            kind, number = line.split(" #")
            (refs if kind == "Refs" else closes).add(int(number))
    return section, refs, closes


def _edit(body, refs, closes):
    if not refs and not closes:
        return body, []
    try:
        section, old_refs, old_closes = _intent(body)
    except ValueError as exc:
        raise click.ClickException(str(exc)) from exc
    refs, closes = set(refs), set(closes)
    warnings = [
        f"#{n} requested twice. Using reference intent." for n in sorted(refs & closes)
    ]
    references = (old_refs - closes) | refs
    closures = (old_closes | closes) - references
    block = "\n".join(
        [
            _START,
            *(f"Closes #{n}" for n in sorted(closures)),
            *(f"Refs #{n}" for n in sorted(references)),
            _END,
        ]
    )
    if section:
        return body[: section.start()] + block + body[section.end() :], warnings
    return (body + "\n\n" if body else "") + block, warnings


def _issue_states(api, numbers, prefetched):
    def read(number):
        try:
            return api.issue(number).state
        except ForgeError:
            return "unknown"

    if prefetched or len(numbers) < 2:
        return [read(n) for n in numbers]
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [trace.submit(pool, read, n) for n in numbers]
        return [f.result() for f in futures]


def issue_summary(api, pr, *, links=None, prefetched=False):
    warnings = []
    try:
        _, refs, closes = _intent(pr.body)
        known = True
    except ValueError as exc:
        warnings.append(str(exc))
        refs, closes = set(), set()
        known = False
    for n in sorted(closes & refs):
        warnings.append(f"#{n} has both intents. Treating it as a reference.")
    closes -= refs
    for n in sorted(refs | closes):
        trace.work("issue", n, observed=True)
    if links is None:
        links = api.closing_links(pr)
    states = {}
    for link in links.items:
        local = link.repository_id == pr.repository.id
        if local:
            states[str(link.number)] = link.state
        if not local or link.number not in closes:
            name = f"#{link.number}" if local else link.url
            if pr.merged_at:
                warnings.append(
                    f"Unexpected closing link. {name} is {link.state} after merge."
                )
            else:
                warnings.append(f"Unexpected closing link. {name} may also close.")
    if not links.complete:
        warnings.append("Closing links incomplete. Other relationships are unknown.")
    missing = [n for n in sorted(refs | closes) if str(n) not in states]
    for n, state in zip(missing, _issue_states(api, missing, prefetched), strict=True):
        if n in closes and links.complete:
            warnings.append(f"Closing link for #{n} not observed.")
        states[str(n)] = state
        if state == "unknown":
            warnings.append(f"State of #{n} unknown.")
    default = pr.target == pr.repository.default_branch
    if closes and not default:
        warnings.append("Nondefault target. Intended closures may need follow-up.")
    outstanding = [
        n for n in sorted(closes) if pr.merged_at and states[str(n)] != "closed"
    ]
    if outstanding:
        warnings.append(f"Owner follow-up after merge. Run aos pr issues {pr.number}")
    return {
        "title": pr.title,
        "target": pr.target,
        "default_target": default,
        "refs": sorted(refs),
        "closes": sorted(closes),
        "intent_known": known,
        "closing_links": [asdict(link) for link in links.items],
        "links_complete": links.complete,
        "issue_states": states,
        "followups": outstanding,
        "warnings": warnings,
    }


def _observed(outcome):
    if outcome.state != "observed":
        raise click.ClickException(
            f"{outcome.state} {outcome.reason or ''}. Inspect with {outcome.inspection}"
        )
    return outcome.identity


def _result(api, pr, warnings):
    summary = issue_summary(api, pr)
    summary["warnings"][:0] = warnings
    if summary["followups"]:
        next_step = f"aos issue view {summary['followups'][0]}"
    elif pr.draft and pr.state == "open":
        next_step = f"aos pr ready {pr.number}"
    else:
        next_step = f"aos pr status {pr.number}"
    return dict(
        pr=pr.number,
        url=pr.url,
        draft=pr.draft,
        head=pr.head,
        **summary,
        next=next_step,
    )


def _update_body(api, pr, refs, closes, new):
    body, warnings = _edit(pr.body, refs, closes)
    if body != pr.body or new:
        _observed(api.update_body(pr, body))
        pr = api.pull(pr.number)
        if pr.body != body:
            warnings.append(f"Body changed. Inspect with aos pr issues {pr.number}")
    return pr, warnings


def _update(api, pr, refs, closes, new):
    return _result(api, *_update_body(api, pr, refs, closes, new))


def _links(fn):
    fn = click.option(
        "--new", is_flag=True, help="Repeat the update even if already observed."
    )(fn)
    fn = click.option("--refs", multiple=True, type=_NUMBER)(fn)
    return click.option("--closes", multiple=True, type=_NUMBER)(fn)


@action("pr.issues", write=False)
@click.argument("number", type=_NUMBER)
def pr_issues(number):
    """Compare intent, public closing links and issue states."""
    trace.work("pr", number, observed=True)
    api = forge()
    return _result(api, api.pull(number), [])


@action("pr.link-issues", write=True)
@click.argument("number", type=_NUMBER)
@_links
def link_issues(number, refs, closes, new):
    """Move named issues between reference and closure groups."""
    if not refs and not closes:
        raise click.UsageError("Specify --refs or --closes.")
    trace.work("pr", number)
    api = forge()
    return _update(api, api.pull(number), refs, closes, new)


def _git(*args, env=None):
    try:
        return subprocess.check_output(
            ["git", *args],
            cwd=checkout(),
            env=env,
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=60,
        ).strip()
    except (OSError, subprocess.SubprocessError, UnicodeError) as exc:
        raise click.ClickException(
            f"git {args[0]} failed. Inspect with aos git status"
        ) from exc


def _check_remote(repo):
    # A pushurl can silently publish elsewhere, including to multiple destinations.
    fetch = _git("remote", "get-url", "origin")
    push = _git("remote", "get-url", "--push", "--all", "origin")
    for value in (fetch, push):
        if not value or len(value.splitlines()) != 1:
            raise click.ClickException("Expected one origin destination.")
        if "://" not in value and ":" in value:
            value = "ssh://" + value.replace(":", "/", 1)
        remote = urlsplit(value)
        if remote.scheme in ("", "file") and not remote.hostname and fetch == push:
            continue
        if (
            remote.scheme not in ("https", "ssh")
            or remote.hostname != repo.host
            or remote.path.strip("/").removesuffix(".git").casefold()
            != repo.name.casefold()
        ):
            raise click.ClickException(
                "Origin does not match the selected repository. Inspect with aos git remote -v"
            )


def _publish(branch, head, repo, *, creating=False):
    _check_remote(repo)
    env = accounts.environment(
        checkout(), "git", current=current_account(), host=repo.host
    )
    ref = f"refs/heads/{branch}"

    def remote():
        return _git("ls-remote", "--refs", "origin", ref, env=env).partition("\t")[0]

    # A non-forced push already negotiates the remote tip. For a new PR
    # let Git handle an up-to-date branch without a second round trip.
    if not creating and remote() == head:
        return
    try:
        _git("push", "--no-follow-tags", "origin", f"{head}:{ref}", env=env)
    except click.ClickException as exc:
        tip = remote()
        if creating and tip and tip != head:
            inspect = shlex.join(["aos", "git", "ls-remote", "origin", ref])
            raise click.ClickException(
                f"Origin already has {ref} at {tip}, different from {head}. "
                f"Inspect with {inspect}. If unrelated, run aos git switch -c aos-work-{head[:12]} "
                "then repeat the create command. Never force-push over it."
            ) from exc
        if tip != head:
            raise click.ClickException(
                f"Push unconfirmed. Inspect with aos git ls-remote origin {shlex.quote(ref)}"
            ) from exc


def _ready(pr, head, target, reused, warnings):
    """Run the regular ready command including repository hooks."""
    inspect = f"aos pr status {pr.number}"

    def failure(detail):
        return click.ClickException(
            "\n".join(
                [
                    *warnings,
                    f"PR exists at {pr.url}. Ready unconfirmed ({detail}). Inspect with {inspect}.",
                ]
            )
        )

    if pr.head != head or pr.target != target or pr.state != "open":
        raise failure("PR changed")
    try:
        result = current().run("pr.ready", number=pr.number, head=head, target=target)
    except (Refused, ForgeError, click.ClickException) as exc:
        raise failure(exc) from exc
    data = plain(result["data"] or {})
    if not result["ok"] or "issue_states" not in data or data.get("state") != "open":
        raise failure(data.get("message") or data.get("state") or result["code"])
    data["warnings"][:0] = warnings
    return dict(reused=reused, **data)


@action("pr.create", write=True)
@click.option("--title")
@click.option("--body", default="")
@click.option("--target", "--base")
@click.option("--ready", is_flag=True, help="Also publish the tested head for review.")
@_links
def create(title, body, target, refs, closes, new, ready=False):
    """Publish this branch and open or reuse its draft."""
    api = forge()
    branch = _git("branch", "--show-current")
    head = _git("rev-parse", "--verify", "HEAD")
    with ThreadPoolExecutor(max_workers=1) as pool:
        listing = trace.submit(pool, api.pulls)
        repo = api.repository
        if not branch or branch == repo.default_branch:
            raise click.ClickException("Switch to a work branch before creating a PR.")
        pulls = listing.result()
    if not pulls.complete:
        raise click.ClickException(
            "Open PR list incomplete. Retry aos pr create before publishing."
        )
    existing = [
        p
        for p in pulls.items
        if p.source == repo.id
        and p.branch == branch
        and (not target or p.target == target)
    ]
    if len(existing) > 1:
        raise click.ClickException("Multiple open PRs. Specify --target.")
    target = target or (existing[0].target if existing else repo.default_branch)
    if branch == target:
        raise click.ClickException("Choose a different --target.")
    warnings = []
    for other in pulls.items:
        if other in existing:
            continue
        try:
            _, references, closures = _intent(other.body)
        except ValueError:
            continue
        for n in sorted((closures | references).intersection((*refs, *closes))):
            warnings.append(f"#{n} also linked to open PR #{other.number}.")
    if existing:
        pr = existing[0]
        trace.work("pr", pr.number)
        _edit(pr.body, refs, closes)
        if pr.head != head:
            _publish(branch, head, repo)
            pr = api.pull(pr.number)
        if pr.head != head or pr.target != target or pr.state != "open":
            raise click.ClickException(
                f"PR changed. Inspect with aos pr status {pr.number}"
            )
        if ready:
            pr, concerns = _update_body(api, pr, refs, closes, new)
            return _ready(pr, head, target, True, warnings + concerns)
        result = _update(api, pr, refs, closes, new)
        result["warnings"][:0] = warnings
        return dict(reused=True, **result)
    title = title or _git("log", "-1", "--format=%s", head)
    if _START in body or _END in body:
        raise click.UsageError("Use --refs and --closes for the managed issue section.")
    body, concerns = _edit(body, refs, closes)
    _publish(branch, head, repo, creating=True)
    outcome = api.create_pull(title, body, branch=branch, head=head, target=target)
    url = _observed(outcome)
    pr = getattr(outcome, "pull", None)
    if not pr or pr.repository != repo or pr.url != url or pr.state != "open":
        # A reconciled write may have only the URL.
        pr = next((p for p in api.pulls().items if p.url == url), None)
    if not pr:
        raise click.ClickException(f"PR created. Inspect {url} before retrying.")
    trace.work("pr", pr.number)
    if ready:
        return _ready(pr, head, target, False, warnings + concerns)
    if pr.head != head or pr.target != target:
        warnings.append(f"PR changed. Inspect with aos pr status {pr.number}")
    return dict(reused=False, **_result(api, pr, warnings + concerns))


def _brief(item, *, details=True):
    row = {
        "number": item.number,
        "title": item.title,
        "state": item.state,
        "url": item.url,
        "labels": list(item.labels),
    }
    if details:
        row["body"] = item.body
    return row


@action("issue.list", write=False)
@click.option("--all", "all_states", is_flag=True)
def issue_list(all_states):
    """List open issues, or include closed issues with --all."""
    items = forge().issues(all_states=all_states)
    return {
        "issues": [_brief(i, details=False) for i in items.items],
        "complete": items.complete,
    }


@action("issue.view", write=False)
@click.argument("number", type=_NUMBER)
def issue_view(number):
    """Read the issue and its discussion."""
    trace.work("issue", number, observed=True)
    api = forge()
    issue = api.issue(number)
    comments = api.comments(number)
    return dict(
        **_brief(issue),
        comments=[asdict(c) for c in comments.items],
        complete=comments.complete,
    )


def _group(api, issues):
    pulls = api.pulls()
    linked = {}
    complete = pulls.complete
    for pr in pulls.items:
        try:
            _, refs, closes = _intent(pr.body)
        except ValueError:
            complete = False
            continue
        for number in refs | closes:
            linked.setdefault(number, []).append(pr.number)
    rows = [dict(**_brief(i), linked_prs=linked.get(i.number, [])) for i in issues]
    available = [
        str(row["number"])
        for row in rows
        if row["state"] == "open" and not row["linked_prs"]
    ]
    return {
        "issues": rows,
        "intent_complete": complete,
        "next": "aos issue claim " + " ".join(available)
        if available
        else "aos issue list",
    }


@action("issue.triage", write=False)
@click.argument("numbers", nargs=-1, type=_NUMBER)
def triage(numbers):
    """Inspect open work and overlapping PRs before assigning issues."""
    api = forge()
    if numbers:
        return _group(api, [api.issue(n) for n in dict.fromkeys(numbers)])
    items = api.issues()
    return dict(complete=items.complete, **_group(api, items.items))


@action("issue.batch", write=False)
@click.argument("numbers", nargs=-1, required=True, type=_NUMBER)
def batch(numbers):
    """Preview a proposed batch with requirements and shared labels."""
    api = forge()
    items = [api.issue(n) for n in dict.fromkeys(numbers)]
    return dict(
        shared_labels=sorted(set.intersection(*(set(i.labels) for i in items))),
        **_group(api, items),
    )


_CLAIM = "<!-- scoped-claim:v1 "


def _claim(api, items, new):
    viewer = api.viewer()
    agent = actor().get("agent") or "unknown"
    message = f"Claiming implementation work as {agent}."
    footer = publisher(accounts.trusted(checkout()), "issue.claim", agent=agent)[
        "signature"
    ]
    records, warnings = [], []
    for item in items:
        comments = api.comments(item.number)
        prior = [c for c in comments.items if c.body.startswith(_CLAIM)]
        observed = next(
            (
                c
                for c in prior
                if c.author == viewer and c.body.splitlines()[1:2] == [message]
            ),
            None,
        )
        if prior and (not observed or prior[0] != observed or len(prior) > 1):
            warnings.append(
                f"#{item.number} has other claims. Coordinate with the first claimant at {prior[0].url}"
            )
        if observed and not new:
            url = observed.url
        else:
            if not comments.complete and not new:
                raise click.ClickException(
                    f"Claims incomplete for #{item.number}. Inspect {item.url} before repeating with --new (may duplicate)."
                )
            marker = f"{_CLAIM}{uuid4().hex} -->"
            url = _observed(
                api.comment(item, signed(f"{marker}\n{message}", footer), marker=marker)
            )
        records.append(dict(**_brief(item), claim=url))
    return {
        "claims": records,
        "warnings": warnings,
        "guidance": "Read AGENTS.md and applicable area instructions.",
    }


@action("issue.claim", write=True)
@click.argument("numbers", nargs=-1, required=True, type=_NUMBER)
@click.option(
    "--new", is_flag=True, help="Publish another claim, possibly duplicating the first."
)
def issue_claim(numbers, new):
    """Claim issue work and return its requirements."""
    api = forge()
    items = [api.issue(n) for n in dict.fromkeys(numbers)]
    for item in items:
        trace.work("issue", item.number)
    return dict(
        **_claim(api, items, new),
        next="aos pr create --refs " + " ".join(str(i.number) for i in items),
    )


@action("pr.claim", write=True)
@click.argument("number", type=_NUMBER)
@click.option(
    "--new", is_flag=True, help="Publish another claim, possibly duplicating the first."
)
def pr_claim(number, new):
    """Claim implementation work on an existing PR."""
    trace.work("pr", number)
    api = forge()
    return dict(**_claim(api, [api.pull(number)], new), next=f"aos pr status {number}")


ACTIONS = [
    issue_list,
    issue_view,
    triage,
    batch,
    issue_claim,
    create,
    link_issues,
    pr_issues,
    pr_claim,
]
