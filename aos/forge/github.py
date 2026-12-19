"""GitHub reads and single-attempt mutations with destination reconciliation."""

from shlex import join
from threading import Lock
from urllib.parse import quote

from aos.core import layout

from .facts import Comment, Issue, Link, Outcome, Pull, Repository, Review
from .transport import Client, Collection, DiffTooLarge, ForgeError

_BAD = (KeyError, TypeError, AttributeError, ValueError)


def _login(row):
    return (row["user"] or {}).get("login")


def _comment(row):
    return Comment(
        row["id"],
        _login(row),
        row["html_url"],
        row["body"] or "",
        row["updated_at"],
        created=row.get("created_at"),
    )


def _review(row):
    return Review(
        row["id"],
        _login(row),
        row["html_url"],
        row["body"] or "",
        row.get("submitted_at"),
        row["commit_id"],
        row["state"],
    )


def _decode(rows, convert):
    items = []
    complete = rows.complete
    for row in rows.items:
        try:
            items.append(convert(row))
        except _BAD:
            complete = False
    return Collection(tuple(items), complete)


class GitHub:
    def __init__(self, client: Client):
        self.client = client
        self._repository = None
        self._repo_lock = Lock()

    def _metadata(self, row):
        values = (row["node_id"], row["full_name"], row["default_branch"])
        if not all(isinstance(value, str) and value for value in values):
            raise ValueError("incomplete repository metadata")
        return Repository(self.client.host, *values)

    @property
    def repository(self) -> Repository:
        with self._repo_lock:
            if self._repository is None:
                try:
                    self._repository = self._metadata(
                        self.client.request("repository", "")
                    )
                except _BAD as exc:
                    raise ForgeError("repository unavailable") from exc
            return self._repository

    def _observe_base(self, row):
        # Only the destination repository can supply the default branch.
        try:
            repo = self._metadata(row["base"]["repo"])
        except _BAD:
            return
        if repo.name.casefold() == self.client.repo.casefold():
            with self._repo_lock:
                if self._repository is None:
                    self._repository = repo

    def viewer(self) -> str:
        try:
            return self.client.request("viewer", "/user")["login"]
        except _BAD as exc:
            raise ForgeError("viewer unavailable") from exc

    def _work(self, row, *, pull=False):
        if pull and self._repository is None:
            self._observe_base(row)
        common = (
            self.repository,
            row["number"],
            row["html_url"],
            row["title"],
            row["body"] or "",
            row["state"],
            _login(row),
            row["updated_at"],
            tuple(label["name"] for label in row["labels"]),
        )
        if not pull:
            if "pull_request" in row:
                raise ForgeError("expected issue")
            return Issue(*common)
        head, base = row["head"], row["base"]
        return Pull(
            *common,
            row["node_id"],
            head["ref"],
            (head["repo"] or {}).get("node_id"),
            head["sha"],
            base["ref"],
            base["sha"],
            row["draft"],
            row["merged_at"],
            row["merge_commit_sha"] if row["merged_at"] else None,
            row.get("changed_files"),
        )

    def issue(self, number: int) -> Issue:
        try:
            return self._work(self.client.request("issue", f"issues/{number}"))
        except _BAD as exc:
            raise ForgeError("issue unavailable") from exc

    def pull(self, number: int) -> Pull:
        try:
            return self._work(self.client.request("pull", f"pulls/{number}"), pull=True)
        except _BAD as exc:
            raise ForgeError("pull unavailable") from exc

    def issues(self, *, all_states=False) -> Collection[Issue]:
        rows = self.client.pages(
            "issues", "issues?state=all" if all_states else "issues"
        )
        return _decode(
            Collection(
                tuple(row for row in rows.items if "pull_request" not in row),
                rows.complete,
            ),
            self._work,
        )

    def pulls(self, *, all_states=False) -> Collection[Pull]:
        rows = self.client.pages("pulls", "pulls?state=all" if all_states else "pulls")
        return _decode(rows, lambda row: self._work(row, pull=True))

    def comments(self, number: int) -> Collection[Comment]:
        return _decode(
            self.client.pages("comments", f"issues/{number}/comments"), _comment
        )

    def reviews(self, number: int) -> Collection[Review]:
        return _decode(self.client.pages("reviews", f"pulls/{number}/reviews"), _review)

    def paths(self, pr: Pull) -> Collection[str]:
        rows = self.client.pages("paths", f"pulls/{pr.number}/files")
        result = _decode(rows, lambda row: row["filename"])
        previous = tuple(
            row["previous_filename"]
            for row in rows.items
            if isinstance(row.get("previous_filename"), str)
        )
        # GitHub truncates the files endpoint at 3000.
        return Collection(
            tuple(dict.fromkeys(result.items + previous)),
            result.complete
            and len(rows.items) == pr.changed_files
            and self._current(pr),
        )

    def diff(self, pr: Pull) -> str:
        try:
            result = self.client.request(
                "diff",
                f"pulls/{pr.number}",
                headers={"Accept": "application/vnd.github.diff"},
            )
        except DiffTooLarge:
            from .local_diff import pinned_diff

            result = pinned_diff(self.client.root, pr)
        if not isinstance(result, str) or not self._current(pr):
            raise ForgeError("diff unavailable or revision changed")
        return result

    def closing_links(self, pr: Pull) -> Collection[Link]:
        query = """query Links($id: ID!, $after: String) {
          node(id:$id) { ... on PullRequest {
            closingIssuesReferences(first:100,after:$after) {
              nodes { repository { id } number url title state }
              pageInfo { hasNextPage endCursor }
            }
          } }
        }"""
        items = []
        cursor = None
        for _ in range(100):
            try:
                result = self.client.request(
                    "links",
                    "/graphql",
                    method="POST",
                    data={"query": query, "variables": {"id": pr.id, "after": cursor}},
                )
                links = result["data"]["node"]["closingIssuesReferences"]
                for row in links["nodes"]:
                    items.append(
                        Link(
                            row["repository"]["id"],
                            row["number"],
                            row["url"],
                            row["title"],
                            row["state"].lower(),
                        )
                    )
                info = links["pageInfo"]
                if info["hasNextPage"] is False:
                    return Collection(tuple(items), True)
                if not info["endCursor"] or cursor == info["endCursor"]:
                    break
                cursor = info["endCursor"]
            except (ForgeError, *_BAD):
                break
        return Collection(tuple(items), False)

    def _current(self, pr: Pull, *, body=False):
        if self.repository != pr.repository:
            return False
        now = self.pull(pr.number)
        return (now.id, now.head, now.target, now.base, now.state) == (
            pr.id,
            pr.head,
            pr.target,
            pr.base,
            "open",
        ) and (not body or now.body == pr.body)

    def _inspection(self, path, *, paginate=False):
        args = [
            layout.directory(self.client.root) + "/aos",
            "gh",
            "api",
            "--hostname",
            self.client.host,
        ]
        if paginate:
            args.append("--paginate")
        return join([*args, f"repos/{self.client.repo}/{path}"])

    def _write(
        self,
        operation,
        path,
        data,
        verify,
        inspect,
        *,
        method="POST",
        expected=None,
        check_body=False,
        receipt=lambda row: row["html_url"],
    ):
        command = self._inspection(
            inspect,
            paginate=operation in {"create_issue", "create_pull", "comment", "review"},
        )
        try:
            if expected and not self._current(expected, body=check_body):
                return Outcome("rejected", command, reason="precondition changed")
        except ForgeError as exc:
            return Outcome("rejected", command, reason=str(exc))
        try:
            response = self.client.request(operation, path, method=method, data=data)
            identity = receipt(response)
            if identity:
                pull = None
                if operation == "create_pull":
                    try:
                        pull = self._work(response, pull=True)
                    except (ForgeError, *_BAD):
                        pass  # The URL still confirms creation. Let the caller refresh.
                return Outcome("observed", command, identity, pull=pull)
        except ForgeError as exc:
            if not exc.uncertain:
                return Outcome("rejected", command, reason=str(exc))
        except _BAD:
            pass
        try:
            identity = verify()
            if identity:
                return Outcome("observed", command, identity)
        except (ForgeError, *_BAD):
            pass
        return Outcome("uncertain", command)

    def create_issue(self, title: str, body: str, *, marker: str) -> Outcome:
        if not marker or marker not in body:
            raise ValueError("missing action marker")

        def verify():
            author = self.viewer()
            return next(
                (
                    i.url
                    for i in self.issues(all_states=True).items
                    if i.author == author
                    and marker in i.body
                    and body == i.body
                    and title == i.title
                ),
                None,
            )

        return self._write(
            "create_issue",
            "issues",
            {"title": title, "body": body},
            verify,
            "issues?state=all",
        )

    def create_pull(
        self, title: str, body: str, *, branch: str, head: str, target: str, draft=True
    ) -> Outcome:
        def verify():
            author = self.viewer()
            return next(
                (
                    p.url
                    for p in self.pulls(all_states=True).items
                    if p.author == author
                    and p.state == "open"
                    and p.source == self.repository.id
                    and (p.branch, p.head, p.target) == (branch, head, target)
                ),
                None,
            )

        try:
            tip = self.client.request("branch", f"git/ref/heads/{quote(branch)}")[
                "object"
            ]["sha"]
        except (ForgeError, *_BAD):
            tip = None
        if tip != head or not head:
            return Outcome(
                "rejected",
                self._inspection(f"git/ref/heads/{quote(branch)}"),
                reason="branch head changed or unavailable",
            )
        return self._write(
            "create_pull",
            "pulls",
            {
                "title": title,
                "body": body,
                "head": branch,
                "base": target,
                "draft": draft,
            },
            verify,
            "pulls?state=all",
            receipt=lambda row: row["html_url"] if row["head"]["sha"] == head else None,
        )

    def update_body(self, pr: Pull, body: str) -> Outcome:
        path = f"pulls/{pr.number}"
        return self._write(
            "update_body",
            path,
            {"body": body},
            lambda: pr.url if self.pull(pr.number).body == body else None,
            path,
            method="PATCH",
            expected=pr,
            check_body=True,
        )

    def comment(self, item: Issue, body: str, *, marker: str) -> Outcome:
        if not marker or marker not in body or item.repository != self.repository:
            raise ValueError("invalid comment destination or action marker")
        path = f"issues/{item.number}/comments"

        def verify():
            author = self.viewer()
            return next(
                (
                    c.url
                    for c in self.comments(item.number).items
                    if c.author == author and c.body == body
                ),
                None,
            )

        return self._write(
            "comment",
            path,
            {"body": body},
            verify,
            path,
            expected=item if isinstance(item, Pull) else None,
        )

    def landing_note(self, pr: Pull, body: str, *, marker: str) -> Outcome:
        """Post only after observing the exact merged PR, even when now closed."""
        observed = self.pull(pr.number)
        if not observed.merged_at or (observed.id, observed.head, observed.target) != (
            pr.id,
            pr.head,
            pr.target,
        ):
            return Outcome("rejected", pr.url, reason="merge not confirmed")
        issue = Issue(**{k: getattr(observed, k) for k in Issue.__dataclass_fields__})
        return self.comment(issue, body, marker=marker)

    def edit_comment(self, previous: Comment, body: str) -> Outcome:
        path = f"issues/comments/{previous.id}"

        def read():
            return _comment(self.client.request("read_comment", path))

        try:
            if read() != previous or previous.author != self.viewer():
                return Outcome(
                    "rejected",
                    self._inspection(path),
                    reason="comment changed or wrong author",
                )
        except (ForgeError, *_BAD):
            return Outcome(
                "rejected", self._inspection(path), reason="comment unavailable"
            )

        return self._write(
            "edit_comment",
            path,
            {"body": body},
            lambda: previous.url if read().body == body else None,
            path,
            method="PATCH",
        )

    def review(self, pr: Pull, event: str, body: str, *, marker: str) -> Outcome:
        state = {
            "APPROVE": "APPROVED",
            "REQUEST_CHANGES": "CHANGES_REQUESTED",
            "COMMENT": "COMMENTED",
        }[event]
        if not marker or marker not in body:
            raise ValueError("missing action marker")
        path = f"pulls/{pr.number}/reviews"

        def verify():
            author = self.viewer()
            return next(
                (
                    r.url
                    for r in self.reviews(pr.number).items
                    if r.author == author
                    and (r.body, r.head, r.state) == (body, pr.head, state)
                ),
                None,
            )

        return self._write(
            "review",
            path,
            {"event": event, "commit_id": pr.head, "body": body},
            verify,
            path,
            expected=pr,
        )

    def ready(self, pr: Pull) -> Outcome:
        query = """mutation Ready($id:ID!) {
          markPullRequestReadyForReview(input:{pullRequestId:$id}) { pullRequest { url } }
        }"""

        def verify():
            now = self.pull(pr.number)
            if (now.id, now.head, now.target, now.draft) == (
                pr.id,
                pr.head,
                pr.target,
                False,
            ):
                return now.url
            return None

        return self._write(
            "ready",
            "/graphql",
            {"query": query, "variables": {"id": pr.id}},
            verify,
            f"pulls/{pr.number}",
            expected=pr,
            receipt=lambda row: row["data"]["markPullRequestReadyForReview"][
                "pullRequest"
            ]["url"],
        )

    def merge(self, pr: Pull, *, method: str) -> Outcome:
        path = f"pulls/{pr.number}"

        def verify():
            now = self.pull(pr.number)
            if (now.id, now.head, now.target) == (pr.id, pr.head, pr.target):
                return now.merge_commit
            return None

        return self._write(
            "merge",
            path + "/merge",
            {"sha": pr.head, "merge_method": method},
            verify,
            path,
            method="PUT",
            expected=pr,
            receipt=lambda row: row["sha"] if row["merged"] else None,
        )
