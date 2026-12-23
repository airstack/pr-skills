import json
from contextlib import chdir
from pathlib import Path

from aos.docs.steering import render, LIMIT
from aos.host import config
from aos.observe import log
from tests.test_logging import LoggingCase


class Steering(LoggingCase):
    def setUp(self):
        super().setUp()
        self.enterContext(chdir(self.cwd))
        self.roles = {
            "*": {"startup": {"instructions": "First", "inject": ["@protocol"]},
                  "references": ["guide.md#Two"]},
            "reviewer": {"startup": {"instructions": [{"text": "Second"}]},
                         "format": {"instructions_heading": "# Priorités", "source": ""},
                         "references": ["guide.md#One", {"file": "@two", "description": "Override"}]},
        }
        project = self.config / "project.jsonc"
        project.write_text(json.dumps(config.load(project) | dict(
            docAliases={"protocol": "guide.md#One", "two": "guide.md#Two"})))
        Path("guide.md").write_text("---\ndescription: Test doc\n---\n# One\nPrivate text\n# Two\nDeux\n")
        (self.config / "runtime.jsonc").write_text(json.dumps({"roles": self.roles}))
        self.layers["runtime"]["roles"] = self.roles

    def test_start_and_library(self):
        listing = self.cli("read", "--references", "--role", "reviewer")["result"]
        self.assertIn("Private text", listing["text"])
        self.assertEqual(self.db.execute("select count(*) from seats").fetchone()[0], 0)
        out = self.cli("seat", "start", "reviewer")["result"]["text"]
        self.assertIn("# Priorités\nFirst\nSecond", out)
        self.assertIn("Private text", out)
        self.assertIn("Override", out)
        self.assertNotIn("aos:source", out)
        self.assertNotIn("#One", out)
        row = log.read(self.root, True)[0]
        self.assertNotIn("Private text", json.dumps(row))
        self.assertIn("covered", [x["state"] for x in row["steering"]["entries"]])
        for target in ([], ["--seat", "@reviewer-1"]):
            self.assertEqual(self.cli("read", "--references", *target)["result"]["text"], listing["text"])

    def test_optional_machine_notes(self):
        from aos.host.doctor import documents

        spec = "machine:AGENTS.local.md"
        path = self.config / "project.jsonc"
        project = config.load(path)
        project["docAliases"]["machine"] = spec
        path.write_text(json.dumps(project))
        roles = {"*": {"startup": {"inject": ["@protocol"]}}}
        before, initial = render(roles, "director", {})
        for name in (spec, "@machine"):
            roles["*"].update(startup={"inject": [name, "@protocol", name]}, references=[name])
            out, facts = render(roles, "director", {})
            self.assertEqual(out, before)
            self.assertEqual(facts["digest"], initial["digest"])
            self.assertEqual([e["state"] for e in facts["entries"]], ["absent", "delivered", "absent", "absent"])
            self.assertEqual(render(roles, "director", {}, listing=True)[0], "")
            problems = []
            documents(self.cwd, {"docs": {}, **project}, {}, problems, roles)
            self.assertFalse([p for p in problems if spec in p["message"] or "roles." in p["message"]])
        Path("AGENTS.local.md").write_text("Private notes")
        self.assertIn("machine_file_must_be_ignored", render(roles, "director", {})[0])
        Path(".gitignore").write_text("AGENTS.local.md\n")
        self.assertIn("Private notes", render(roles, "director", {})[0])
        self.assertNotIn("Private notes", render(self.roles, "director", {})[0])

    def test_source_format_and_empty_documents(self):
        Path("empty.md").write_text("---\ndescription: Empty\n---\n")
        Path("blank.md").write_text("")
        settings = {"startup": {"inject": ["empty.md", {"text": "Intro"}, "blank.md", "@protocol", "blank.md"]}}
        roles = {"*": settings}
        out, facts = render(roles, "director", {})
        self.assertEqual(out, "<!-- aos:source @protocol -->\nIntro\n# One\nPrivate text")
        self.assertEqual([e["state"] for e in facts["entries"]], ["empty", "delivered", "empty", "delivered"])
        settings["format"] = {"source": "From {selector} ({path})"}
        self.assertTrue(render(roles, "director", {})[0].startswith("From @protocol (guide.md#one)\n"))
        settings["startup"]["inject"] = ["@protocol", "empty.md", "missing.md"]
        out, _ = render(roles, "director", {})
        self.assertEqual(out.count("---"), 1)
        self.assertIn("cannot read missing.md: not_found", out)

    def test_local_replace_and_validation(self):
        local = self.config / "runtime.local.jsonc"
        local.write_text(json.dumps({"roles": {"reviewer": {"references": {"replace": []}}}}))
        layers = config.checkout(self.cwd)
        out, facts = render(layers["runtime"]["roles"], "reviewer", layers["sources"])
        self.assertNotIn("# References", out)
        for role in [{"*": {"account": "x"}}, {"reviewer": {"startup": {"bad": ""}}},
                     {"reviewer": {"references": {"text": "bad"}}}]:
            with self.assertRaises(ValueError):
                config.validate("runtime", {"roles": role})

    def test_missing_and_budget(self):
        self.roles["reviewer"]["startup"]["inject"] = ["@missing", {"text": "π" * LIMIT}]
        out = self.cli("seat", "start", "reviewer")["result"]["text"]
        self.assertIn("unknown_alias", out)
        self.assertIn("Steering truncated", out)
        self.assertIn("after compaction", out)
        self.assertLess(len(out.encode()), LIMIT + 1024)

    def test_digest_and_preview(self):
        r = self.roles["reviewer"]
        r["startup"]["inject"] = [{"text": "## Before"}, "guide.md"]
        out, initial = render(self.roles, "reviewer", {})
        self.assertIn("## Before\n# One", out)
        self.assertNotIn("description:", out)
        _, initial_listing = render(self.roles, "reviewer", {}, listing=True)
        Path("guide.md").write_text("# One\nChanged\n# Two\n")
        for listing in (True, False):
            _, changed = render(self.roles, "reviewer", {}, listing=listing)
            self.assertNotEqual((initial_listing if listing else initial)["digest"], changed["digest"])
        self.assertIn("steering_preview", self.cli("seat", "start", "reviewer", "--dry-run")["result"])
        self.assertNotIn("steering", log.read(self.root, True)[0])
        self.assertIn("Changed", self.cli("seat", "start", "implementer", "--delegated")["result"]["text"])

    def test_start_names_the_shared_rules_when_not_injected(self):
        notice = "Shared rules not included. Run `aos read pr:protocol.md`."
        inject = self.roles["*"]["startup"]
        for entries, missing in (
            (["@protocol"], False), (["machine:AGENTS.local.md"], True), ([], True), (["guide.md#Two"], True), (["@absent"], True),
            ([{"text": "x" * LIMIT}, "@protocol"], True), (["@protocol", {"text": "x" * LIMIT}], False),
        ):
            inject["inject"] = entries
            for args in (("start", "implementer"), ("start", "implementer", "--delegated"), ("protocol", "implementer")):
                with self.subTest(entries=str(entries)[:40], args=args):
                    out = self.cli("seat", *args)["result"]["text"]
                    self.assertEqual(notice in out, missing)

    def test_upgrade_proposal(self):
        from aos.docs.steering import migration
        local = self.config / "runtime.local.jsonc"
        local.write_text('{"roles":{"owner":{"reads":["@two"]}}}')
        changes = migration(self.config)["changes"]
        self.assertEqual(list(changes), [local.name])
        self.assertEqual(changes[local.name]["roles"]["owner"]["append_to_startup_inject"], ["@two"])
        self.assertEqual(changes, migration(self.config)["changes"])
        self.roles["*"]["startup"]["inject"] = []
        self.assertNotIn("Private text", self.cli("seat", "protocol", "implementer")["result"]["text"])

    def test_digest_ignores_config_location_and_order_but_retains_provenance(self):
        settings = self.roles["reviewer"]["startup"]
        settings["instructions"] = ["Alpha", "Beta"]
        _, before = render(self.roles, "reviewer", {})
        settings["instructions"].reverse()
        sources = {"runtime.roles.reviewer.startup.instructions": "runtime.local.jsonc"}
        _, after = render(self.roles, "reviewer", sources)
        self.assertEqual(before["digest"], after["digest"])
        self.assertEqual(after["entries"][1]["source"], "runtime.local.jsonc")
        self.assertEqual(after["entries"][1]["index"], 0)
        self.assertEqual(before["entries"][1]["revision"], after["entries"][2]["revision"])
        settings["instructions"][0] = "Different"
        self.assertNotEqual(before["digest"], render(self.roles, "reviewer", sources)[1]["digest"])

    def test_digest_ignores_omissions_and_distinguishes_roles(self):
        shared = {"startup": {"inject": [{"text": "X" * LIMIT}, {"text": "tail"}]}}
        roles = {"*": shared}
        _, before = render(roles, "owner", {})
        shared["startup"]["inject"].pop()
        self.assertEqual(before["digest"], render(roles, "owner", {})[1]["digest"])
        self.assertNotEqual(before["digest"], render(roles, "reviewer", {})[1]["digest"])

    def test_export_start_and_listing(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from aos.integrations.telemetry.export import commands

        self.cli("seat", "start", "reviewer")
        self.cli("read", "--references", "--role", "reviewer")
        expected = [dict(i=1, sel="references", form="path")]
        self.assertEqual(log.read(self.root, True)[0]["reads"], expected)
        with redirect_stdout(StringIO()) as stream:
            commands(self.root, {}, dict(malformed=0, latest_us=0))
        rows = {r["command"]: r for line in stream.getvalue().splitlines() for r in json.loads(line)["commands"]}
        self.assertEqual(rows["read"]["reads"], expected)
        for literal in ("First", "Second", "Private text", "Deux", "Override"):
            self.assertNotIn(literal, stream.getvalue())
        for command, flag in (("seat start", "delegated"), ("read", "listing")):
            facts = rows[command]["steering"]
            self.assertEqual(set(facts), {"version", "role", "digest", "entries", flag})
            for entry in facts["entries"]:
                keys = {"origin", "source", "kind", "index", "revision", "state"}
                if entry["state"] != "covered":
                    keys.add("bytes")
                if entry["kind"] != "instructions":
                    keys.update(("span", "target"))
                    self.assertEqual(entry["span"], {"guide.md#one": [4, 5], "guide.md#two": [6, 7]}[entry["target"]])
                    if entry["kind"] == "inject" or entry["target"] == "guide.md#two":
                        keys.add("alias")
                self.assertEqual(set(entry), keys)

    def test_dry_run_listing_keeps_read_coverage_without_steering(self):
        self.cli("--dry-run", "read", "--references", "--role", "reviewer")
        row = log.read(self.root, True)[0]
        self.assertEqual(row["mode"], "dry-run")
        self.assertEqual(row["read"]["selectors"], 0)
        self.assertEqual(row["reads"], [dict(i=1, sel="references", form="path")])
        self.assertNotIn("steering", row)
