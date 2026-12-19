"""The actor publishes. Only fully verified destinations become local orders."""

import fcntl
import json
import os
import re
import subprocess
from contextlib import contextmanager
from contextvars import ContextVar

from aos.core.api import Refused
from aos.core.registry import digest

# A surviving gh child must keep the shared flock if the publisher exits.
_PUBLISH_FDS = ContextVar("board_publish_fds", default=())


class GitHub:
    def __init__(self, repo):
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo) or set(
            repo.split("/")
        ) & {".", ".."}:
            raise ValueError("expected OWNER/REPOSITORY")
        self.repo = repo.lower()

    def api(self, path, body=None, *, method=None):
        args = ["gh", "api", "--hostname", "github.com", path]
        if body is not None:
            args.extend(["--method", method or "POST", "--input", "-"])
        elif method:
            args.extend(["--method", method])
        try:
            proc = subprocess.run(
                args,
                input=json.dumps(body).encode() if body is not None else None,
                pass_fds=_PUBLISH_FDS.get(),
                capture_output=True,
                timeout=15,
                check=True,
            )
            return json.loads(proc.stdout)
        except (ValueError, subprocess.SubprocessError, OSError) as exc:
            raise OSError(
                "GitHub result unavailable. Reconcile the same intent before retrying."
            ) from exc

    def bootstrap(self, base):
        from aos.core import layout
        from aos.plugins.rounds.github import _file

        tree = self.api(f"repos/{self.repo}/git/trees/{base}")
        if tree.get("truncated", True):
            raise ValueError("incomplete policy tree")
        for item in tree["tree"]:
            if item["path"] == ".aos.env":
                if item["mode"] not in ("100644", "100755") or item["size"] > 4096:
                    raise ValueError("invalid bootstrap")
                return layout.parse(_file(self, base, ".aos.env"))
        return None

    def issue(self, board):
        return self.api(f"repos/{self.repo}/issues/{board}")

    def active(self):
        rows = self.api(
            f"repos/{self.repo}/issues?labels=active-board&state=open&per_page=2"
        )
        if not isinstance(rows, list) or len(rows) != 1 or "pull_request" in rows[0]:
            raise Refused("board.expected_one_active_issue")
        return rows[0]

    def comments(self, board):
        for page in range(1, 101):
            rows = self.api(
                f"repos/{self.repo}/issues/{board}/comments?per_page=100&page={page}"
            )
            if not isinstance(rows, list) or any(not isinstance(r, dict) for r in rows):
                raise OSError("incomplete comments")
            yield from rows
            if len(rows) < 100:
                return
        raise OSError("board exceeds reconciliation budget")

    def post(self, board, body):
        return self.api(f"repos/{self.repo}/issues/{board}/comments", {"body": body})


def header(state):
    return f"<!-- aos fleet={state.fleet} primary={state.producer} epoch={state.epoch} schema=2 -->"


def verify(issue, state):
    lines = (issue.get("body") or "").splitlines()
    if [line for line in lines if line.startswith("<!-- aos fleet=")] != [
        header(state)
    ] or "pull_request" in issue:
        raise Refused("board.authority_mismatch")
    number = issue.get("number")
    if type(number) is not int or number < 1:
        raise Refused("board.invalid_issue")
    return number


@contextmanager
def publication_guard(authority, *, repair=False):
    """Exclude absence checks while a local publisher can still send a comment."""
    # The directory is shared by linked worktrees. No state transaction spans I/O.
    fd = os.open(authority.store.directory, os.O_DIRECTORY | os.O_RDONLY)
    try:
        mode = fcntl.LOCK_EX if repair else fcntl.LOCK_SH
        try:
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Refused("board.publisher_busy") from exc
        token = _PUBLISH_FDS.set(() if repair else (fd,))
        try:
            yield
        finally:
            _PUBLISH_FDS.reset(token)
    finally:
        os.close(fd)


def publish(authority, forge, lane, body, intent, *, report=False):
    with publication_guard(authority):
        return _publish(authority, forge, lane, body, intent, report)


