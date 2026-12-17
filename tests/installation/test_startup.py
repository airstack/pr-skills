"""A T3 route can resume only its own seat. No provider calls."""

import json
import os
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from click.testing import CliRunner

from aos.bundle import registry
from aos.cli import cli
from aos.core.enrollment import host, initialize
from aos.plugins import decode
from scripts.candidate import candidate


class Startup(TestCase):
    def setUp(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        self.repo = base / "checkout"
        self.enterContext(
            patch.dict(
                os.environ,
                AOS_HOST_FILE=str(base / "host"),
                T3CODE_THREAD_ID="test-thread",
                AOS_SEAT="",
                AOS_EXECUTION="",
            )
        )
        candidate(self.repo)
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        host(create=True)
        initialize(self.repo / ".git/aos", "org/test", "node", registry(None), decode)
        self.enterContext(patch("aos.cli.lookup", return_value="node"))
        self.read = self.enterContext(
            patch("aos.plugins.scheduler.github.read", return_value=[])
        )

    def invoke(self, *args, role="director", expected=0):
        result = CliRunner().invoke(
            cli,
            [
                "--repo-root",
                str(self.repo),
                "--raw-json",
                "protocol",
                "pr-" + role,
                "--skill-version",
                "0.9.0",
                *args,
            ],
            catch_exceptions=False,
        )
        self.assertEqual(result.exit_code, expected, result.output[:400])
        return result.output

    def test_admit_resume_and_reject_other_thread(self):
        self.assertIn("would bind", self.invoke("--dry-run"))
        self.read.assert_not_called()
        self.assertIn("No assignment", self.invoke(role="owner", expected=1))
        data = json.loads(self.invoke())["data"]["startup"]
        self.assertEqual(data["action"], "start")
        self.assertTrue(data["fleet"]["fresh"])
        self.assertIn("Role mismatch", self.invoke(role="queue", expected=1))
        again = json.loads(self.invoke("--bind-seat"))["data"]["startup"]
        self.assertEqual(again["binding"], data["binding"])
        self.assertEqual(again["action"], "resume")
        os.environ["T3CODE_THREAD_ID"] = "different"
        self.assertIn("Another root", self.invoke(expected=1))

    def test_unavailable_forge_preserves_binding(self):
        self.read.side_effect = OSError()
        data = json.loads(self.invoke())["data"]["startup"]
        self.assertIn("fleet sync", data["retry"])
        self.assertIn("resume", self.invoke())

    def test_unbound_inspection(self):
        self.invoke()

        def run(*args, expected=0):
            result = CliRunner().invoke(
                cli,
                ["--repo-root", str(self.repo), "--raw-json", *args],
                catch_exceptions=False,
            )
            self.assertEqual(result.exit_code, expected, result.output[:500])
            return result.output

        repo = {
            "id": "node",
            "issues": {"totalCount": 3},
            "pullRequests": {"totalCount": 2},
        }
        with (
            patch("aos.cli.Root._selected", side_effect=AssertionError),
            patch(
                "aos.plugins.threads.t3.show",
                return_value={
                    "threadId": "test-thread",
                    "settled": True,
                    "status": "interrupted",
                    "link": "https://app.t3.codes/threads/local/test-thread",
                },
            ) as show,
            patch(
                "aos.plugins.board.github.GitHub.api",
                return_value={"data": {"repository": repo}},
            ) as api,
        ):
            before = json.loads(run("fleet", "status"))
            api.assert_not_called()
            show.assert_not_called()
            data = json.loads(run("fleet", "status", "--live"))["data"]
            self.assertEqual(
                data["github"], {"state": "live", "open_prs": 2, "open_issues": 3}
            )
            self.assertEqual(data["watcher"]["state"], "off")
            self.assertEqual(show.call_args.args, ("test-thread",))
            receiver = data["roots"][0]["receiver"]
            self.assertTrue(receiver["settled"])
            self.assertEqual(receiver["status"], "interrupted")
            self.assertEqual(
                receiver["link"], "https://app.t3.codes/threads/local/test-thread"
            )
            self.assertNotIn("execution", str(data))
            live = json.loads(run("seat", "inventory", "--live"))["data"]["seats"][0]
            self.assertEqual(live["state"], "active")
            self.assertEqual(live["receiver"], receiver)
            with patch(
                "aos.plugins.threads.receivers.binding",
                side_effect=["t3:test-thread", None],
            ):
                changed = json.loads(run("seat", "inventory", "--live"))["data"][
                    "seats"
                ][0]
                self.assertEqual(changed["receiver"], {"status": "unknown"})
            show.return_value["link"] = "https://app.t3.codes/threads/local/other"
            self.assertNotIn(
                "link",
                json.loads(run("seat", "inventory", "--live"))["data"]["seats"][0][
                    "receiver"
                ],
            )
            from aos.core.api import Refused

            show.side_effect = Refused("thread.read_failed")
            self.assertEqual(
                json.loads(run("seat", "inventory", "--live"))["data"]["seats"][0][
                    "receiver"
                ],
                {"status": "unknown"},
            )
            self.assertEqual(data["inventory"]["seats"][0]["role"], "director")
            inventory = run("seat", "inventory")
            self.assertNotIn("execution", inventory)
            self.assertEqual(json.loads(inventory)["data"], data["inventory"])
            self.assertEqual(
                json.loads(run("service", "watcher", "status"))["state"], "off"
            )
            repo["id"] = "another"
            self.assertEqual(
                json.loads(run("fleet", "status", "--live"))["data"]["github"],
                {"state": "unavailable"},
            )
            api.side_effect = OSError()
            after = json.loads(run("fleet", "status", "--live"))
            self.assertEqual(before["rev"], after["rev"])
            self.assertEqual(after["data"]["github"], {"state": "unavailable"})
        for args in (
            ("fleet", "hold", "maintenance"),
            ("seat", "retire"),
            ("service", "watcher", "start"),
            ("state", "export"),
        ):
            self.assertIn("--operator", run(*args, expected=2))

    def test_protocol_bookends_and_operator_route(self):
        def run(*args):
            result = CliRunner().invoke(
                cli, ["--repo-root", str(self.repo), *args], catch_exceptions=False
            )
            self.assertEqual(result.exit_code, 0, result.output[:300])
            return result.output

        args = ("protocol", "pr-director", "--skill-version", "0.9.0")
        raw = json.loads(run("--operator", "--raw-json", *args))
        preview = run("--operator", *args)
        self.read.assert_not_called()
        self.assertEqual(len(raw["digest"]), 40)
        self.assertTrue(preview.endswith(f"END PROTOCOL [{raw['digest'][:8]}]\n"))
        bound = run(*args)
        self.assertIn("Fleet sync:", bound)
        self.assertEqual(bound.count("END PROTOCOL"), 1)
        head = bound.split("Fleet sync:")[0]
        self.assertIn("Required reading: 3 pages", head)
        for n, page in enumerate(raw["pages"], 1):
            self.assertIn(
                f"{page['path']}  {len(page['text'].splitlines())} lines  [{page['digest'][:8]}]",
                head,
            )
            self.assertIn(f"--- {n}/3 {page['path']}", bound)
            self.assertIn(page["text"].rstrip(), bound)
        self.assertTrue(
            bound.endswith(
                "END PROTOCOL ["
                + head.split("Protocol digest: ")[1].splitlines()[0]
                + "]\n"
            )
        )
        binding = json.loads(self.invoke())["data"]["startup"]["binding"].split()
        seat, execution = [field.split("=")[1] for field in binding[1:]]
        self.assertIn(
            "route: t3:test-thread", run("--operator", "seat", "status", seat)
        )
        self.assertNotIn("route:", run("--as", seat, execution, "seat", "status", seat))
