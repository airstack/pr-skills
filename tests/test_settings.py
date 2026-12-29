import copy
import json
import os
import stat
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aos.adapters.harness import Harness
from aos.host import config
from aos.integrations.telemetry.export import commands, history
from aos.observe import log, reader, settings, store
from tests.test_logging import LoggingCase


def layers(tmp, runtime, local=None, project=None):
    folder = tmp / "config"
    folder.mkdir(exist_ok=True)
    (folder / "project.jsonc").write_text(json.dumps(project or {"id": "p7"}))
    (folder / "runtime.jsonc").write_text(runtime if isinstance(runtime, str) else json.dumps(runtime))
    (folder / "runtime.local.jsonc").write_text(json.dumps(local or {}))
    return config.read_checkout(folder.resolve()) | {"machine": dict(poll_seconds=60)}


def key(data):
    return settings.describe(data, "owner")["hash"]


class Settings(LoggingCase):
    def setUp(self):
        super().setUp()
        self.path = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.runtime = self.layers["runtime"]
        self.runtime["telemetry"] = dict(enabled=True, tag="trial")
        self.runtime["roles"]["owner"] = dict(model="m-b", effort="high")

    def files(self):
        return sorted((self.root / settings.FOLDER).glob("*")) if (self.root / settings.FOLDER).exists() else []

    def configured(self):
        if not (self.root / "events/events.sqlite").exists():
            return []
        return [e for e in reader.page(self.root, limit=256)["events"] if e["type"] == "seat.configured"]

    def export(self):
        rows = {"history": [], "commands": []}
        out = StringIO()
        result = dict(high=10**6, malformed=0, latest_us=0, behind=False)
        sent = set()
        with redirect_stdout(out):
            history(self.root, {}, result, sent)
            commands(self.root, {}, result, sent)
        for line in out.getvalue().splitlines():
            for kind, value in json.loads(line).items():
                if kind in rows:
                    rows[kind].extend(value)
        self.assertEqual(result["malformed"], 0)
        return rows, out.getvalue()

    def test_hash_identity(self):
        base = {"wake": "off", "no_wait_status": False, "wake_verify_seconds": 5}
        with self.subTest("the same value from either file"):
            shared = layers(self.path, base)
            local = layers(self.path, {"no_wait_status": False, "wake_verify_seconds": 5}, {"wake": "off"})
            self.assertEqual(key(shared), key(local))
            self.assertEqual(settings.describe(shared, "owner")["local"], [])
            self.assertEqual(settings.describe(local, "owner")["local"], ["wake"])
        with self.subTest("order, comments and whole floats"):
            text = '{ // note\n"wake_verify_seconds": 5.0, "no_wait_status": false, "wake": "off" }'
            self.assertEqual(key(shared), key(layers(self.path, text)))
        with self.subTest("list order"):
            hashes = {key(layers(self.path, {"roles": {"owner": {"models": m}}})) for m in (["a", "b"], ["b", "a"])}
            self.assertEqual(len(hashes), 2)
        with self.subTest("identities"):
            other = layers(self.path, base | {"telemetry": {"tag": "x"}, "roles": {"owner": {"account": "someone"}}},
                           project={"id": "other", "account": "someone", "bots": ["bot"],
                                    "boards": {"main": {"repo": "own/er", "lanes": ["x"]}}})
            same = layers(self.path, base | {"roles": {"owner": {}}})
            self.assertEqual(key(other), key(same))
        many = layers(self.path, {}, {"roles": {"owner": {"options": {f"k{i}": i for i in range(40)}}}})
        fact = settings.describe(many, "owner")
        self.assertEqual((len(fact["local"]), fact["local_more"]), (32, 8))

    def test_definition_is_redacted(self):
        data = layers(self.path, {
            "telemetry": {"tag": "private-tag"},
            "roles": {
                "*": {"startup": {"instructions": "private words", "inject": ["@protocol", "docs:a.md#Some part"]}},
                "owner": {
                    "account": "private-login", "model": "m-b", "effort": "high",
                    "options": {"api_key": "private", "path": "/private/x", "note": "private", "n": 3, "on": True},
                    "references": [{"file": "docs:b.md", "description": "private words"}],
                    "format": {"separator": "private"},
                    "startup": {"inject": [{"text": "private text"}, {"file": "@seats"}]},
                },
            },
        }, project={"id": "private-id", "account": "private-login", "docs": {"docs": "docs"},
                    "boards": {"main": {"repo": "private/repo"}}})
        found = settings.definition(data)
        text = json.dumps(found)
        self.assertNotIn("private", text)
        self.assertNotIn(str(self.path), text)
        owner = found["runtime"]["roles"]["owner"]
        self.assertEqual((owner["model"], owner["effort"]), ("m-b", "high"))
        self.assertEqual(owner["options"]["api_key"], "[redacted]")
        self.assertEqual((owner["options"]["n"], owner["options"]["on"]), (3, True))
        self.assertEqual(owner["options"]["note"], settings.digest("private"))
        self.assertEqual(owner["startup"]["inject"][1], {"file": "@seats"})
        self.assertEqual(found["runtime"]["roles"]["*"]["startup"]["inject"], ["@protocol", "docs:a.md#Some part"])
        self.assertEqual(found["project"]["docs"], {"docs": "docs"})

    def test_starts_are_recorded(self):
        self.runtime["telemetry"]["enabled"] = False
        self.cli("seat", "start", "owner", "--dry-run")
        self.cli("seat", "protocol", "owner")
        self.assertEqual((self.configured(), self.files()), ([], []))
        self.cli("seat", "start", "owner")
        (first,) = self.configured()
        (path,) = self.files()
        self.assertEqual(path.stem, first["data"]["hash"])
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(first["data"]["role"], "owner")
        self.assertEqual(first["data"]["startup"], "legacy")
        self.assertNotIn("config", log.read(self.root, True)[0])
        # The same session starts again after an edit.
        self.runtime["roles"]["owner"]["effort"] = "low"
        self.cli("seat", "start", "owner")
        second = self.configured()[-1]
        self.assertEqual(second["execution"], first["execution"])
        self.assertNotEqual(second["data"]["hash"], first["data"]["hash"])
        self.assertEqual(len(self.files()), 2)

    def test_command_rows_and_export(self):
        self.cli("seat", "start", "owner")
        started = log.read(self.root, True)[0]
        self.assertEqual(started["config"], self.configured()[0]["data"])
        self.assertEqual(started["context"], {"memory": "disabled"})
        self.runtime["roles"]["owner"]["effort"] = "low"
        self.cli("seat", "list")
        changed = log.read(self.root, True)[0]["config"]
        self.assertEqual(list(changed), ["hash"])
        self.assertNotEqual(changed["hash"], started["config"]["hash"])
        rows, _ = self.export()
        event = next(r for r in rows["history"] if r["type"] == "seat.configured")
        self.assertEqual(event["config"], started["config"])
        self.assertEqual(settings.fingerprint(settings.canonical(event["config_def"])), event["config"]["hash"])
        listed = next(r for r in rows["commands"] if r["command"] == "seat list")
        self.assertEqual(listed["config_def"]["runtime"]["roles"]["owner"]["effort"], "low")
        attached = [r["config"]["hash"] for r in rows["history"] + rows["commands"] if "config_def" in r]
        self.assertEqual(len(attached), len(set(attached)), attached)
        # A changed file no longer fits its name.
        for path in self.files():
            path.write_text("{}")
        rows, _ = self.export()
        self.assertFalse([r for r in rows["history"] + rows["commands"] if "config_def" in r])

    def test_takeover(self):
        self.cli("seat", "start", "owner")
        alias = log.read(self.root, True)[0]["seat"]
        with patch.object(Harness, "identify", return_value=self.people["b"]):
            self.cli("seat", "takeover", alias)
        first, second = self.configured()
        self.assertEqual((second["data"]["role"], second["data"]["hash"]), ("owner", first["data"]["hash"]))
        self.assertNotEqual(second["execution"], first["execution"])
        self.assertNotIn("startup", second["data"])

    def test_delegated_start(self):
        self.cli("seat", "start", "owner")
        self.cli("seat", "start", "implementer", "--delegated")
        row = log.read(self.root, True)[0]
        self.assertEqual(row["config"]["role"], "implementer")
        self.assertTrue(row["dispatch"]["delegated"])
        self.assertEqual(len(self.configured()), 1)

    def test_memory_context_states(self):
        self.runtime["memory"]["enabled"] = True
        with patch("aos.memory.workspaces.startup", return_value="notes"):
            self.cli("seat", "start", "owner")
        self.assertEqual(log.read(self.root, True)[0]["context"], {"memory": "delivered"})
        with patch("aos.memory.workspaces.startup", side_effect=OSError):
            self.cli("seat", "start", "owner")
        self.assertEqual(log.read(self.root, True)[0]["context"], {"memory": "failed"})

    def test_failures_never_block_a_start(self):
        text = self.cli("seat", "start", "owner")
        self.assertNotIn(self.configured()[0]["data"]["hash"], json.dumps(text))
        folder = self.root / settings.FOLDER
        for path in self.files():
            path.unlink()
        folder.rmdir()
        folder.write_text("not a folder")
        self.cli("seat", "start", "owner")
        with patch("aos.observe.settings.definition", side_effect=RuntimeError):
            self.cli("seat", "start", "owner")
        self.assertEqual(len(self.configured()), 2)

    def test_retention(self):
        self.cli("seat", "start", "owner")
        (path,) = self.files()
        old = path.stat().st_mtime - 40 * 86400
        os.utime(path, (old, old))
        settings.remember(self.layers)
        self.assertGreater(path.stat().st_mtime, old + 86400)
        os.utime(path, (old, old))
        store.prune(self.root, self.layers["machine"], path.stat().st_ctime)
        self.assertEqual(self.files(), [])

    def test_public_fact(self):
        fact = dict(v=1, hash="a" * 16, role="owner", local=["wake", "/private"], startup="steering", steering="b" * 16)
        self.assertEqual(settings.public(fact | {"note": "private"}), fact | {"local": ["wake"]})
        for bad in (None, {}, dict(hash="x"), dict(hash=5)):
            self.assertEqual(settings.public(copy.copy(bad)), {})