def _destination(forge, state, board, tag):
    # A timeout may have happened before or after GitHub accepted the post.
    # Do not infer absence from an empty or partial page.
    if verify(forge.issue(board), state) != board:
        raise Refused("board.authority_mismatch")
    matches = [row for row in forge.comments(board) if tag in (row.get("body") or "")]
    if len(matches) != 1:
        raise Refused("board.reconcile_destination")
    return matches[0]


def _original(row, prior, login, action, body, tag):
    text = row["body"]
    if digest([login, text]) != prior["fingerprint"]:
        raise Refused("board.unverified_destination")
    # Only managed attribution can vary. Compare the entire first line
    # without its optional model field, then the exact prose up to the tag.
    header, _, rest = text.partition("\n")
    header = re.sub(r" model=[^ ]+(?= v=2 -->$)", "", header)
    if header != action or rest.partition(tag)[0] != body.rstrip() + "\n\n":
        raise Refused("board.intent_reused")
    return text


def _publish(authority, forge, lane, body, intent, report):
    if not body.strip() or len(body.encode()) > 32000 or "<!-- aos " in body:
        raise Refused("board.invalid_body")
    state = authority.state
    current = verify(forge.active(), state)
    login = forge.api("user").get("login")
    if not login:
        raise Refused("board.author_required")
    marker = digest(
        [state.fleet, state.epoch, forge.repo, authority.caller.seat, intent, lane]
    )
    tag = f"<!-- aos directive={state.fleet}:{marker} lane={lane} -->"
    if "<!-- @aos" in body:
        raise Refused("board.invalid_body")
    seat = authority.call("seat.status", {"seat": authority.caller.seat})
    if seat.exit_code:
        return seat
    role = "coordinator" if report else "director"
    if seat.data["role"] != role:
        raise Refused("board.sender_mismatch")
    kind = "lane-report" if report else "directive"
    action = f"<!-- @aos action={kind} skill=pr-{role} agent={authority.caller.seat} lane={lane} v=2 -->"
    text = action + "\n" + body.rstrip() + "\n\n" + tag
    from aos.plugins.tags.signature import attributed

    text = attributed(authority, f"pr-{role}", text, current, kind)
    recovered = None
    raw = state.read("publication/" + marker)[1]
    if raw:
        prior = json.loads(raw)
        if prior["phase"] != "absent" and prior["fingerprint"] != digest([login, text]):
            # Recover the original signed or legacy unsigned comment when
            # settings changed. Never post again under the original intent.
            recovered = _destination(forge, state, prior["board"], tag)
            text = _original(recovered, prior, login, action, body, tag)
    payload = {
        "board": current,
        "lane": lane,
        "marker": marker,
        "repo": digest(forge.repo),
        "fingerprint": digest([login, text]),
    }
    result = authority.provider_call("board.prepare", payload)
    if result.exit_code:
        return result
    board = result.data["board"]
    payload["board"] = board
    if result.data["phase"] == "confirmed" and recovered is None:
        return authority.provider_call(
            "board.confirm", {**payload, "comment": result.data["comment"]}
        )
    if result.code == "committed":
        # Only the winner of prepare can post, even after a simultaneous retry.
        if verify(forge.active(), state) != board:
            raise Refused("board.rotated_reconcile_first")
        destination = forge.post(board, text)
    else:
        destination = recovered or _destination(forge, state, board, tag)
    if (
        not isinstance(destination, dict)
        or destination.get("body") != text
        or (destination.get("user") or {}).get("login") != login
        or str(destination.get("issue_url")).lower()
        != f"https://api.github.com/repos/{forge.repo}/issues/{board}"
        or type(destination.get("id")) is not int
        or destination["id"] < 1
        or (
            result.data["phase"] == "confirmed"
            and destination["id"] != result.data["comment"]
        )
    ):
        raise Refused("board.unverified_destination")
    return authority.provider_call(
        "board.confirm", {**payload, "comment": destination["id"]}
    )
