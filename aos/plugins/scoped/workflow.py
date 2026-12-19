"""Small PR actions over the same evidence seen by the owner and scheduler."""

from concurrent.futures import ThreadPoolExecutor
from shlex import join
from time import sleep, time

import click

from aos.forge import ForgeError
from aos.native.accounts import trusted
from aos.observe import trace

from . import broker, evidence, landing, policy_hooks, rules
from .cache import Cache
from .context import forge
from .issues import _intent, issue_summary
from .review_history import review_summary
from .runtime import action, checkout
from .signature import publisher, signed

_number = click.IntRange(min=1)


class _BriefReads:
    """Share issue observations between policy and links for one brief only."""

    def __init__(self, api, pr, pool):
        self.api = api
        try:
            _, refs, closes = _intent(pr.body)
        except ValueError:
            refs, closes = set(), set()  # Both consumers report ambiguous links.
        self.issues = {
            n: trace.submit(pool, api.issue, n) for n in sorted(refs | closes)
        }

    def __getattr__(self, name):
        return getattr(self.api, name)

    def issue(self, number):
        if number in self.issues:
            return self.issues[number].result()
        return self.api.issue(number)


def brief(api, pr, comments=None):
    trace.work("pr", pr.number, observed=True)
    # Queue issue reads before their consumer. Join all workers before policy
    # extensions can fork, and discard the snapshot before any further writes.
    with ThreadPoolExecutor(max_workers=4) as pool:
        # CI is pinned to the same head and target, independent of comment evidence.
        hosted = (
            trace.submit(pool, rules.observe, api, pr.head, pr.target)
            if comments is None
            else None
        )
        native = trace.submit(pool, api.reviews, pr.number)
        reads = _BriefReads(api, pr, pool)
        links = trace.submit(pool, issue_summary, reads, pr, prefetched=True)
        if comments is None:
            comments = api.comments(pr.number)
        tests = evidence.summary(
            api, pr, comments.items, complete=comments.complete, hosted=hosted
        )
        links = links.result()
    reviews = review_summary(reads, pr, comments.items, reviews=native.result())
    if not comments.complete:
        reviews["signoff"] = reviews["complete"] = False
    openings = reviews["openings"]
    if pr.merged_at:
        step = f"aos pr issues {pr.number}" if links["followups"] else None
    elif pr.draft:
        step = f"aos pr ready {pr.number}"
    elif not reviews["complete"] and reviews["policy"].get("requireSignoff"):
        step = f"aos pr reviews {pr.number}"
    elif reviews.get("rechecks"):
        step = next(
            (
                c["next"]
                for c in reviews["rechecks"]
                if (c["reader"], c["kind"]) not in reviews["active"]
            ),
            f"aos watch --pr {pr.number}",
        )
    elif reviews["findings"]:
        step = f"Return findings to the implementer. Inspect aos pr reviews {pr.number}"
    elif openings:
        final = all(k in reviews["policy"]["final"] for k in openings)
        role = "a fresh high-effort security reviewer" if final else "a reviewer"
        step = f"Ask {role} to run aos pr review {pr.number}" + (
            " --cold" if final else ""
        )
    else:
        step = pinned(pr, "squash")
    return {
        "pr": pr.number,
        "head": pr.head,
        "url": pr.url,
        "state": "merged" if pr.merged_at else "draft" if pr.draft else pr.state,
        **links,
        "openings": openings,
        "active": reviews["active"],
        "findings": reviews["findings"],
        "rechecks": reviews.get("rechecks", []),
        "approved": reviews["approved"],
        "signoff": reviews["signoff"],
        "require_signoff": reviews["policy"].get("requireSignoff", False),
        "attribution": reviews["attribution"],
        "review_coverage": "complete" if reviews["complete"] else "partial",
        "guidance": reviews["policy"]["decisions"],
        "tests": tests["detail"],
        "test_state": tests["state"],
        "observed_tests": tests.get("observed_tests", {}),
        "required_checks_known": tests.get("required_checks_known"),
        "missing_required": [
            suite["suite"]
            for suite in tests.get("suites", ())
            if any(
                check.get("required") and check["state"] == "missing"
                for check in suite["rows"]
            )
        ],
        "warnings": links["warnings"] + reviews["policy"]["warnings"],
        "next": step,
    }


@action("pr.status", write=False)
@click.argument("number", type=_number)
def status(number):
    """Inspect current scope, issue links, reviews and validation."""
    api = forge()
    return brief(api, api.pull(number))


