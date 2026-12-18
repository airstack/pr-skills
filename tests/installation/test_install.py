"""A real Git worktree and a fully offline, pinned launcher installation."""

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory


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
        self.assertIn("Inspect", run(linked, launcher, "board", "landing", "--help"))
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
        self.assertTrue((repo / ".git/aos/events.sqlite").is_file())
        self.assertFalse((repo / ".git/aos/managed").exists())

        def collect(*args):
            return json.loads(
                run(
                    linked,
                    sys.executable,
                    "-B",
                    "-E",
                    "-s",
                    "-S",
                    ".aos-pr-skills/pr-telemetry-fleet.py",
                    *args,
                    "--api",
                    "2",
                )
            )

        meta = collect("status")["stores"]["events"]
        page = collect(
            "events",
            "--source",
            meta["source"],
            "--generation",
            meta["generation"],
            "--after",
            "0",
            "--limit",
            "10",
            "--max-bytes",
            "65536",
        )
        self.assertEqual(page["rows"][0]["value"]["operation"], "git")
        self.assertEqual(page["rows"][0]["value"]["exit_code"], 0)
        self.assertEqual(page["after"], meta["high_water"])
        # The historical managed fixture starts on an empty store. Preserve
        # the scoped clone's observations separately as in the paused cutover.
        (repo / ".git/aos").rename(base / "scoped-archive")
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
        # Bare watch always uses the scoped catalog, even with stale seat hints.
        self.assertIn(
            "--after", run(linked, launcher, "watch", "--help", AOS_SEAT="stale")
        )
        self.assertIn("--lane", run(linked, launcher, "report", "--help"))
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
