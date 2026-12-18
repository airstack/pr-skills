"""API 1 with temporary enrolled authorities and synthetic identifiers only."""

import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time
from unittest import TestCase
from unittest.mock import patch

from aos.bundle import registry
from aos.core.enrollment import host, initialize, location
from aos.plugins import decode
from aos.plugins.workspace.local import git
from aos.sdk import connect

SOURCE = Path(__file__).resolve().parents[2]
ADAPTER = SOURCE / "scripts/pr-telemetry-fleet.py"


class Telemetry(TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(TemporaryDirectory()))
        self.repo = self.base / "primary"
        self.repo.mkdir()
        self.enterContext(
            patch.dict(
                os.environ,
                {"HOME": str(self.base), "AOS_HOST_FILE": str(self.base / "host")},
            )
        )
        git(self.repo, "init", "-q")
        self.config = self.repo / ".aos-pr-skills/config"
        self.config.mkdir(parents=True)
        (self.config / "pr-skills.env").write_text(
            'AOS_TELEMETRY="shadow"\nAOS_MACHINE_ALIAS="shared"\n'
        )
        git(self.repo, "add", ".")
        git(
            self.repo,
            "-c",
            "user.name=test",
            "-c",
            "user.email=dev@example.invalid",
            "commit",
            "-qm",
            "test",
        )
        self.link = self.base / "lane"
        git(self.repo, "worktree", "add", "-qd", self.link)
        self.local = self.config / "pr-skills.local.env"
        self.local.write_text('AOS_MACHINE_ALIAS="local"\n')
        self.root = location(self.repo)

    def invoke(self, *args, cwd=None, code=0, adapter=ADAPTER):
        reply = subprocess.run(
            [sys.executable, "-B", "-E", "-s", "-S", adapter, *args],
            check=False,
            cwd=cwd or self.repo,
            env={
                "PATH": "",
                "AOS_TELEMETRY": "off",
                "AOS_MACHINE_ALIAS": "forged",
                "AOS_DIR": "/invalid",
                "AOS_PR_SKILLS_ENV": "/not-used",
            },
            capture_output=True,
            timeout=5,
        )
        self.assertEqual(
            reply.returncode, code, (reply.stdout[:400], reply.stderr[:400])
        )
        self.assertEqual(reply.stderr, b"")
        return json.loads(reply.stdout)

    def enroll(self):
        host(True)
        return initialize(self.root, "owner/project", "N", registry(), decode)

    def test_only_managed_metadata_and_explicit_native_bindings(self):
        self.assertIsNone(self.invoke("status", "--api", "1")["fleet"])
        self.assertFalse(self.root.exists())
        meta = self.enroll()
        with connect(self.root, history=True) as sdk:
            for args in (
                {
                    "seat": "d",
                    "role": "director",
                    "route": "t3:lead",
                    "harness": "claude",
                    "native": "session1",
                    "model": "opus",
                    "effort": "low",
                },
                {
                    "seat": "a",
                    "role": "coordinator",
                    "route": "codex:native2",
                    "lane": "alpha",
                    "parent": "d",
                },
                {
                    "seat": "b",
                    "role": "coordinator",
                    "route": "t3:lane",
                    "lane": "beta",
                    "parent": "d",
                },
            ):
                from aos.core.api import Caller

                sender = sdk.caller if args["seat"] == "d" else Caller("d", "run-d")
                with connect(self.root, sender, history=True) as actor:
                    result = actor.call(
                        "seat.bind",
                        {
                            **args,
                            "execution": "run-" + args["seat"],
                            "identity": "identity-" + args["seat"],
                            "routing_verified": True,
                        },
                    )
                    self.assertEqual(result.code, "committed", result)
            live = self.invoke("status", "--api", "1", cwd=self.link)
            self.assertEqual(len(live["seats"]), 3)
            self.assertNotIn(b"session1", json.dumps(sdk.store.history.read()).encode())
        before = {p: p.stat().st_mtime_ns for p in self.root.rglob("*")}
        status = self.invoke("status", "--api", "1", cwd=self.link)
        self.assertEqual(
            before, {p: p.stat().st_mtime_ns for p in self.root.rglob("*")}
        )
        self.assertEqual(status["fleet"]["id"], meta["fleet"])
        self.assertEqual(status["fleet"]["primary"], "local")
        self.assertEqual(status["machine"], "local")
        self.assertEqual(status["mode"], "shadow")
        self.assertEqual(
            status["checkout"]["worktrees"], [str(self.repo), str(self.link)]
        )
        self.assertEqual(status["checkout"]["current"], str(self.link))
        self.assertFalse(status["outbox"])
        self.assertEqual(status["coverage"]["native_unknown"], 1)
        self.assertEqual(status["coverage"]["native_known"], 2)
        self.assertEqual(status["coverage"]["diagnostics"], "available")
        by_id = {s["id"]: s["executions"][0] for s in status["seats"]}
        self.assertEqual(by_id["a"]["native"]["codex_thread"], "native2")
        self.assertEqual(by_id["d"]["native"]["session"], "session1")
        self.assertEqual(by_id["d"]["t3"]["thread"], "lead")
        self.assertIsNone(by_id["b"]["harness"])
        self.assertTrue(by_id["d"]["started"])
        self.local.write_text('AOS_MACHINE_ALIAS="renamed"\n')
        changed = self.invoke("status", "--api", "1")
        self.assertNotEqual(changed["machine"], changed["fleet"]["primary"])
        with connect(self.root) as sdk:
            self.assertEqual(
                sdk.call(
                    "seat.retire",
                    {"seat": "a", "execution": "run-a", "evidence": "stopped"},
                ).code,
                "committed",
            )
        fresh = self.invoke("status", "--api", "1", "--ended-after", str(time() + 1))
        self.assertEqual({s["id"] for s in fresh["seats"]}, {"d", "b"})

    def test_scoped_trace_store_is_not_managed_enrollment(self):
        from aos.observe import trace

        with trace.invocation(self.link, "read"):
            pass
        status = self.invoke("status", "--api", "1")
        self.assertIsNone(status["fleet"])
        self.assertEqual(status["coverage"]["diagnostics"], "unsupported")
        self.assertFalse((self.root / "state.sqlite").exists())

        legacy = self.repo / ".aos-pr-skills/state"
        legacy.mkdir()
        (legacy / "fleet.json").write_text("{}")
        self.assertEqual(
            self.invoke("status", "--api", "1", code=2)["error"], "pending_migration"
        )

    def test_api_negotiation_pending_and_absent_events(self):
        self.assertEqual(
            self.invoke("status", "--api", "2", code=1),
            {"api": None, "error": "unsupported_api", "supported": [1]},
        )
        self.assertEqual(
            self.invoke("status", "--api", "1", "--ended-after", "nan", code=1)[
                "error"
            ],
            "bad_arguments",
        )
        self.assertEqual(
            self.invoke(
                "events",
                "--api",
                "1",
                "--limit",
                "256",
                "--max-bytes",
                "1024",
                "--after",
                "7",
            ),
            {
                "api": 1,
                "outbox": False,
                "events": [],
                "has_more": False,
                "anchor": {"seq": 7, "id": None},
            },
        )
        legacy = self.repo / ".aos-pr-skills/state"
        legacy.mkdir()
        (legacy / "fleet.json").write_text("{}")
        self.assertEqual(
            self.invoke("status", "--api", "1", code=2)["error"], "pending_migration"
        )