@action("pr.ready", write=True)
@click.argument("number", type=_number)
@click.option("--new", is_flag=True)
@click.option("--head", help="Expected full tested head.")
@click.option("--target", help="Expected destination branch.")
def ready(number, new, head=None, target=None):
    """Publish the current revision for review and show missing evidence."""
    trace.work("pr", number)
    api = forge()
    pr = api.pull(number)
    if (head is not None and head != pr.head) or (
        target is not None and target != pr.target
    ):
        raise click.ClickException(
            f"Head or destination changed. Inspect aos pr status {number}."
        )
    if pr.state != "open":
        return brief(api, pr)
    config = trusted(checkout())
    footer = None
    if pr.draft:
        # Resolve optional T3 attribution while GitHub publishes the draft.
        # Join before policy hooks can fork. Never reuse a pre-write PR snapshot.
        with ThreadPoolExecutor(max_workers=1) as pool:
            publisher_info = trace.submit(pool, publisher, config, "pr.ready")
            outcome = api.ready(pr)
            if outcome.state != "observed":
                raise click.ClickException(
                    f"{outcome.state}: {outcome.reason or outcome.inspection}"
                )
            trace.event("pr.ready.published", outcome="success")
            now = api.pull(number)
            if now.head != pr.head or now.target != pr.target or now.draft:
                return {
                    "pr": number,
                    "state": "changed during publication",
                    "next": f"aos pr status {number}",
                }
            pr = now
            footer = publisher_info.result()["signature"]
    marker = f"<!-- aos v2 action=ready head={pr.head} base={pr.base} -->"
    comments = api.comments(number)
    warnings = []
    if new or not any(c.body.startswith(marker) for c in comments.items):
        if not new and not comments.complete:
            warnings.append(
                f"Partial history. Inspect aos pr status {number} before aos pr ready {number} --new"
            )
        else:
            result = api.comment(
                pr,
                signed(
                    marker + f"\nReady for review at {pr.head[:12]}.",
                    footer
                    if footer is not None
                    else publisher(config, "pr.ready")["signature"],
                ),
                marker=marker,
            )
            comments = None  # Include the new marker and any concurrent findings.
            if result.state != "observed":
                warnings.append(
                    f"Ready marker {result.state}. Inspect {result.inspection}"
                )
    settings = (config or {}).get("testBroker")
    if isinstance(settings, dict) and settings.get("enabled") is True:
        publication = broker.backfill(api, pr)
        warnings.extend(publication["warnings"])
        if publication.get("next"):
            warnings.append(f"Test evidence: {publication['next']}")
        comments = None
    result = brief(api, pr, comments)
    result["warnings"].extend(warnings)
    return result


def pinned(pr, method):
    return landing.command(landing.intent(pr, method))


def concerns(state):
    warnings = []
    if state["state"] == "draft":
        warnings.append("draft")
    if state["review_coverage"] == "complete" and not state["signoff"]:
        warnings.append("outstanding review or findings")
    elif state.get("require_signoff") and state["review_coverage"] != "complete":
        warnings.append("incomplete review evidence")
    if state["test_state"] in {"failed", "pending"}:
        warnings.append("tests " + state["test_state"])
    if state.get("missing_required"):
        warnings.append(
            "required checks missing: " + ", ".join(state["missing_required"])
        )
    return warnings


