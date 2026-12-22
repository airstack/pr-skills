import base64
import hashlib
import json
import os
import subprocess
from unittest.mock import patch

from aos.adapters.harness import Harness
from aos.core import content, mail
from tests.test_coordination import CoordinationCase
from tests.test_host import LAUNCHER
from tests.test_skills import REMOVED, ROOT


class Attachments(CoordinationCase):
    data = b"\x00\xff\x80abc"

    def setUp(self):
        super().setUp()
        store = self.host.store
        with content.publish(store, "msg", 0, b"body" * 50, (self.data, b"old")) as files:
            self.body, self.live, self.old = files
            store.write(lambda tx: mail.publish(tx, mail.fixture_post("pr:1"), "msg", files))
        self.db.execute("UPDATE files SET retired=1 WHERE id=?", (self.old.id,))

    def cli(self, *words, status=0):
        result = subprocess.run([LAUNCHER, *words], cwd=self.cwd, capture_output=True)
        self.assertEqual(result.returncode, status, result.stderr)
        return json.loads(result.stderr) if status else result.stdout

    def test_exact_bytes(self):
        for level in ("off", "debug"):
            (self.config / "runtime.local.jsonc").write_text(json.dumps({"log": {"level": level}}))
            result = subprocess.run([LAUNCHER, "inbox", "attachment", self.live.id], cwd=self.cwd, capture_output=True)
            self.assertEqual(result.returncode, 0)
            self.assertEqual(result.stdout, self.data)
            if level == "debug":
                self.assertRegex(result.stderr, rb"^\[aos:call:[0-9a-f]{32}\]\n$")
            else:
                self.assertFalse(result.stderr)

    def test_json(self):
        output = self.cli("--json", "inbox", "attachment", self.live.id)
        self.assertEqual(json.loads(output)["result"], {
            "id": self.live.id, "size": len(self.data),
            "sha256": hashlib.sha256(self.data).hexdigest(),
            "base64": base64.b64encode(self.data).decode("ascii"),
        })

    def test_invalid_ids(self):
        for key in ("0" * 32, self.body.id):
            error = self.cli("--json", "inbox", "attachment", key, status=2)
            self.assertEqual(error["code"], "NOT_FOUND")
            self.assertEqual(error["message"], f"Unknown attachment {key}")
            self.assertEqual(error["next"], "aos inbox read")
        for key in ("abc", "z" * 32):
            error = self.cli("--json", "inbox", "attachment", key, status=2)
            self.assertEqual(error["code"], "USAGE")

    def test_pruned(self):
        error = self.cli("--json", "inbox", "attachment", self.old.id, status=2)
        self.assertEqual(error["code"], "NOT_FOUND")
        self.assertEqual(error["reason"], "pruned")
        self.assertEqual(error["next"], "aos config")

    def test_changed_bytes(self):
        path = self.host.store.root / self.live.name
        path.write_bytes(b"x" * len(self.data))
        error = self.cli("--json", "inbox", "attachment", self.live.id, status=74)
        self.assertEqual(error["code"], "STORAGE")
        path.write_bytes(self.data)
        path.chmod(0o644)
        error = self.cli("--json", "inbox", "attachment", self.live.id, status=74)
        self.assertEqual(error["code"], "STORAGE")

    def test_full_view(self):
        self.run_as("a", "seat", "start", "owner")
        for file in (self.live, self.old):
            (self.host.store.root / file.name).unlink()
        output = self.run_as("a", "inbox", "read", "pr:1")
        self.assertIn(
            f"body\nattachment {self.live.id} · {self.live.size} B · aos inbox attachment {self.live.id}"
            f"\nattachment {self.old.id} · pruned", output
        )
        self.assertNotIn("attachment ", self.run_as("a", "inbox"))

        read = ("inbox", "read", "pr:1", "--budget", "64")
        page = self.run_as("a", *read)
        for offset in (64, 128, 192):
            self.assertNotIn("attachment ", page)
            self.assertIn("more: aos inbox read pr:1 --after ", page)
            cursor = page.split("--after ")[1].split()[0]
            self.assertTrue(cursor.endswith(f":{offset}"))
            page = self.run_as("a", *read, "--after", cursor)
        self.assertNotIn("more:", page)
        self.assertIn(f"bodybody\nattachment {self.live.id}", page)
        self.assertIn(f"attachment {self.old.id} · pruned", page)

    def test_retired_command(self):
        error = self.cli("--json", "files", "read", self.live.id, status=2)
        self.assertEqual(error["code"], "USAGE")
        self.assertIn("Unknown command", error["message"])
        self.assertRegex("aos files read", REMOVED)
        for folder in ("aos", "skills", "guides", "docs/architecture"):
            for path in (ROOT / folder).rglob("*"):
                if path.is_file() and "__pycache__" not in path.parts:
                    self.assertNotIn(b"files read", path.read_bytes(), str(path))

    def test_no_identification(self):
        with patch.dict(os.environ, T3CODE_THREAD_ID="fixture"), patch.object(
            Harness, "identify", side_effect=AssertionError
        ):
            self.assertEqual(self.host.dispatch(["inbox", "attachment", self.live.id])[0], self.data)
        for table in ("seats", "threads", "presence"):
            self.assertIsNone(self.row(f"SELECT 1 FROM {table}"))
