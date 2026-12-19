"""Managed and scoped telemetry adapters with temporary clones and synthetic data."""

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
from aos.core.enrollment import host, initialize
from aos.core.location import location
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
        self.config = self.repo / ".aos/config"
        self.config.mkdir(parents=True)
        (self.config / "config.jsonc").write_text('{"telemetry": {"mode": "shadow"}}')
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
        self.local = self.config / "config.local.jsonc"
        self.local.write_text('{"machine": {"alias": "local"}}')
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
        self.local.write_text('{"machine": {"alias": "renamed"}}')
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
        legacy.mkdir(parents=True)
        (legacy / "fleet.json").write_text("{}")
        self.assertEqual(
            self.invoke("status", "--api", "1", code=2)["error"], "pending_migration"
        )

    def test_retained_fence_needs_matching_private_completion(self):
        install = self.repo / ".git/aos-install"
        install.mkdir(mode=0o700)
        record = {"action": "transition", "source": "b" * 64, "candidate": "a" * 64}
        (install / "legacy-transition").write_text(json.dumps(record))
        marker = {
            "pending": True,
            "cutover": "staged",
            "source": record["source"],
            "schema": 0,
        }
        fence = self.repo / ".aos/fleet.json"
        fence.write_text(json.dumps(marker))
        done = install / "config-complete"
        for variant in (None, record | {"source": "x"}, record):
            if variant:
                done.write_text(json.dumps(variant))
                done.chmod(0o600)
            for api in ("1", "2"):
                if variant == record:
                    self.assertEqual(
                        self.invoke("status", "--api", api)["api"], int(api)
                    )
                else:
                    self.assertEqual(
                        self.invoke("status", "--api", api, code=2)["error"],
                        "pending_migration",
                    )
        fence.write_text("{}")
        self.assertEqual(
            self.invoke("status", "--api", "2", code=2)["error"], "pending_migration"
        )

    def test_api_negotiation_pending_and_absent_events(self):
        self.assertEqual(
            self.invoke("status", "--api", "3", code=1),
            {"api": None, "error": "unsupported_api", "supported": [1, 2]},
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
        legacy.mkdir(parents=True)
        (legacy / "fleet.json").write_text("{}")
        self.assertEqual(
            self.invoke("status", "--api", "1", code=2)["error"], "pending_migration"
        )

    def page(self, store, meta, after=0, *extra, limit=100, size=65536, code=0):
        return self.invoke(
            store,
            "--api",
            "2",
            "--source",
            meta["source"],
            "--generation",
            meta["generation"],
            "--after",
            str(after),
            "--limit",
            str(limit),
            "--max-bytes",
            str(size),
            *extra,
            code=code,
        )

    def test_scoped_reader_without_store_never_initializes(self):
        status = self.invoke("status", "--api", "2", cwd=self.link)
        self.assertEqual(status["mode"], "shadow")
        self.assertEqual(status["checkout"]["primary"], str(self.repo))
        self.assertEqual(status["stores"]["events"]["coverage"], "unavailable")
        self.assertFalse(self.root.exists())
        self.enroll()
        self.assertEqual(
            self.invoke("status", "--api", "2", code=2)["error"], "managed_store"
        )

    def test_event_cursor_replay_and_resync(self):
        from aos.observe import trace

        with trace.invocation(self.link, "pr.status") as call:
            trace.work("pr", 41, observed=True)
        before = sorted(self.root.iterdir())
        status = self.invoke("status", "--api", "2")
        meta = status["stores"]["events"]
        self.assertEqual(status["stores"]["state"]["coverage"], "unavailable")
        first = self.page("events", meta, limit=1)
        self.assertTrue(first["has_more"])
        self.assertEqual(first["rows"][0]["value"]["alias"], call.alias)
        repeat = self.page("events", meta, limit=1)
        self.assertEqual(first["rows"], repeat["rows"])
        self.assertEqual(before, sorted(self.root.iterdir()))
        with trace.invocation(self.repo, "report"):
            pass
        rest = self.page(
            "events", meta, first["after"], "--through", str(first["through"])
        )
        self.assertFalse(rest["has_more"])
        self.assertEqual(rest["after"], meta["high_water"])
        self.assertGreater(rest["high_water"], rest["through"])
        self.assertTrue(self.page("events", meta, rest["after"])["rows"])
        self.assertEqual(
            self.page("events", meta, size=400, code=2)["error"], "row_too_large"
        )
        self.assertEqual(
            self.page("events", {**meta, "generation": "old"}, code=2)["error"],
            "resync_required",
        )
        scan = self.page("events", meta, 0, "--scan", "1", limit=1)
        self.assertTrue(scan["has_more"])
        self.assertEqual(scan["rows"][0]["value"]["alias"], call.alias)
        rest = self.page(
            "events",
            meta,
            scan["after"],
            "--scan",
            str(scan["scan"]),
            "--through",
            str(scan["through"]),
        )
        self.assertFalse(rest["has_more"])
        self.assertNotEqual(rest["rows"][0]["key"], scan["after"])

    def test_first_state_connection_allows_native_capture_before_checkpoint(self):
        from aos.observe import trace
        from aos.observe.files import STATE_ID
        from aos.plugins.scoped.cache import Cache

        cache = Cache.for_checkout(self.link, "github.example/N")

        def check(db):
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            with (self.root / "state.sqlite").open("rb") as stream:
                header = stream.read(72)
            self.assertEqual(int.from_bytes(header[60:64], "big"), 1)
            self.assertEqual(int.from_bytes(header[68:72], "big"), STATE_ID)
            with trace.invocation(
                self.repo, "git.status", output_mode="native"
            ) as call:
                pass
            self.assertIsNotNone(call.alias)
            return True

        self.assertTrue(cache._run(check), cache.error)

    def test_state_survives_missing_event_and_independent_reset(self):
        from aos.observe import trace
        from aos.plugins.scoped.cache import Cache

        cache = Cache.for_checkout(self.link, "github.example/N")
        self.assertTrue(cache.save_receipt("merge-14", {"body": "private-content"}))
        status = self.invoke("status", "--api", "2")
        meta = status["stores"]["state"]
        self.assertEqual(status["stores"]["events"]["coverage"], "unavailable")
        self.assertEqual(status["correlation"], "best_effort")
        first = self.page("state", meta)
        self.assertEqual(first["rows"][0]["value"]["kind"], "receipts")
        self.assertNotIn("private-content", json.dumps(first))
        self.assertTrue(cache.save_receipt("merge-14", {"body": "later"}))
        delta = self.page("state", meta, first["after"])
        self.assertEqual(first["rows"][0]["key"], delta["rows"][0]["key"])
        with trace.invocation(self.repo, "report") as call:
            pass
        self.assertIsNotNone(call.alias)
        fresh = self.invoke("status", "--api", "2")["stores"]
        self.assertEqual(fresh["state"]["source"], meta["source"])
        self.assertEqual(fresh["events"]["coverage"], "local")
        self.assertEqual(self.page("events", meta, code=2)["error"], "resync_required")
        self.assertEqual(
            self.invoke("status", "--api", "1")["coverage"]["diagnostics"],
            "unsupported",
        )

    def test_feed_expired_cursor_requires_bounded_scan(self):
        import sqlite3
        from contextlib import closing

        from aos.observe import trace

        with trace.invocation(self.repo, "pr.review"):
            pass
        with closing(sqlite3.connect(self.root / "events.sqlite")) as db, db:
            db.execute("UPDATE meta SET v='2' WHERE k='floor'")
            db.execute("DELETE FROM changes WHERE seq<=2")
        meta = self.invoke("status", "--api", "2")["stores"]["events"]
        self.assertEqual(
            self.page("events", meta, 1, code=2)["error"], "resync_required"
        )
        scan = self.page("events", meta, 0, "--scan", "1", limit=1)
        self.assertEqual(len(scan["rows"]), 1)
        self.assertEqual(scan["through"], meta["high_water"])

    def test_report_snapshot_exports_facts_without_private_payload(self):
        from aos.plugins.scoped.cache import Cache, Observation

        cache = Cache.for_checkout(self.repo, "github.example/N")
        lease = cache.begin_refresh("report/v1", now=1, max_age=5)
        facts = {
            "complete": True,
            "board": {"records": ["secret"]},
            "rows": [
                {
                    "pr": 23,
                    "issues": [12],
                    "tests": "pending",
                    "head": "a" * 40,
                    "body": "secret",
                    "title": "secret",
                    "signoff": False,
                }
            ],
        }
        self.assertTrue(cache.finish_refresh(lease, Observation(facts, 2)))
        meta = self.invoke("status", "--api", "2")["stores"]["state"]
        rows = self.page("state", meta)["rows"]
        self.assertNotIn("secret", json.dumps(rows))
        self.assertTrue(any(item["deleted"] for item in rows))
        report = next(item["value"] for item in rows if item["entity"] == 1)
        self.assertEqual(
            report["prs"],
            [
                {
                    "pr": 23,
                    "issues": [12],
                    "tests": "pending",
                    "head": "a" * 40,
                    "signoff": False,
                }
            ],
        )