@action("pr.merge", write=True)
@click.argument("number", type=_number, required=False)
@click.option("--head")
@click.option("--target")
@click.option("--method", type=click.Choice(landing.METHODS))
@click.option("--override", metavar="REASON")
@click.option("--queue", is_flag=True, help="Queue even when ready.")
@click.option(
    "--auto",
    is_flag=True,
    help="Allow the assigned lander to submit later with --next.",
)
@click.option(
    "--next",
    "next_request",
    is_flag=True,
    help="Submit one ready request assigned to this agent.",
)
def merge(number, head, target, method, override, queue, auto, next_request):
    """Merge the observed head once, then check intended issue closures."""
    if next_request:
        if (
            number
            or head is not None
            or target is not None
            or method
            or override is not None
            or queue
            or auto
        ):
            raise click.UsageError(
                "Use --next alone. Override a specific pinned request by number."
            )
    elif not number or (queue or auto) and override is not None:
        raise click.UsageError(
            "Supply a PR number and choose either queueing or an immediate override."
        )
    if override is not None and not override.strip():
        raise click.UsageError("Provide an override reason.")
    api = forge()
    # A plan can evaluate repository policy in a forked child. Keep those
    # calls single-threaded. --next also needs the plan to identify the PR.
    pr = None
    if (
        next_request
        or policy_hooks.hooks(policy_hooks.REQUIREMENTS)
        or policy_hooks.hooks(policy_hooks.CARRY)
    ):
        plan = landing.plan(api)
    else:
        with ThreadPoolExecutor(max_workers=1) as pool:
            candidate = trace.submit(pool, api.pull, number)
            plan = landing.plan(api)
            pr = candidate.result()
    request = None
    if next_request:
        request = landing.select(plan)
        if not request:
            return {
                "submitted": False,
                "warnings": [
                    *plan["warnings"],
                    "No confirmed ready request for this agent.",
                ],
                "next": "aos board landing",
            }
        number, target, head, method = (
            request[k] for k in ("pr", "target", "head", "method")
        )
    method = method or "squash"
    trace.work("pr", number)
    if pr is None:
        pr = api.pull(number)
    fields = landing.intent(pr, method)
    if head is not None and len(head) < len(pr.head) and pr.head.startswith(head):
        raise click.ClickException(
            f"Use the full {len(pr.head)}-character head. Inspect aos pr status {number} before submitting: {pinned(pr, method)}"
        )
    if (
        (head is not None and head != pr.head)
        or (target is not None and target != pr.target)
        or (request and request["repo"] != fields["repo"])
    ):
        raise click.ClickException(
            f"Head or destination changed. Inspect aos pr status {number} before a new request: {pinned(pr, method)}"
        )
    if pr.merged_at:
        return {"merged": pr.merge_commit, **issue_summary(api, pr)}
    if pr.state != "open":
        raise click.ClickException(f"PR #{number} is closed.")
    row = next((r for r in plan["rows"] if r["pr"] == number), {})
    state = brief(api, pr)
    state["warnings"].extend(plan["warnings"])
    coverage = {
        k: state[k]
        for k in (
            "review_coverage",
            "test_state",
            "tests",
            "observed_tests",
            "required_checks_known",
        )
        if k in state
    }
    if state["review_coverage"] != "complete":
        state["warnings"].append(
            "Review coverage partial. Signoff cannot be confirmed."
        )
    if state["test_state"] == "unknown" and state.get("required_checks_known") is False:
        state["warnings"].append(
            "GitHub required checks unknown. Observed results cannot confirm full coverage."
        )
    elif state["test_state"] in {"unknown", "missing"}:
        state["warnings"].append(
            f"Test evidence {state['test_state']}. A pass cannot be confirmed."
        )
    reasons = [*concerns(state), *landing.order(row, automatic=next_request)]
    if request and (
        not state["signoff"] or state["test_state"] not in {"passed", "not-required"}
    ):
        reasons.append("Live evidence no longer confirms readiness.")
    cache = Cache.for_checkout(checkout(), f"{pr.repository.host}/{pr.repository.id}")
    pending = "uncertain/" + pr.target
    previous = cache.receipt(pending)
    if previous and isinstance(previous.get("pr"), int):
        try:
            earlier = api.pull(previous["pr"])
        except ForgeError:
            earlier = None
        if earlier and (earlier.merged_at or earlier.state == "closed"):
            previous = None
            cache.save_receipt(pending, {})
        else:
            reasons.append(
                f"Unconfirmed merge of #{previous['pr']}. Inspect before repeating."
            )
    lease = cache.begin_refresh("landing/" + pr.target, now=time(), max_age=0)
    if lease.state == "busy":
        reasons.append(
            f"Another submission may move this target. Reservation expires at {lease.retry_at}."
        )
    if queue or reasons and not override:
        if lease.state == "owner":
            cache.finish_refresh(lease, None)
        result = {
            **state,
            **fields,
            "concerns": reasons,
            "submitted": False,
            "position": landing.position(row, next_request),
            "next": join(
                ["aos", "watch", "--pr", str(number), "--repo", fields["repo"]]
            ),
        }
        if row.get("held"):
            result["next"] = "aos board landing"
        else:
            if "incomplete review evidence" in reasons and not queue:
                result["next"] = f"aos pr reviews {number}"
            result["proceed"] = pinned(pr, method) + ' --override "<reason>"'
        if (queue or auto) and not row.get("held") and not previous:
            result.update(landing.enqueue(api, fields, row, auto, state["warnings"]))
        trace.event("pr.merge.decision", decision="deferred")
        return result
    try:
        if override:
            trace.event("pr.merge.decision", decision="override")
            if not cache.save_receipt(
                f"override/{number}/{pr.head}/{time()}",
                {"reason": override, "concerns": reasons},
            ):
                state["warnings"].append("Could not save the private override receipt.")
        if request:
            fresh = landing.plan(api)
            if landing.select(fresh) != request:
                return {
                    "submitted": False,
                    "warnings": [
                        *fresh["warnings"],
                        "Landing order or request changed.",
                    ],
                    "next": "aos board landing",
                }
        queued = row.get("queue")
        if queued and not landing.consume(api, queued, state["warnings"]):
            state["warnings"].append("Could not confirm queue removal.")
            if request:
                return {
                    "submitted": False,
                    "warnings": state["warnings"],
                    "next": "aos board landing",
                }
        live = api.pull(number)
        if live.merged_at:
            return {"merged": live.merge_commit, **issue_summary(api, live)}
        if live.state != "open" or (
            live.id,
            live.draft,
            live.base,
            live.body,
            live.labels,
            landing.intent(live, method),
        ) != (pr.id, pr.draft, pr.base, pr.body, pr.labels, fields):
            return {
                "submitted": False,
                "warnings": [
                    "Candidate changed during preparation. Inspect fresh evidence."
                ],
                "next": f"aos pr status {number}",
                "retry": pinned(live, method),
            }
        state["warnings"].append(
            "The forge checks the expected head. The target may move during submission."
        )
        outcome = api.merge(pr, method=method)
        if outcome.state == "uncertain":
            trace.event("pr.merge.outcome", outcome="uncertain")
            cache.save_receipt(pending, fields)
            return {
                **fields,
                **coverage,
                "submitted": "uncertain",
                "warnings": [
                    *state["warnings"],
                    "Inspect before retrying to avoid duplicate effects.",
                ],
                "next": outcome.inspection,
                "proceed": pinned(pr, method) + ' --override "<reason>"',
            }
        if outcome.state == "observed" and previous and previous["pr"] == number:
            cache.save_receipt(pending, {})
    finally:
        if lease.state == "owner":
            cache.finish_refresh(lease, None)
    if outcome.state != "observed":
        trace.event("pr.merge.outcome", outcome="failed")
        raise click.ClickException(
            f"{outcome.state}: {outcome.reason or 'inspect before retry'}. {outcome.inspection}"
        )
    trace.event("pr.merge.outcome", outcome="success")
    result = {
        "pr": number,
        **coverage,
        "merged": outcome.identity,
        "head": pr.head,
        "target": pr.target,
        "concerns": reasons,
        "warnings": state["warnings"],
    }
    try:
        if override:
            marker = f"<!-- aos v2 action=exception head={pr.head} -->"
            posted = api.landing_note(
                pr,
                signed(
                    marker
                    + "\nLanding exception recorded. Review and test evidence unchanged.",
                    publisher(trusted(checkout()), "pr.merge")["signature"],
                ),
                marker=marker,
            )
            if posted.state != "observed":
                result["warnings"].append(f"Exception marker {posted.state}.")
        # Both observations start after the write. Links use the immutable
        # PR id. Interpret them against the freshly observed body and target.
        with ThreadPoolExecutor(max_workers=1) as pool:
            closing = trace.submit(pool, api.closing_links, pr)
            after = api.pull(number)
        if (
            after.id != pr.id
            or after.target != pr.target
            or after.repository.id != pr.repository.id
        ):
            result["warnings"].append(
                "Landing destination mismatch. Notify the owner immediately."
            )
            result["next"] = f"aos pr status {number}"
            return result
        links = issue_summary(api, after, links=closing.result())
        # GitHub can publish a merge before closing linked issues.
        if links["followups"] and links["default_target"]:
            sleep(1)
            try:
                links = issue_summary(api, after)
            except ForgeError:
                links["warnings"].append("Could not recheck issue closures.")
        result["warnings"].extend(links.pop("warnings"))
        result.update(links)
        if not after.merged_at or result["followups"]:
            result["next"] = f"aos pr issues {number}"
    except ForgeError:
        result["warnings"].append(
            f"Merge observed. Check links with aos pr issues {number}."
        )
    return result


ACTIONS = [status, ready, merge]
