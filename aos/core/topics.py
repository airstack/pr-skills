"""Resolve display addresses before a call, then pin subscriptions on commit."""

from dataclasses import asdict
import json
import aos
from . import mail, labels
lazy from . import earlier
from .store import Failure
from aos.sdk import Source


def resolve(project, text, board=None):
    address = _resolve(project, text, board)
    if aos.trace and address.startswith(("pr:", "issue:")):
        try:
            aos.trace.named(address)
        except Exception:
            pass
    return address


def _resolve(project, text, board):
    addr = mail.address(text, board or project["board"])
    if addr.startswith("lane:"):
        name, key = labels.lane(addr, project["board"])
        lanes = project["boards"].get(name, {}).get("lanes")
        if lanes is not None and key not in lanes:
            raise Failure("USAGE", message="Unknown lane")
    if not addr.startswith(("pr:", "issue:")):
        return addr
    repos = {b["repo"].lower() for b in project["boards"].values() if b.get("repo")}
    if not repos:
        return addr
    kind, key = addr.split(":")
    if "#" in key:
        repo, n = key.rsplit("#", 1)
        if repo.lower() not in repos:
            raise Failure("USAGE", message="Unknown repository")
        return f"{kind}:{repo.lower()}#{n}"
    selected = project["boards"].get(board, {}).get("repo")
    if selected:
        return f"{kind}:{selected.lower()}#{key}"
    if len(repos) > 1:
        raise Failure(
            "AMBIGUOUS",
            message="Choose one repository",
            choices=[f"{kind}:{repo}#{key}" for repo in sorted(repos)],
        )
    return f"{kind}:{next(iter(repos))}#{key}"


def board_for(project, topic, board=None):
    """Choose a board for a resolved topic before applying controls."""
    default = project["board"]
    boards = project["boards"]
    if not topic.startswith(("pr:", "issue:")) or not any(
        b.get("repo") for b in boards.values()
    ):
        return board or default
    repo = topic.split(":", 1)[1].partition("#")[0].lower()
    matches = [
        name for name, spec in boards.items()
        if spec.get("repo", "").lower() == repo
    ]
    if not matches:
        raise Failure("USAGE", message="Unknown repository")
    if board and board not in matches:
        tracked = boards.get(board, {}).get("repo") or "no repository"
        targets = " or ".join("board:" + name for name in matches)
        raise Failure(
            "USAGE",
            message=f"board:{board} tracks {tracked}. {topic} belongs to {targets}.",
        )
    if board or default in matches:
        return board or default
    if len(matches) == 1:
        return matches[0]
    raise Failure(
        "AMBIGUOUS", message="Choose one board",
        choices=[f"--board {name}" for name in matches],
    )


def source(layers, topic):
    project = layers["project"]
    if not topic.startswith(("pr:", "issue:")) or "#" not in topic:
        return None
    repo = topic.split(":", 1)[1].split("#")[0]
    ids = {
        b.get("repo_id", 0)
        for b in project["boards"].values()
        if b.get("repo", "").lower() == repo
    }
    if len(ids) != 1:
        raise Failure("CONFIG", message="Conflicting repository IDs")
    slots = project["adapters"]
    provider = (
        slots.get("tracker") if topic.startswith("issue:") else slots.get("forge")
    )
    if not provider:
        return None
    earlier.MARGIN  # Load the module here, before `subscribe` needs it in a transaction.
    return Source(
        provider,
        repo,
        ids.pop(),
        topic,
        project["account"],
        tuple(project["bots"]),
        machine=layers["machine_id"],
        host=layers.providers.host(provider),
    )


def subscribe(tx, source, *, created=False):
    """A topic that AOS `created` has no history, so it gets no start."""
    if not source:
        return
    tx.db.execute("INSERT OR IGNORE INTO sources VALUES(?,0,0,0)", (source.key,))
    # A conflict keeps the start of the first subscription.
    # Earlier 0.10 versions accept this cursor and drop the start.
    cursor = None if created or earlier.creating(tx, source) else json.dumps(
        dict(source=source.key, page=1, start=earlier.start(source.key)))
    tx.db.execute(
        """INSERT INTO feeds(id,spec,topic,cursor) VALUES(?,?,?,?) ON CONFLICT(id)
                  DO UPDATE SET spec=excluded.spec,topic=excluded.topic""",
        (source.key, json.dumps(asdict(source)), source.topic, cursor),
    )


def repositories(project):
    return tuple(board["repo"].lower() for board in project["boards"].values() if board.get("repo"))
