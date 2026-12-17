import re

import click
import msgspec

from aos.core.api import Name, Refused
from aos.core.cli_fields import observed
from aos.core.context import deliver
from aos.core.registry import digest
from aos.plugins.board.github import GitHub
from aos.plugins.rounds.github import observe
from aos.plugins.tags.signature import attributed


@click.command()
@observed
@click.option("--plan", required=True)
@click.option(
    "--gate",
    "gates",
    multiple=True,
    help="Additional approved gate name to require before merge.",
)
@click.option(
    "--after-comment",
    type=click.IntRange(1),
    help="Prior invalidated signoff comment ID for a repeat on the same plan.",
)
@click.option("--publish", is_flag=True)
@click.pass_obj
def signoff(workspace, pr, repo, issues, head, plan, gates, after_comment, publish):
    """Publish one verified PR owner signoff at an exact head and plan.

    Example
      aos --as owner e1 tag signoff 7 --repo example/project --head HEAD --plan ID --issue 42 --publish
    """
    if not workspace.managed or not workspace.receiver or not publish:
        raise click.UsageError("enrolled owner and --publish required")
    workspace.verify_repository(repo)
    forge = GitHub(repo)
    login = forge.api("user")["login"]
    with workspace.authority() as authority:
        actor = authority.caller.seat
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", actor) or actor.startswith("hist-"):
            raise Refused("tag.invalid_agent")
        approved = sorted(set(msgspec.convert(gates, tuple[Name, ...])))
        fields = " gates=" + ",".join(approved) if approved else ""
        if after_comment:
            fields += f" after={after_comment}"
        tag = f"<!-- @aos action=signoff skill=pr-owner agent={actor} head={head} plan={plan}{fields} v=2 -->"
        text = f"Review complete at {head}.\n\n{tag}"
        text = attributed(authority, "pr-owner", text, pr, "signoff")
        payload = {
            "pr": pr,
            "after_comment": after_comment,
            "head": head,
            "plan": plan,
            "login": login,
            "body": digest(text),
            "evidence": observe(forge, pr, issues, head),
        }
        result = authority.provider_call("tag.prepare", payload)
        if result.exit_code or result.data.get("comment"):
            return deliver(result)
        if result.code == "committed":
            row = forge.post(pr, text)
        else:
            rows = [r for r in forge.comments(pr) if r.get("body") == text]
            if len(rows) != 1:
                raise Refused("tag.reconcile_destination")
            row = rows[0]
        if (
            row.get("user", {}).get("login") != login
            or row.get("body") != text
            or str(row.get("issue_url")).lower()
            != f"https://api.github.com/repos/{forge.repo}/issues/{pr}"
        ):
            raise Refused("tag.unverified_destination")
        payload["evidence"] = observe(forge, pr, issues, head)
        deliver(
            authority.provider_call("tag.confirm", {**payload, "comment": row["id"]})
        )
