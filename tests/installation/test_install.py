"""A real Git worktree and a fully offline, pinned launcher installation."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from aos.core.watcher import client
from tests.integration.support import until


class Distribution(unittest.TestCase):
    def test_one_prepared_runtime_across_linked_checkouts(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        repo = base / "primary"
        linked = base / "linked"
        cache = base / "private"
        script = Path(__file__).resolve().parents[2] / "scripts/package.py"
        env = {
            "AOS_RAW_JSON": "1",
            "LANG": "C.UTF-8",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "PATH": str(base) + os.pathsep + os.environ["PATH"],
            "AOS_RUNTIME_CACHE": str(cache),
            "AOS_HOST_FILE": str(base / "host"),
        }

        def run(cwd, *args, code=0, **bindings):
            result = subprocess.run(
                args,
                cwd=cwd,
                check=False,
                env={**env, **bindings},
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(
                result.returncode, code, (result.stdout[:400], result.stderr[:400])
            )
            return result.stdout

        def package(action, destination, code=0):
            return run(base, sys.executable, script, action, destination, code=code)

        pin = json.loads(package("build", repo))["pin"]
        launcher = ".aos-pr-skills/aos"
        package("build", repo, 2)
        run(repo, launcher, "--help", code=2)
        self.assertFalse(run(repo, launcher, "hook", "observe", "claude"))
        package("prepare", repo)
        self.assertIn("Commands", run(repo, launcher, "--help"))
        for args in (
            ("init", "-q"),
            ("add", ".aos-pr-skills"),
            (
                "-c",
                "user.email=dev@example.invalid",
                "-c",
                "user.name=test",
                "commit",
                "-qm",
                "pin",
            ),
            ("worktree", "add", "-qd", str(linked)),
        ):
            run(repo, "git", *args)
        self.assertEqual(json.loads(package("verify", linked))["pin"], pin)
        package("prepare", linked)
        self.assertEqual(list(cache.iterdir()), [cache / pin])
        self.assertIn("Example", run(linked, launcher, "board", "show", "--help"))
        run(linked, launcher, "board", "show", "--repo", "--help", code=2)
        self.assertFalse((repo / ".git/aos").exists())
        sub = linked / "nested"
        sub.mkdir()
        self.assertEqual(
            run(
                sub,
                linked / launcher,
                "git",
                "rev-parse",
                "--show-prefix",
                AOS_SEAT="stale",
            ),
            "nested/\n",
        )
        self.assertIn(
            "Would run gh", run(linked, launcher, "--dry-run", "gh", "pr", "create")
        )
        self.assertFalse((repo / ".git/aos").exists())
        gh = base / "gh"
        gh.write_text("""#!/bin/sh
case "$*" in
*repos/example/project*) echo '{"node_id":"R_123","full_name":"example/project"}' ;;
*) exit 1 ;;
esac
""")
        gh.chmod(0o700)
        run(repo, launcher, "--operator", "host", "enroll")
        meta = json.loads(
            run(
                repo,
                launcher,
                "--operator",
                "fleet",
                "init",
                "--repo",
                "example/project",
            )
        )
        run(
            repo,
            launcher,
            "--operator",
            "call",
            "seat.bind",
            json.dumps(
                {
                    "seat": "lead",
                    "execution": "d1",
                    "identity": "a",
                    "role": "director",
                    "route": "t3:lead",
                    "routing_verified": True,
                }
            ),
        )
        actor = {"AOS_SEAT": "lead", "AOS_EXECUTION": "d1"}
        result = json.loads(
            run(linked, launcher, "call", "seat.status", '{"seat":"lead"}', **actor)
        )
        self.assertEqual(result["data"]["execution"], "d1")
        self.assertEqual(
            json.loads(run(linked, launcher, "state", "describe", **actor))["fleet"],
            meta["fleet"],
        )
        snapshot = json.loads(
            run(
                linked,
                sys.executable,
                "-B",
                "-E",
                "-s",
                "-S",
                ".aos-pr-skills/pr-telemetry-fleet.py",
                "status",
                "--api",
                "1",
            )
        )
        self.assertEqual(snapshot["fleet"]["id"], meta["fleet"])
        self.assertEqual(snapshot["coverage"]["native_unknown"], 1)
        self.assertEqual(
            json.loads(run(linked, launcher, "--operator", "telemetry", "status")),
            snapshot,
        )
        root = repo / ".git/aos"
        config = repo / ".aos-pr-skills/config"
        config.mkdir(exist_ok=True)
        (config / "pr-skills.local.env").write_text('AOS_HISTORY="yes"\n')
        (root / "watch.env").write_text("AOS_UNIFIED_WATCH=yes\nAOS_WATCH_TIMEOUT=5\n")
        seat = {"AOS_SEAT": "ops", "AOS_EXECUTION": "e2"}
        run(
            repo,
            launcher,
            "call",
            "seat.bind",
            json.dumps(
                {
                    "seat": "ops",
                    "execution": "e2",
                    "identity": "jo",
                    "role": "coordinator",
                    "parent": "lead",
                    "lane": "deploy",
                    "routing_verified": True,
                    "route": "t3:ops",
                }
            ),
            **actor,
        )

        def stop():
            if client.status(root)["state"] != "off":
                run(repo, launcher, "--operator", "service", "watcher", "stop")
                until(lambda: client.status(root)["state"] == "off")

        try:
            with subprocess.Popen(
                [launcher, "watch"],
                cwd=linked,
                env={**env, **seat},
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            ) as waiter:
                try:
                    until(lambda: client.status(root).get("waiting") == 1)
                    run(
                        repo,
                        launcher,
                        "inbox",
                        "send",
                        "note7",
                        "--target",
                        "seat/ops",
                        "--subject",
                        "followup",
                        **actor,
                    )
                    out, err = waiter.communicate(timeout=7)
                    self.assertEqual(waiter.returncode, 0, err)
                    delivery = json.loads(out)["delivery"]
                    self.assertIn("5s", err)
                finally:
                    if waiter.poll() is None:
                        waiter.kill()
            stop()
            # A fresh service and a different checkout must return the same obligation.
            self.assertEqual(
                json.loads(run(repo, launcher, "watch", "--timeout", "0", **seat))[
                    "delivery"
                ],
                delivery,
            )
            run(repo, launcher, "ack", delivery["id"], code=1, **actor)
            run(linked, launcher, "ack", delivery["id"], **seat)
            self.assertIsNone(
                json.loads(run(linked, launcher, "wait", **seat))["delivery"]
            )
            self.assertEqual(
                json.loads(run(linked, launcher, "inbox", "read", "note7", **seat))[
                    "data"
                ]["subject"],
                "followup",
            )
        finally:
            stop()
        activity = json.loads(run(linked, launcher, "--operator", "activity"))
        self.assertGreaterEqual(activity["events"]["watch.requested"], 2)
        self.assertIn("operation/inbox.send", activity["calls"])
        self.assertNotIn("note7", json.dumps(activity))
        run(linked, launcher, "state", "export", code=2)
        run(linked, launcher, "--operator", "state", "export", code=2, **actor)
        run(linked, launcher, "--as", "lead", "d1", "state", "export", code=2)
        run(linked, launcher, "state", "describe", code=2, AOS_SEAT="lead")
        self.assertFalse(run(linked, "git", "status", "--porcelain"))
        cached = next((cache / pin).glob("lib/python*/site-packages/aos/plugins.json"))
        cached.write_text("{}")
        package("prepare", linked, 2)
        (linked / ".aos-pr-skills/runtime/aos/plugins.json").write_text("{}")
        package("verify", linked, 2)
