"""Disposable v0.8.5 snapshots. Never open a live repo or use a forge."""

import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from aos.core.api import Caller, Refused
from aos.plugins.migration import convert, inspect
from aos.plugins.migration.fence import Fence, locked
from aos.sdk import connect


def fixture(source):
    rows = {}
    for name, skill, parent in (
        ("lead", "pr-director", None),
        ("ops", "pr-coordinator", "lead"),
        ("o", "pr-owner", "ops"),
    ):
        rows[name] = {
            "id": name,
            "skill": skill,
            "status": "active",
            "parent": parent,
            "fleet": "f",
            "scope": {"issue": 7} if name == "o" else {},
            "lane": "deploy" if parent else None,
            "issues": [7] if name == "o" else [],
            "prs": [],
            "executions": [
                {
                    "id": "e-" + name,
                    "machine": "m",
                    "alias": "local",
                    "repository": "a/b",
                    "thread": "thread-" + name,
                }
            ],
        }
    data = {
        "schema": 1,
        "fleet": "f",
        "epoch": 1,
        "machine": "m",
        "primary": "local",
        "repository": "a/b",
        "roots": {"lead": {"kind": "director", "issues": [], "prs": []}},
        "seats": rows,
        "assignments": {
            "o": {"root": "lead", "terminal": "land", "issues": [7], "prs": []}
        },
        "inbox": "paired",
    }
    with closing(sqlite3.connect(source / "inbox.sqlite3")) as db:
        db.executescript("""
        CREATE TABLE identity(fleet, epoch, token, version);
        INSERT INTO identity VALUES('f',1,'paired',1);
        CREATE TABLE message(id INTEGER PRIMARY KEY,scope,target,slot,op,prior,sender,execution,created,body,notify);
        CREATE TABLE current(id INTEGER PRIMARY KEY,persistent);
        CREATE TABLE audience(id,seat,pending);
        CREATE TABLE receipt(id,seat,execution,seen,ack);
        INSERT INTO message VALUES
            (1,'lane','deploy','policy','keyed',NULL,'lead','e-lead','t','Private message',0),
            (2,'seat','o','','event',NULL,'ops','e-ops','t','Event',0),
            (3,'issue','7','hold.merge','control',NULL,'lead','e-lead','t','Review pending',0);
        INSERT INTO current VALUES (1,1),(2,0),(3,1);
        INSERT INTO audience VALUES(2,'o',0);
        INSERT INTO receipt VALUES (1,'o','e-o','t',NULL),(2,'o','e-o','t','t');
        """)
    (source / "fleet.json").write_text(json.dumps(data))
    (source / "fleet").mkdir()
    (source / "fleet/director.md").write_text("paused: yes\n## Work\n")
    return data


