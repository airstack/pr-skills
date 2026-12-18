"""Run five installed launcher processes against a local origin and a fake gh."""

import json
import os
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


def github(state, method, path, data):
    repo = {"node_id": "R", "full_name": "org/example", "default_branch": "main"}
    user = {"login": "shared"}
    url = "https://example.invalid/org/example/pull/203"
    now = "2026-12-18T12:00:00Z"
    head = state["head"]
    pr = state.get("pr")
    if path == "user":
        return user
    if path == "repos/org/example":
        return repo
    path = path.removeprefix("repos/org/example/")
    if path == "git/ref/heads/work":
        return {"object": {"sha": head}}
    if path == "pulls" and method == "POST":
        state["pr"] = dict(
            data,
            node_id="P",
            number=203,
            html_url=url,
            state="open",
            user=user,
            labels=[],
            updated_at=now,
            merged_at=None,
            head={"ref": data["head"], "sha": head, "repo": repo},
            base={"ref": data["base"], "sha": state["base"]},
        )
        return state["pr"]
    if path == "pulls":
        return [pr] if pr else []
    if path == "pulls/203":
        return pr
    if path == "graphql" and "mutation Ready" in data["query"]:
        pr["draft"] = False
        return {
            "data": {"markPullRequestReadyForReview": {"pullRequest": {"url": url}}}
        }
    if path == "graphql" and "query Links" in data["query"]:
        links = {"nodes": [], "pageInfo": {"hasNextPage": False}}
        return {"data": {"node": {"closingIssuesReferences": links}}}
    if path == "issues/1":
        return {
            "number": 1,
            "html_url": url,
            "title": "Fix",
            "body": "",
            "user": user,
            "labels": [],
            "updated_at": now,
            "state": pr["state"],
        }
    if path == "issues/203/comments":
        comments = state["comments"]
        if method == "GET":
            return comments
        index = len(comments) + 1
        comments.append(
            dict(
                data,
                id=index,
                user=user,
                updated_at=now,
                html_url=f"{url}#issuecomment-{index}",
            )
        )
        return comments[-1]
    if path == "pulls/203/merge" and method == "PUT":
        state["merges"].append(data)
        pr.update(state="closed", merged_at=now, merge_commit_sha="f" * 40)
        return {"merged": True, "sha": pr["merge_commit_sha"]}
    return {
        "pulls/203/reviews": [],
        "actions/runs": {"workflow_runs": []},
        f"commits/{head}/check-runs": {"check_runs": []},
        f"commits/{head}/statuses": [{"id": 1, "context": "unit", "state": "success"}],
        "rules/branches/main": [],
        "branches/main": {"protection": {"enabled": False}},
    }[path]


def gh():
    method, endpoint = sys.argv[5:7]
    path = endpoint.partition("?")[0]
    file = Path(__file__).with_name("state.json")
    state = json.loads(file.read_text())
    if "Accept: application/vnd.github.diff" in sys.argv:
        print(state["diff"])
        return
    data = json.load(sys.stdin) if "--input" in sys.argv else None
    result = github(state, method, path, data)
    # Concurrent reads must never truncate the fixture or replace a newer write.
    if method != "GET" and (path != "graphql" or "mutation Ready" in data["query"]):
        file.write_text(json.dumps(state))
    print(json.dumps(result))


class InstalledFlow(unittest.TestCase):
    def test_five_calls(self):
        from unittest.mock import patch

        from aos.distribution.packaging import prepare
        from scripts.candidate import candidate

        base = Path(self.enterContext(TemporaryDirectory()))
        repo = base / "checkout"
        candidate(repo)
        fake = base / "gh"
        fake.write_text("#!/usr/bin/env python3\n" + Path(__file__).read_text())
        fake.chmod(0o755)
        env = dict(
            os.environ,
            PATH=f"{base}:{os.environ['PATH']}",
            AOS_RUNTIME_CACHE=str(base / "cache"),
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_ALLOW_PROTOCOL="file",
            AOS_SEAT="",
            AOS_EXECUTION="",
        )

        def git(*args):
            return subprocess.check_output(
                ["git", *args], cwd=repo, env=env, text=True
            ).strip()

        git("init", "-q", "-b", "main")
        git("config", "user.name", "Fixture")
        git("config", "user.email", "fixture@example.invalid")
        git("init", "--bare", "-q", base / "origin")
        git("remote", "add", "origin", base / "origin")
        git("commit", "--allow-empty", "-qm", "Base")
        git("push", "-q", "origin", "main")
        git("remote", "set-head", "origin", "main")
        git("switch", "-qc", "work")
        (repo / "lib.py").write_text("answer = 42\n")
        git("add", "lib.py")
        git("commit", "-qm", "Fix answer")
        head = git("rev-parse", "HEAD")
        file = base / "state.json"
        file.write_text(
            json.dumps(
                {
                    "head": head,
                    "base": git("rev-parse", "main"),
                    "diff": git("diff", "main"),
                    "comments": [],
                    "merges": [],
                }
            )
        )
        with patch.dict(os.environ, env):
            prepare(repo)

        def call(*args):
            result = subprocess.run(
                [".aos-pr-skills/aos", "--repo", "org/example", "pr", *args, "--json"],
                cwd=repo,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            return json.loads(result.stdout)["data"]

        self.assertEqual(call("create", "--closes", "1")["closes"], [1])
        self.assertEqual(git("ls-remote", "origin", "refs/heads/work").split()[0], head)
        self.assertEqual(call("ready", "203")["openings"], {"regular": 1})
        review = call("review", "203", "--agent", "reader")
        self.assertEqual(review["head"], head)
        self.assertEqual(review["tests"]["state"], "passed")
        self.assertIn("answer = 42", review["diff"])
        self.assertTrue(call("approve", "203", "--agent", "reader")["signoff"])
        result = call("merge", "203")
        with sqlite3.connect(repo / ".git/aos/events.sqlite") as db:
            rows = db.execute(
                "SELECT value,exit_code FROM traces JOIN strings ON operation_id=strings.id ORDER BY traces.id"
            ).fetchall()
            self.assertEqual(
                rows,
                [
                    (op, 0)
                    for op in (
                        "pr.create",
                        "pr.ready",
                        "pr.review",
                        "pr.approve",
                        "pr.merge",
                    )
                ],
            )
            self.assertEqual(
                db.execute(
                    "SELECT count(distinct trace_key) FROM spans JOIN strings ON operation_id=strings.id WHERE value='forge.request'"
                ).fetchone()[0],
                5,
            )
            self.assertNotIn("answer = 42", "".join(db.iterdump()))
        db.close()
        self.assertEqual(result["merged"], "f" * 40)
        self.assertEqual(result["concerns"], [])
        self.assertEqual(result["issue_states"], {"1": "closed"})
        self.assertEqual(
            json.loads(file.read_text())["merges"],
            [{"sha": head, "merge_method": "squash"}],
        )


if __name__ == "__main__":
    gh()
