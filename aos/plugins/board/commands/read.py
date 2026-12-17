import click

from aos.core.api import Refused
from aos.core.context import deliver, emit
from aos.core.registry import digest

from ..github import GitHub


@click.command()
@click.argument("order")
@click.option("--ack", is_flag=True, help="Record that this order was read.")
@click.pass_obj
def read(workspace, order, ack):
    """Fetch the verified directive before advancing the lane.

    Example
      aos --as c c1 board read ORDER --ack
    """
    with workspace.authority() as authority:
        response = authority.call("board.lookup", {"order": order})
        if response.exit_code:
            return deliver(response)
        data = response.data
        if workspace.managed:
            repo = workspace.repository
            workspace.verify_repository(repo)
            record = GitHub(repo).api(f"repos/{repo}/issues/comments/{data['comment']}")
            if (
                record.get("id") != data["comment"]
                or str(record.get("issue_url")).lower()
                != f"https://api.github.com/repos/{repo}/issues/{data['board']}"
                or digest([(record.get("user") or {}).get("login"), record.get("body")])
                != data["fingerprint"]
            ):
                raise Refused("board.comment_changed")
            data["body"] = record["body"]
        if ack:
            marked = authority.provider_call("board.read", {"order": order})
            if marked.exit_code:
                return deliver(marked)
            data["read"] = True
        emit(data)
