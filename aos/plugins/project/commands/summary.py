import click

from aos.core.context import deliver
from aos.core.watcher import client
from aos.core.watcher.config import settings
from aos.plugins.board.github import GitHub
from aos.plugins.seats.inventory import public_inventory


def github_counts(ws):
    if not ws.repository:
        return {"state": "unavailable"}
    owner, name = ws.repository.split("/")
    try:
        response = GitHub(ws.repository).api(
            "graphql",
            {
                "query": """query($owner:String!,$name:String!) {
                repository(owner:$owner,name:$name) {
                    id issues(states:OPEN){totalCount} pullRequests(states:OPEN){totalCount}
                }
            }""",
                "variables": {"owner": owner, "name": name},
            },
        )
        repo = response["data"]["repository"]
        counts = {
            "open_issues": repo["issues"]["totalCount"],
            "open_prs": repo["pullRequests"]["totalCount"],
        }
        if (
            not response.get("errors")
            and repo["id"] == ws.node
            and all(type(n) is int and n >= 0 for n in counts.values())
        ):
            return {"state": "live", **counts}
    except (OSError, ValueError, TypeError, KeyError):
        pass
    return {"state": "unavailable"}


@click.command("status")
@click.option(
    "--live",
    is_flag=True,
    help="Check GitHub counts and root threads without changing fleet state.",
)
@click.pass_obj
def summary(ws, live):
    """Inspect registrations, work, pauses and snapshot freshness without binding.

    Example
      aos fleet status --live
    """
    with ws.authority(readonly=True) as authority:
        result = authority.call("project.status", {})
        if result.exit_code:
            deliver(result)
        if ws.observer:
            page = authority.call("seat.inventory", {})
            result.data["inventory"] = (
                public_inventory(page.data)
                if not page.exit_code and page.rev == result.rev
                else {"state": "unavailable"}
            )
    if ws.managed:
        try:
            result.data["watcher"] = {
                **client.status(ws.root),
                "enabled": settings(ws.root).enabled,
            }
        except (OSError, ValueError):
            result.data["watcher"] = {"state": "unavailable"}
    if live:
        result.data["github"] = github_counts(ws)
        if ws.managed:
            from aos.plugins.threads.receivers import receivers

            with ws.authority(readonly=True) as authority:
                result.data["roots"] = receivers(authority)
    deliver(result)