class Migration(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.dest = self.root / "converted"
        self.src = self.root / "copy"
        self.src.mkdir()
        self.data = fixture(self.src)

    def save(self):
        (self.src / "fleet.json").write_text(json.dumps(self.data))

    def test_dry_run_and_rehearsal_preserve_current_obligations(self):
        def files():
            return {p: p.read_bytes() for p in self.src.rglob("*") if p.is_file()}

        before = files()
        result = inspect(self.src)
        self.assertEqual(result["blockers"], [])
        self.assertFalse(self.dest.exists())
        self.assertNotIn("Private message", json.dumps(result))
        self.assertTrue(result["legacy_pause"])
        report = convert(self.src, self.dest, result["digest"])
        self.assertTrue(report["converted"], report)
        self.assertEqual(files(), before)
        self.assertEqual(
            convert(self.src, self.dest, result["digest"])["blockers"],
            ["migration.existing_destination"],
        )
        with connect(self.dest, Caller("o", "e-o")) as owner:
            self.assertEqual(
                [
                    {key: item[key] for key in ("message", "subject", "state")}
                    for item in owner.call("inbox.list", {}).data["items"]
                ],
                [{"message": "m-1", "subject": "imported-keyed", "state": "read"}],
            )
            self.assertEqual(
                owner.call("inbox.read", {"message": "m-1"}).data["body"],
                "Private message",
            )
            self.assertEqual(
                owner.call("scheduler.status", {"owner": "o"}).data["issues"], [7]
            )
        with connect(self.dest) as operator:
            resources = {
                row["key"]: row["value"]
                for row in operator.state.export("", 100)["resources"]
            }
            self.assertTrue(resources["control/fleet"]["active"])
            self.assertTrue(resources["control/issue/7/merge"]["active"])
            self.assertEqual(resources["fleet/roots"], ["lead"])
            self.assertEqual(resources["migration/source"]["activation"], "blocked")

    def test_unmatched_inbox_and_inflight_lease_are_not_dropped(self):
        self.data["inbox"] = "different"
        self.save()
        self.assertEqual(inspect(self.src)["blockers"], ["migration.inbox_mismatch"])
        self.data["inbox"] = "paired"
        self.data["landing"] = {"lease": {"phase": "offered"}, "queue": [{"pr": 7}]}
        self.save()
        report = inspect(self.src)
        self.assertEqual(report["blockers"], ["landing.queue", "landing.lease"])
        self.assertFalse(convert(self.src, self.dest, report["digest"])["converted"])
        self.assertFalse(self.dest.exists())
        (self.src / "inbox.sqlite3").unlink()
        self.assertEqual(inspect(self.src)["blockers"], ["migration.missing_inbox"])

    def test_stale_digest_route_collision_and_source_overwrite(self):
        digest = inspect(self.src)["digest"]
        self.assertEqual(
            convert(self.src, self.src / "new", digest)["blockers"],
            ["migration.in_place"],
        )
        self.data["seats"]["ops"]["executions"][0]["thread"] = "thread-lead"
        self.save()
        self.assertEqual(
            convert(self.src, self.dest, digest)["blockers"],
            ["migration.snapshot_changed"],
        )
        self.assertEqual(
            inspect(self.src)["blockers"], ["seat.receiver_in_use_or_fenced"]
        )
        self.assertFalse(self.dest.exists())

    def fence(self, pause=True):
        if pause:
            with closing(sqlite3.connect(self.src / "inbox.sqlite3")) as db:
                db.executescript("""
                INSERT INTO message VALUES (4,'fleet','*','pause','control',NULL,'lead','e-lead','t','Cutover',0);
                INSERT INTO current VALUES(4,1);
                """)
        backup = shutil.copytree(self.src, self.root / "backup")
        return Fence(
            self.src,
            backup,
            self.root / "authority",
            inspect(backup)["digest"],
            "a" * 64,
        )

    def test_old_writer_lock_exact_rollback_and_final_seal(self):
        fence = self.fence()
        current = self.src / "fleet.json"
        original = current.read_bytes()
        with locked(self.src), self.assertRaisesRegex(Refused, "fleet_busy"):
            fence.prepare(receivers_stopped=True)
        with self.assertRaisesRegex(Refused, "receivers_running"):
            fence.prepare(receivers_stopped=False)
        self.assertEqual(current.read_bytes(), original)
        with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
            fence.prepare(receivers_stopped=True)
        self.assertEqual(current.read_bytes(), original)
        fence.prepare(receivers_stopped=True)
        with patch("os.replace", side_effect=OSError), self.assertRaises(OSError):
            fence.rollback()
        self.assertEqual(current.read_bytes(), fence.marker("staged"))
        fence.rollback()
        self.assertEqual(current.read_bytes(), original)
        self.assertEqual(inspect(self.src), inspect(fence.backup))
        fence.prepare(receivers_stopped=True)
        current.write_bytes(fence.marker("sealed-commitment"))
        with self.assertRaisesRegex(Refused, "stale_fence"):
            fence.rollback()
        self.assertEqual(current.read_bytes(), fence.marker("sealed-commitment"))

    def test_fence_refuses_free_text_pause(self):
        with self.assertRaisesRegex(Refused, "pause_required"):
            self.fence(False).prepare(receivers_stopped=True)

    def test_never_reopen_after_drift_or_another_authority(self):
        fence = self.fence()
        fence.prepare(receivers_stopped=True)
        fence.authority.mkdir()
        with self.assertRaisesRegex(Refused, "authority_exists"):
            fence.rollback()
        fence.authority.rmdir()
        (self.src / "fleet/director.md").write_text("unexpected edit")
        with self.assertRaisesRegex(Refused, "source_changed"):
            fence.rollback()
        (fence.backup / "fleet.json").write_text("{}")
        with self.assertRaisesRegex(Refused, "backup_changed"):
            fence.rollback()
        self.assertEqual((self.src / "fleet.json").read_bytes(), fence.marker("staged"))

    def queue(self):
        self.data["seats"]["o"]["prs"] = [9]
        self.data["assignments"]["o"]["prs"] = [9]
        row = {
            "pr": 9,
            "head": "a" * 40,
            "issues": [7],
            "lane": "deploy",
            "root": "lead",
            "owner": "o",
            "after": [],
        }
        offer = {
            "phase": "offered",
            "until": 1,
            "revision": 1,
            "generation": "g",
            "receiver": "e-lead",
            "head": row["head"],
            "root": "lead",
            "pr": 9,
        }
        self.data["landing"] = {
            "queue": [row],
            "lease": offer,
            "skipped": [],
            "revision": 1,
        }
        minimum = {"level": "reports", "reads": 0, "cold": 0}
        self.data["classifications"] = {
            "9": {**minimum, "execution": "e-lead", "revision": "c" * 64, "owner": "o"}
        }
        self.data["reviews"] = {
            "9": {
                "revision": "c" * 64,
                "owner": "o",
                "pr": 9,
                "head": row["head"],
                "issues": [7],
                "id": "review-9",
                "policy": "d" * 64,
                "minimum": {**minimum, "restricted": False},
                "editorSeats": [],
                "editors": [],
                "readers": [],
                "cold": [],
                "prior": [],
                "results": {},
                "package": None,
                "coldPackage": None,
            }
        }
        with closing(sqlite3.connect(self.src / "inbox.sqlite3")) as db:
            db.executescript("""
            INSERT INTO message VALUES
               (4,'fleet','*','pause','control',NULL,'lead','e-lead','t','Cutover',0),
               (5,'pr','9','hold.merge','control',NULL,'lead','e-lead','t','Hold PR',0);
            INSERT INTO current VALUES(4,1),(5,1);
            """)
        self.save()

    def test_queue_is_replaced_only_with_explicit_consent_and_no_grant(self):
        self.queue()
        plan = inspect(self.src)
        self.assertEqual(plan["blockers"], [])
        self.assertEqual(
            plan["recheck_queued"],
            [{"pr": 9, "issue": 7, "head": "a" * 40, "owner": "o", "root": "lead"}],
        )
        self.assertEqual(
            convert(self.src, self.dest, plan["digest"])["blockers"],
            ["migration.recheck_ack_required"],
        )
        self.assertFalse(self.dest.exists())
        result = convert(self.src, self.dest, plan["digest"], recheck_queued=True)
        self.assertTrue(result["converted"], result)
        with connect(self.dest, Caller("o", "e-o")) as sdk:
            for key in (
                "landing/lease",
                "landing/pr/9",
                "review/9",
                "classification/9",
            ):
                self.assertFalse(sdk.state.read(key)[1], key)
            for key in ("control/fleet", "control/pr/9/merge", "control/issue/7/merge"):
                self.assertTrue(json.loads(sdk.state.read(key)[1])["active"])
            self.assertEqual(
                sdk.call("scheduler.status", {"owner": "o"}).data["prs"], [9]
            )
            task = sdk.call("inbox.read", {"message": "recheck-9"}).data
            self.assertEqual(task["subject"], "landing.recheck")
            self.assertIn("a" * 40, task["body"])
        self.assertEqual(inspect(self.src), plan)

    def test_unproven_queue_blocks_even_if_conversion_was_acknowledged(self):
        self.queue()
        pending = self.data["landing"]
        for target, key, value in (
            (pending["lease"], "phase", "active"),
            (pending["lease"], "merger", "unexpected"),
            (pending["lease"], "receiver", "old-exec"),
            (pending["queue"][0], "after", [8]),
            (self.data["reviews"]["9"], "head", "b" * 40),
            (self.data["reviews"]["9"], "results", {"seat": "BLOCKS"}),
            (self.data["classifications"]["9"], "reads", 1),
        ):
            with self.subTest(key=key), patch.dict(target, {key: value}):
                self.save()
                plan = inspect(self.src)
                self.assertIn("landing.queue", plan["blockers"])
                self.assertTrue(plan["landing_blocker"])
                self.assertFalse(
                    convert(self.src, self.dest, plan["digest"], recheck_queued=True)[
                        "converted"
                    ]
                )
        self.save()
        with closing(sqlite3.connect(self.src / "inbox.sqlite3")) as db:
            with db:
                db.execute("DELETE FROM current WHERE id=5")
            self.assertEqual(
                inspect(self.src)["landing_blocker"], "landing.merge_hold_required"
            )
            with db:
                db.execute("DELETE FROM current WHERE id=4")
            self.assertEqual(
                inspect(self.src)["landing_blocker"], "landing.pause_required"
            )
        self.assertFalse(self.dest.exists())

    def test_operator_steps_require_primary_explicit_consent_and_pinned_runtime(self):
        from types import SimpleNamespace

        from click.testing import CliRunner

        from aos.cli import cli

        self.queue()
        (self.src / "fleet/director.md").unlink()
        primary = self.root / "consumer"
        common = primary / ".git"
        subprocess.run(["git", "init", "-q", primary], check=True)
        source = shutil.copytree(self.src, primary / ".aos")
        default = primary / ".aos-pr-skills/state"
        default.mkdir(parents=True)
        (default / ".gitignore").write_text("*\n")
        config = primary / ".aos-pr-skills/config"
        config.mkdir()
        (config / "pr-skills.env").write_text('AOS_DIR=".aos"\n')
        (config / "pr-skills.local.env").write_text(f'AOS_DIR="{source}"\n')
        original = (source / "fleet.json").read_bytes()
        before = inspect(self.src)
        flags = (
            self.src,
            "--expect",
            before["digest"],
            "--receivers-stopped",
            "--confirm-cutover",
        )
        runner = CliRunner(env={"AOS_RAW_JSON": "1"})

        def invoke(op, *args, operator=True, plan=b"", cwd=primary):
            role = ["--operator"] if operator else ["--as", "lead", "e-lead"]
            return runner.invoke(
                cli,
                ["--repo-root", str(cwd), *role, "migration", op, *map(str, args)],
                input=plan,
            )

        with (
            patch("aos.cli.location", return_value=common / "aos"),
            patch.dict(
                "os.environ", {"AOS_AGENT": "", "AOS_EXECUTION": "", "AOS_SEAT": ""}
            ),
            patch(
                "aos.cli.lookup", side_effect=AssertionError("unexpected remote call")
            ),
        ):
            self.assertEqual(invoke("fence", *flags[:-1]).exit_code, 2)
            self.assertEqual(invoke("fence", *flags, operator=False).exit_code, 2)
            self.assertRegex(
                str(invoke("fence", *flags, cwd=self.root).exception),
                "primary_required",
            )
            self.assertRegex(
                str(invoke("fence", *flags).exception), "installed_runtime_required"
            )
            self.assertEqual((source / "fleet.json").read_bytes(), original)
            with patch(
                "aos.bundle.registry",
                return_value=SimpleNamespace(writer="aos.1-" + "0" * 64),
            ):
                res = invoke("fence", *flags)
                self.assertEqual(res.exit_code, 0, res.exception)
                self.assertEqual(json.loads(res.output)["phase"], "staged")
                staged = (source / "fleet.json").read_bytes()
                competing = default / "inbox.sqlite3"
                competing.touch()
                self.assertRegex(
                    str(invoke("rollback", *flags).exception), "ambiguous_store"
                )
                competing.unlink()
                bad = invoke("rollback", self.src, "--expect", "stale", *flags[3:])
                self.assertRegex(str(bad.exception), "backup_changed")
                for plan in (
                    b"",
                    b"a" * 65537,
                    b'{"lead":{"route":"sensitive"}}',
                    b'{"lead":{},"lead":{}}',
                ):
                    refused = invoke(
                        "promote",
                        *flags,
                        "--repo",
                        "a/b",
                        "--node",
                        "R_fixture",
                        plan=plan,
                    )
                    self.assertIsInstance(refused.exception, Refused)
                    self.assertNotIn(
                        "sensitive", refused.output + str(refused.exception)
                    )
                self.assertEqual((source / "fleet.json").read_bytes(), staged)
                res = invoke("rollback", *flags)
                self.assertEqual(res.exit_code, 0, res.exception)
                self.assertEqual((source / "fleet.json").read_bytes(), original)
                self.assertFalse((common / "aos").exists())

    def test_restart_requires_finished_receivers_and_accounted_mail(self):
        import copy

        old = copy.deepcopy(self.data["seats"]["ops"])
        old.update(id="old", status="completed")
        run = old["executions"][0]
        run.update(id="prior", thread="old-thread")
        self.data["seats"]["old"] = old
        self.data["decisions"] = {"done": {"status": "closed"}}
        self.data["effects"] = {
            "sent": {"state": "done"},
            "not-sent": {"state": "absent"},
        }
        self.save()
        self.assertIn("seats.unfinished_execution", inspect(self.src)["blockers"])
        run["ended"] = "done"
        self.save()
        result = inspect(self.src)
        self.assertEqual(result["blockers"], [])
        self.assertEqual(
            (
                result["retired"],
                result["ended_executions"],
                result["resolved_effects"],
                result["resolved_decisions"],
            ),
            (1, 1, 2, 1),
        )
        with closing(sqlite3.connect(self.src / "inbox.sqlite3")) as db:
            db.execute("INSERT INTO audience VALUES(2,'old',1)")
            db.commit()
        self.assertIn("mail.inactive_recipient", inspect(self.src)["blockers"])
        self.data["effects"]["sent"]["state"] = "pending"
        self.data["decisions"]["done"]["status"] = "open"
        self.save()
        self.assertTrue(
            {"effects.pending", "decisions.open"} <= set(inspect(self.src)["blockers"])
        )
