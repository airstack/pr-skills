from aos.core.api import Refused

from .github import GitHub


def lookup(repo):
    api = GitHub(repo)
    details = api.api("repos/" + api.repo)
    node = details.get("node_id")
    if (
        not isinstance(node, str)
        or not node
        or details.get("full_name", "").lower() != api.repo
    ):
        raise Refused("fleet.repository_mismatch")
    return node
