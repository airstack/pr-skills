import json
import os
import sqlite3
import tempfile
import time
import unittest
from contextlib import chdir, closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from aos import LIB
from aos.core import claims
from aos.docs.check import STANDARD_ALIASES
from aos.host import config, projects, skills
from aos.host.cli import main
from tests.test_host import repo


class DoctorCases(unittest.TestCase):
    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory()))
        home = base / "home"
        self.enterContext(patch.dict(os.environ, AIRSTACK_AOS_HOME=str(home), T3CODE_THREAD_ID=""))
        self.checkout = base / "checkout"
        self.config = repo(self.checkout)
        self.project = self.config / "project.jsonc"
        self.pr = self.checkout / "docs/agents/pr"
        self.aliases = dict.fromkeys(STANDARD_ALIASES, "docs:policy.md")
        self.configure({"pr": "docs/agents/pr", "docs": "docs"})
        skills.install(self.checkout, LIB, "0.10.0", False)
        (self.checkout / "docs/policy.md").write_text("# Review focus")
        self.enterContext(chdir(self.checkout))
        self.root = home / "projects/p7"
        projects.register(self.checkout, "dev", "name")
        self.path = self.root / "state/state.sqlite"
        self.enterContext(patch("aos.integrations.t3.auth.cli", side_effect=AssertionError))

    def configure(self, docs):
        data = config.load(self.project)
        self.project.write_text(json.dumps(data | dict(docs=docs, docAliases=self.aliases)))

    def run_doctor(self, expected=0):
        with redirect_stdout(StringIO()) as output:
            code = main(["--json", "doctor"])
        data = json.loads(output.getvalue())
        self.assertEqual(code, expected, data)
        self.assertEqual(data["exit"], expected)
        for item in data["result"]["problems"]:
            self.assertTrue(item["next"].startswith("aos "))
        return data["result"]


class Doctor(DoctorCases):
    def test_fresh_read_only(self):
        def files():
            return {p: (p.stat().st_size, p.stat().st_mtime_ns)
                    for p in self.checkout.parent.rglob("*")}

        (self.config / "runtime.local.jsonc").write_text('{"log":{"level":"debug"}}')
        before = files()
        result = self.run_doctor()
        self.assertEqual(before, files())
        self.assertEqual(result["docs"]["dirs"], 3)
        self.assertEqual(result["docs"]["aliases"], 9)
        self.assertGreater(result["docs"]["references"], 20)
        self.assertEqual(result["project"]["id"], "p7")
        self.assertIsNone(result["backup"]["age_s"])
        self.assertEqual(result["history"]["high"], 0)

    def test_memory_on_and_off(self):
        self.aliases.update({"memory": "aos:starters/memory.md",
                             "session-report": "aos:starters/session-report.md"})
        self.configure({"pr": "docs/agents/pr", "docs": "docs"})
        runtime = self.config / "runtime.jsonc"
        base = config.load(runtime)
        base.setdefault("roles", {}).setdefault("*", {})["startup"] = {"inject": ["@protocol", "@memory"]}
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                memory = {"enabled": enabled, "retention_days": 30}
                runtime.write_text(json.dumps(base | {"memory": memory}))
                with redirect_stdout(StringIO()) as output:
                    code = main(["--json", "doctor"])
                result = json.loads(output.getvalue())["result"]
                self.assertEqual(result.get("memory_eligible"), 0 if enabled else None, result)
                with redirect_stdout(StringIO()) as output:
                    self.assertEqual(main(["doctor"]), code)
                lines = [line.split() for line in output.getvalue().splitlines()]
                self.assertEqual(["memory_eligible", "0"] in lines, enabled, lines)
                self.assertIn("state", [line[0] for line in lines])

    def test_docs_problems(self):
        self.aliases.pop("security")
        self.aliases.pop("improve")
        self.aliases["custom"] = "pr:gone.md"
        self.configure({"pr": "docs/agents/pr", "extra": "missing", "docs": "docs"})
        with (self.pr / "protocol.md").open("a") as stream:
            stream.write("\n`aos read pr:broken.md @security @custom-missing`\n")
        problems = self.run_doctor(1)["problems"]
        findings = [(p["reason"], p["target"]) for p in problems]
        self.assertCountEqual(findings, [
            ("unknown_alias", "@custom-missing"),
            ("missing_dir", "docs.extra"), ("unmapped_alias", "@security"),
            ("unmapped_alias", "@improve"),
            ("not_found", "pr:gone.md"), ("not_found", "pr:broken.md"),
        ])
        unmapped = next(p for p in problems if p["reason"] == "unmapped_alias")
        self.assertEqual(unmapped["next"], "aos read 'aos:setup.md#aliases-and-starters'")
        self.aliases = dict.fromkeys(STANDARD_ALIASES, "pr:protocol.md")
        self.configure({"pr": "docs/agents/pr"})
        self.assertEqual(sum(p["reason"] == "missing_key" for p in
                             self.run_doctor(1)["problems"]), 1)

    def test_role_readings(self):
        runtime = self.config / "runtime.jsonc"
        runtime.write_text(json.dumps({"roles": {
            "implementer": {"reads": ["@testing", "docs:gone.md", "docs:policy.md#Absent"]},
            "owner": {"reads": ["docs:gone.md"]},
        }}))
        before = {p: p.stat().st_mtime_ns for p in self.checkout.parent.rglob("*")}
        result = self.run_doctor(1)
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in self.checkout.parent.rglob("*")})
        self.assertEqual(result["docs"]["role_reads"], 4)
        self.assertEqual(result["docs"]["deferred"], 1)
        self.assertEqual([(p["source"], p["reason"]) for p in result["problems"]], [
            ("roles.implementer.reads[1]", "not_found"),
            ("roles.implementer.reads[2]", "heading_not_found"),
            ("roles.owner.reads[0]", "not_found"),
        ])
        self.assertEqual(result["problems"][1]["next"], "aos read --toc docs:policy.md")
        runtime.write_text(json.dumps({"roles": {"owner": {"reads": ["large.md"]}}}))
        (self.checkout / "large.md").write_bytes(b"x" * (8 << 20))
        self.assertEqual(self.run_doctor(1)["problems"][0]["message"], "Reference check partial")

    def documents(self, action="list", status=0):
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["--json", "docs", action]), status, output.getvalue())
        data = json.loads(output.getvalue())
        self.assertEqual((data["command"], data["exit"]), ("docs " + action, status))
        keys = {"target", "path", "kind", "heading", "lines", "status", "reason", "used_by"}
        for item in data["result"]["documents"]:
            self.assertEqual(item.keys(), keys)
            for user in item["used_by"]:
                self.assertEqual(user.keys(), {"type", "name", "source", "line", "load", "via"})
        return data["result"], {d["target"]: d for d in data["result"]["documents"]}

    def text(self, *words, status=0):
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["docs", *words]), status)
        return output.getvalue().splitlines()

    def users(self, item):
        return [(u["type"], u["name"], u["load"], u["via"]) for u in item["used_by"]]

    def test_documents_name_every_user(self):
        self.aliases["protocol"] = "pr:protocol.md"
        self.aliases["focus"] = "docs:policy.md#Review focus"
        self.aliases["machine"] = "machine:AGENTS.local.md"
        self.aliases["memory"] = "aos:starters/memory.md"
        self.configure({"pr": "docs/agents/pr", "docs": "docs"})
        (self.checkout / "docs/two parts.md").write_text("# One\n\n## Two parts\n")
        (self.checkout / "docs/old.md").write_text("[unlisted](linked.md)\n")
        (self.checkout / "docs/start.md").write_text("Start\n")
        (self.pr / "ours.md").write_text("Ours\n")
        self.aliases["ours"] = "pr:ours.md"
        self.configure({"pr": "docs/agents/pr", "docs": "docs"})
        (self.config / "runtime.jsonc").write_text(json.dumps({"roles": {
            "*": {"startup": {"inject": ["@protocol", {"text": "Words"}]}},
            "owner": {"startup": {"inject": ["docs:two parts.md#two-parts"],
                                  "instructions": ["Words", {"file": "docs:start.md"}]},
                      "references": [{"file": "@focus", "description": "Why"}, "docs/policy.md:1-2"]},
            "ruler": {"reads": ["docs:old.md"]},
        }}))
        (self.config / "runtime.local.jsonc").write_text('{"roles":{"owner":{"references":["docs:gone.md"]}}}')
        data, found = self.documents()
        self.assertEqual((data["complete"], data["problems"], data["errors"]), (True, 0, []))
        self.assertIn("the repo's own skills", data["not_checked"])
        focus = found["docs/policy.md#review-focus"]
        self.assertEqual((focus["path"], focus["kind"], focus["heading"]), ("docs/policy.md", "section", "review-focus"))
        self.assertEqual(self.users(focus), [("alias", "focus", None, None), ("role", "owner", "on_demand", "@focus")])
        self.assertEqual(self.users(found["docs/two parts.md#two-parts"]), [("role", "owner", "start", None)])
        self.assertEqual(self.users(found["docs/start.md"]), [("role", "owner", "start", None)])
        self.assertEqual(self.users(found["docs/agents/pr/ours.md"]), [("alias", "ours", None, None)])
        self.assertEqual(found["docs/policy.md:1-2"]["lines"], "1-2")
        self.assertEqual(self.users(found["docs/old.md"]), [("role", "ruler", "start", None)])
        self.assertEqual(self.users(found["docs/"]), [("setting", "docs.docs", None, None)])
        skill = next(u for u in found["docs/policy.md"]["used_by"] if u["type"] == "skill")
        line = (self.checkout / skill["source"]).read_text().splitlines()[skill["line"] - 1]
        self.assertIn(skill["via"], line)
        self.assertFalse([t for t in found if "linked" in t or "gone" in t or "protocol.md" in t or "aos:" in t])
        lines = self.text("list")
        self.assertIn("docs/old.md · role ruler (at start)", lines)
        self.assertIn("docs/policy.md#review-focus · @focus · role owner (on demand)", lines)
        self.assertIn("'docs/two parts.md#two-parts' · role owner (at start)", lines)
        self.assertIn("more skill lines (--verbose)", "\n".join(lines))
        self.assertNotIn("(--verbose)", "\n".join(self.text("list", "--verbose")))
        self.assertEqual(lines[-1], "A document that is not listed can still be in use.")
        self.assertEqual(len(self.text("check")), 1)
        self.assertEqual(self.documents("check")[0], data)

    def test_documents_name_what_is_missing(self):
        self.aliases["lost"] = "docs:lost.md"
        self.configure({"pr": "docs/agents/pr", "docs": "docs", "extra": "nowhere"})
        (self.config / "runtime.jsonc").write_text(json.dumps({"roles": {
            "*": {"startup": {"inject": []}},
            "owner": {"startup": {"inject": ["docs:policy.md#Gone part"]}, "references": ["@lost", "@nobody"]},
        }}))
        with (self.pr / "protocol.md").open("a") as stream:
            stream.write("\n`aos read pr:broken.md docs:cited.md aos:gone.md`\n" + "`aos read docs:cited.md`\n" * 3)
        self.documents()
        data, found = self.documents("check", 1)
        self.assertEqual({t: (d["status"], d["reason"]) for t, d in found.items() if d["status"] != "ok"}, {
            "docs/lost.md": ("file_missing", None), "docs/policy.md#Gone part": ("heading_missing", None),
            "@nobody": ("invalid", "unknown_alias"), "nowhere/": ("file_missing", None),
            "docs/agents/pr/broken.md": ("file_missing", None), "docs/cited.md": ("file_missing", None),
            "aos:gone.md": ("file_missing", None),
        })
        self.assertEqual(data["problems"], 7)
        self.assertEqual((found["@nobody"]["path"], found["@nobody"]["kind"]), (None, None))
        lines = self.text("check", status=1)
        self.assertEqual(len(lines), 8)
        self.assertIn("INVALID unknown alias · @nobody · role owner (on demand)", lines)
        self.assertIn("MISSING file · docs/lost.md · @lost · role owner (on demand)", lines)
        self.assertIn("MISSING heading · 'docs/policy.md#Gone part' · role owner (at start)", lines)
        self.assertEqual(next(x for x in lines if "cited.md" in x).count("protocol.md:"), 4)
        self.assertIn("6 missing · 1 invalid", lines[-1])
        self.assertTrue(self.text("list")[0].startswith(("MISSING", "INVALID")))
        problems = self.run_doctor(1)["problems"]
        messages = " | ".join(p["message"] for p in problems)
        for name in ("docs:policy.md#gone-part · heading_not_found", "docs:lost.md · not_found",
                     "@nobody · unknown_alias", "docs:cited.md"):
            self.assertIn(name, messages)
        self.assertIn("aos docs check", [p["next"] for p in problems])

    def test_documents_are_incomplete_when_a_source_cannot_be_read(self):
        runtime, manifest = self.config / "runtime.jsonc", self.checkout / ".agents/skills/.aos-skills"
        skill = self.checkout / ".agents/skills/pr-owner/SKILL.md"
        names = json.loads(manifest.read_text())
        bad = lambda key: json.dumps(names | dict(files=names["files"] | {key: "0" * 64}))
        for path, content, name in (
                                    (runtime, None, "runtime.jsonc"), (self.pr / "landing.md", None, "pr-protocol/landing.md"),
                                    (runtime, '{"roles":{"owner":{"reads":[2,"gone.md"]}}}', "reads"),
                                    (runtime, '{"roles":{"owner":{"reads":"gone.md"}}}', "reads"),
                                    *((manifest, bad(key), "Invalid skill path") for key in
                                      ("../x.md", "pr-a/\0.md", "custom/SKILL.md", "pr-a//x.md", "pr-a.md")),
                                    (runtime, '{"roles":{"owner":{"timeout":1' + "0" * 400 + "}}}", "runtime.jsonc"),
                                    (manifest, bad(""), "Invalid skill path"), (manifest, '{"files":[]}', ".aos-skills"),(runtime, "{", "runtime.jsonc"), (manifest, None, ".agents/skills"),
                                    (runtime, '{"roles":{"owner":{"references":[7]}}}', "roles"),
                                    (self.project, "[", "project.jsonc"), (skill, None, "pr-owner/SKILL.md")):
            with self.subTest(name=name):
                before = path.read_bytes() if path.exists() else None
                path.unlink(missing_ok=True) if content is None else path.write_text(content)
                for action in ("list", "check"):
                    data, _ = self.documents(action, 2)
                    self.assertFalse(data["complete"])
                    self.assertIn(name, " ".join(data["errors"]))
                self.assertIn("NOT COMPLETE", "\n".join(self.text("check", status=2)))
                path.unlink(missing_ok=True) if before is None else path.write_bytes(before)
        self.documents("check")

    def test_linked_settings_and_skills_are_not_followed(self):
        outside = self.checkout.parent / "outside"
        for path in (self.config / "runtime.jsonc", self.checkout / ".agents/skills/pr-owner"):
            path.rename(outside)
            path.symlink_to(outside)
            self.assertIn(path.name, " ".join(self.documents("check", 2)[0]["errors"]))
            path.unlink()
            outside.rename(path)
        self.documents("check")

    def test_linked_protocol_directory_is_not_followed(self):
        self.pr.rename(self.checkout / "docs/real")
        self.pr.symlink_to("../real")
        errors = " ".join(self.documents("check", 2)[0]["errors"])
        self.assertIn("pr-protocol/protocol.md", errors)
        self.assertIn("linked skill file", errors)

    def test_documents_with_similar_selectors_stay_apart(self):
        docs = self.checkout / "docs"
        (docs / "a.md").write_text("# One\n")
        (docs / "a.md#missing").write_text("A file\n")
        (docs / "link.md").symlink_to("a.md")
        for names in (("docs:a.md#missing", "docs:link.md#missing"), ("docs:link.md#missing", "docs:a.md#missing")):
            self.aliases = dict.fromkeys(STANDARD_ALIASES, "docs:policy.md") | dict(zip(("one", "two"), names))
            self.configure({"pr": "docs/agents/pr", "docs": "docs"})
            data, found = self.documents("check", 1)
            self.assertEqual(data["problems"], 1)
            self.assertEqual((found["docs/a.md#missing"]["kind"], found["docs/a.md#missing"]["status"]), ("file", "ok"))
            self.assertEqual(found["docs/link.md#missing"]["status"], "heading_missing")

    def test_documents_follow_the_rules_of_the_reader(self):
        self.aliases |= dict(folder="docs", pattern="docs:policy.md:/Review/", slash="docs:policy.md/")
        self.configure({"pr": "docs/agents/pr", "docs": "docs"})
        (self.config / "runtime.jsonc").write_text(json.dumps({"roles": {
            "*": {"startup": {"inject": []}}, "owner": {"references": ["@folder", "@pattern"]}}}))
        with (self.pr / "protocol.md").open("a") as stream:
            stream.write("\n`aos read 'docs:gone.md:/x.*/'` `aos read 'docs:open.md` `aos read docs:<n>.md aos:gone.md:2-3`\n")
        data, _ = self.documents("check", 1)
        wrong = [(d["target"], d["status"], d["used_by"][0]["type"]) for d in data["documents"] if d["status"] != "ok"]
        self.assertCountEqual(wrong, [
            ("docs/", "invalid", "role"), ("docs/policy.md", "invalid", "role"), ("docs/policy.md/", "file_missing", "alias"),
            ("docs/gone.md", "file_missing", "skill"), ("aos read 'docs:open.md", "invalid", "skill"),
            ("aos:gone.md:2-3", "file_missing", "skill"),
        ])

    def test_documents_use_one_checkout_without_registration(self):
        import subprocess

        git = lambda *args: subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "core.hooksPath=/dev/null", *args],
            check=True, capture_output=True)
        git("add", "-A")
        git("commit", "-qm", "one")
        tree, clone = self.checkout.parent / "tree", self.checkout.parent / "clone"
        git("worktree", "add", "-q", "-b", "rename", str(tree))
        with chdir(tree):
            (tree / "docs/policy.md").rename(tree / "docs/rules.md")
            self.documents("check", 1)
            project = tree / ".aos/config/project.jsonc"
            project.write_text(project.read_text().replace("docs:policy.md", "docs:rules.md"))
            self.assertIn("docs/rules.md", self.documents("check")[1])
            # Doctor reads the settings of the primary checkout.
            self.assertIn("settings of the primary checkout",
                          " ".join(p["message"] for p in self.run_doctor(1)["problems"]))
            git("add", "-A")
            git("commit", "-qm", "two")
        git("clone", "-q", "-b", "rename", str(self.checkout), str(clone))
        home = str(self.checkout.parent / "empty")
        with chdir(clone), patch.dict(os.environ, AIRSTACK_AOS_HOME=home):
            self.documents("check")
            self.assertFalse(Path(home).exists())

    def test_documents_usage(self):
        for words in ([], ["show"], ["check", "--verbose"], ["list", "x"]):
            with redirect_stdout(StringIO()), patch("sys.stderr", StringIO()) as error:
                self.assertEqual(main(["docs", *words]), 2, words)
            self.assertIn("aos docs --help", error.getvalue())
        text = "\n".join(self.text("--help"))
        self.assertIn("aos docs check [--json]", text)
        self.assertIn("Not checked: links between repo documents", text)
        with redirect_stdout(StringIO()) as output:
            main(["--help"])
        self.assertIn(" docs,", output.getvalue())
        self.assertIn("aos docs list", output.getvalue())

    def test_docs_partial(self):
        for i in range(257):
            (self.pr / f"{i}.md").touch()
        result = self.run_doctor(1)
        self.assertEqual(result["docs"]["files"], 256)
        self.assertIn(dict(message="Reference check partial", next="aos read --dirs"),
                      result["problems"])

    def test_active_wal(self):
        db = self.enterContext(closing(sqlite3.connect(self.path)))
        db.executescript("""
            UPDATE maintenance SET backed=0,swept=0;
            UPDATE project SET seq=3;
            INSERT INTO seats(id) VALUES('a'),('b');
            INSERT INTO threads(seat,provider,thread,availability) VALUES('b','t3','t','dormant');
            UPDATE seats SET deaf_since=1 WHERE id='b';
            INSERT INTO attempts(operation,number,status,boot) VALUES('a',1,'uncertain','old');
            INSERT INTO outbox(id,kind,status,expires,stop,destination)
                VALUES('b','chat.post','queued',unixepoch()+100,'failed','["slack","user","room"]');
        """)
        db.execute("INSERT INTO waits(seat,boot,deadline,process) VALUES('a',?,?,?)",
                   (claims.BOOT, time.monotonic()+60, claims.identity()))
        db.commit()

        def database_files():
            return {p: p.read_bytes() for p in self.path.parent.glob("state.sqlite*")}

        before = database_files()
        result = self.run_doctor(1)
        self.assertEqual(before, database_files())
        wal = len(before[self.path.with_name("state.sqlite-wal")])
        self.assertEqual(result["state"]["wal_bytes"], wal)
        self.assertFalse([p for p in result["problems"] if "log is large" in p["message"]])
        with patch("aos.core.store.WAL_BYTES", wal // 5):
            self.assertTrue([p for p in self.run_doctor(1)["problems"] if "log is large" in p["message"]])
        self.assertEqual(result["sync"]["uncertain"], 1)
        self.assertEqual(result["sync"]["stuck"], 1)
        self.assertNotIn("seats", result)
        self.assertEqual([p["message"] for p in result["problems"]
                          if p["next"] == "aos seat list --refresh"], ["b stranded"])
        self.assertEqual(result["history"]["gaps"], 0)
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["doctor"]), 1)
        self.assertIn("Backup overdue · next aos events status", output.getvalue())
        self.assertIn("Sweep overdue · next", output.getvalue())

    def test_only_unhealthy_seats(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                INSERT INTO seats(id,alias) VALUES ('a','@quiet'),('b','@claimed'),
                    ('c','@pending'),('d','@deaf'),('e','@expired');
                INSERT INTO threads(seat,provider,thread,availability)
                    SELECT id,'t3',id,'dormant' FROM seats WHERE id IN ('a','b','c');
                INSERT INTO assignments(id,claimant,status) VALUES ('x','b','claimed');
                INSERT INTO messages(id,rev) VALUES ('m',1);
                INSERT INTO obligations(seat,subject,rev,opened,expires) VALUES
                    ('c','m',1,unixepoch(),unixepoch()+300),
                    ('d','m',1,unixepoch()-600,unixepoch()+300);
                INSERT INTO waits(seat,boot,deadline,process) VALUES ('e','old',0,'gone');
            """)
        result = self.run_doctor(1)
        self.assertNotIn("seats", result)
        self.assertCountEqual([p["message"] for p in result["problems"]], [
            "@claimed dormant with open work", "@pending dormant with open work",
            "@deaf deaf", "@expired stale or expired wait",
        ])
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(["doctor"]), 1)
        self.assertNotIn("@quiet", output.getvalue())
        self.assertNotIn("open_waits", output.getvalue())

    def test_paused_thread_is_deaf_only_without_a_resume(self):
        cases = [
            ("waiting", 600, False), ("completed", 600, False), ("running", 600, False),
            ("waiting", 3 * 3600, True),
            ("failed", 600, True), ("interrupted", 600, True), ("new-status", 600, True),
        ]
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("INSERT INTO messages(id,rev) VALUES ('m',1)")
            for number, (status, idle, _) in enumerate(cases):
                seat = f"s{number}"
                db.execute("INSERT INTO seats(id,alias,last_seen) VALUES (?,?,unixepoch()-?)", (seat, "@" + seat, idle))
                db.execute("INSERT INTO threads(seat,provider,thread,status,availability) VALUES (?,'t3',?,?,'paused')",
                           (seat, seat, status))
                db.execute("""INSERT INTO obligations(seat,subject,rev,opened,expires)
                              VALUES (?,'m',1,unixepoch()-500,unixepoch()+300)""", (seat,))
            db.commit()
        self.assertCountEqual(
            [p["message"] for p in self.run_doctor(1)["problems"]],
            [f"@s{number} deaf" for number, case in enumerate(cases) if case[2]],
        )

    def test_bad_layers_and_state(self):
        for path, layer in [(self.config / "runtime.local.jsonc", "runtime.local.jsonc"),
                            (self.root / "config.jsonc", "machine")]:
            original = path.read_text()
            path.write_text('{"private-value": true}')
            result = self.run_doctor(1)
            self.assertEqual(result["config"]["layer"], layer)
            self.assertNotIn("private-value", str(result))
            path.write_text(original)
        self.path.unlink()
        self.assertTrue(self.run_doctor(1)["config"]["valid"])
        self.assertFalse(self.path.exists())

    def test_pin(self):
        path = self.config / "project.jsonc"
        path.write_text(path.read_text().replace('"id"', '"aos":"0.10.1","id"'))
        (self.checkout / ".aos/aos").write_text("version=0.10.0\n")
        with patch("aos.host.doctor.VERSION", "0.11.0"):
            result = self.run_doctor(1)
        self.assertEqual(result["launcher"]["running_compatibility"], "incompatible")
        self.assertEqual(result["launcher"]["shim_compatibility"], "compatible")

        with patch("aos.host.doctor.VERSION", "0.10.2"):
            self.assertEqual(self.run_doctor()["launcher"]["running_compatibility"], "compatible")
            (self.checkout / ".aos/aos").unlink()
            self.assertEqual(self.run_doctor(1)["launcher"]["shim_compatibility"], "missing")

    def test_idle_project_and_pending_history(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                UPDATE maintenance SET swept=unixepoch()-100000,backed=unixepoch()-100000;
                UPDATE project SET seq=3;
            """)
        stamp = time.time() - 99900
        os.utime(self.path, (stamp, stamp))
        result = self.run_doctor()
        self.assertGreater(result["duties"]["sweep_age_s"], 86400)
        self.assertEqual(result["history"]["gaps"], 0)

    def test_history_classification(self):
        from aos.observe.store import SCHEMA

        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("UPDATE project SET seq=4")
        history = self.root / "events/events.sqlite"
        with closing(sqlite3.connect(history)) as db:
            history.chmod(0o600)
            db.executescript(SCHEMA + """
                INSERT INTO store(id,floor) VALUES('events',0);
                INSERT INTO events(project,id,seq,type) VALUES('p7','a',1,'maintenance.failed');
            """)
            result = self.run_doctor(1)
            self.assertEqual(result["history"]["maintenance_failures"], 1)
            self.assertEqual([p["next"] for p in result["problems"]],
                             ["aos events read --type maintenance.failed"])
            db.executescript("INSERT INTO events(project,id,seq) VALUES('p7','c',3)")
            self.assertEqual(self.run_doctor(1)["history"]["gaps"], 1)

    def test_concurrent_history(self):
        from aos.host import doctor

        snapshot = doctor.snapshot

        def race(path, shared=False):
            if path.name == "events.sqlite":
                raise doctor.ConcurrentWrite
            return snapshot(path, shared)

        with patch.object(doctor, "snapshot", race):
            self.assertEqual(self.run_doctor(1)["problems"], [
                dict(message="State changed during inspection", next="aos doctor")
            ])

    def test_checkpoint_during_a_read_is_a_retry(self):
        from aos.host import doctor

        db = self.enterContext(closing(sqlite3.connect(self.path)))
        db.execute("UPDATE maintenance SET backed=unixepoch(),swept=unixepoch()")
        db.commit()
        runs = []

        def race(layers, result, problem, shared=False, state=doctor.state):
            runs.append(1)
            if len(runs) == 1:
                problem("Wrong", "wrong")
                with doctor.snapshot(self.path) as reader:
                    reader.execute("SELECT count(*) FROM seats").fetchone()
                    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    raise sqlite3.OperationalError("disk I/O error")
            return state(layers, result, problem, shared)

        with patch.object(doctor, "state", race):
            messages = [p["message"] for p in self.run_doctor()["problems"]]
        self.assertEqual(len(runs), 2)
        self.assertFalse({"Wrong", "Unreadable or incompatible state", "State changed during inspection"} & set(messages))

    def test_constant_writes_still_give_a_result(self):
        from aos.host import doctor

        db = self.enterContext(closing(sqlite3.connect(self.path)))
        db.execute("UPDATE maintenance SET backed=unixepoch(),swept=unixepoch()")
        db.commit()
        calls = []

        def busy(database, project, check=doctor.store.database_identity):
            calls.append(1)
            db.execute("UPDATE project SET seq=seq+1")
            db.commit()
            return check(database, project)

        with patch.object(doctor.store, "database_identity", busy):
            result = self.run_doctor()
        self.assertEqual(len(calls), 3)
        self.assertIn("sync", result)
        self.assertNotIn("State changed during inspection", [p["message"] for p in result["problems"]])

    def test_shared_read_is_one_view_and_creates_no_files(self):
        from aos.host import doctor
        from aos.observe.store import SCHEMA

        history = self.root / "events/events.sqlite"
        side = [history.with_name(history.name + end) for end in ("-wal", "-shm")]
        with closing(sqlite3.connect(history)) as db:
            history.chmod(0o600)
            db.executescript("PRAGMA journal_mode=WAL;" + SCHEMA + """
                INSERT INTO store(id,floor) VALUES('events',0);
                INSERT INTO events(project,id,seq,type) VALUES('p7','a',1,'x'),('p7','b',2,'x');
            """)
            with doctor.snapshot(history, shared=True) as reader:
                db.execute("UPDATE store SET floor=1")
                db.execute("DELETE FROM events WHERE seq=1")
                db.commit()
                self.assertEqual(reader.execute("SELECT floor FROM store").fetchone()[0], 0)
                self.assertEqual(reader.execute("SELECT min(seq) FROM events").fetchone()[0], 1)
        self.assertFalse([p for p in side if p.exists()])
        with doctor.snapshot(history, shared=True) as reader:
            self.assertEqual(reader.execute("SELECT min(seq) FROM events").fetchone()[0], 2)
        self.assertFalse([p for p in side if p.exists()])

    def test_stuck_deliveries_match_report(self):
        from aos.core.snapshot import Snapshot
        from aos.plugins.report import Report, health

        data = config.load(self.project)
        data["adapters"]["forge"] = "github"
        self.project.write_text(json.dumps(data))
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            db.executescript("""
                INSERT INTO outbox(id,kind,status,created,expires,destination) VALUES
                    ('a','pr.comment','queued',1,unixepoch()+100,'["github","","room"]'),
                    ('b','pr.comment','queued',1,unixepoch()+100,'["other","me","room"]'),
                    ('c','pr.comment','queued',1,unixepoch()+100,'["github","me","room"]');
            """)
            lines = health(Snapshot(db), Report(address="board:main"), {"forge": "github"})
            self.assertIn("3 messages · 2 stuck", lines[0])
            sync = self.run_doctor(1)["sync"]
            self.assertEqual((sync["backlog"], sync["stuck"]), (3, 2))

    def test_backup_history_and_missing_transport(self):
        from aos.observe.store import SCHEMA

        with closing(sqlite3.connect(self.path)) as db:
            db.execute("UPDATE project SET seq=1")
            db.commit()
        history = self.root / "events/events.sqlite"
        with closing(sqlite3.connect(history)) as db:
            history.chmod(0o600)
            db.executescript(SCHEMA + """
                INSERT INTO store(id,floor) VALUES('events',0);
                INSERT INTO events(project,id,seq) VALUES('p7','e1',1);
            """)
        (history.parent / "losses").write_text("2 quota\n")
        manifest = self.root / "backups/copy-1/inventory.json"
        manifest.parent.mkdir()
        manifest.write_text("{}")
        os.utime(manifest, (1, 1))
        path = self.config / "project.jsonc"
        path.write_text(path.read_text().replace('"local"', '"t3"'))
        with patch("shutil.which", return_value=None):
            result = self.run_doctor(1)
        self.assertEqual(result["history"]["retained"], [1, 1])
        self.assertEqual(result["history"]["losses"], 2)
        self.assertEqual(result["backup"]["copies"], 1)
        self.assertIn("Backup overdue", [p["message"] for p in result["problems"]])
        self.assertIn("aos t3 status --check", [p["next"] for p in result["problems"]])


class T3Advice(DoctorCases):
    """The T3 MCP suggestion in init and doctor, and its problem form after a timeout."""

    LINE = ("Suggestion: T3 MCP is off. It is faster and reads threads in pages"
            " · next aos t3 mcp enable")

    def setUp(self):
        super().setUp()
        self.t3 = self.root.parents[1] / "t3"

    def in_t3(self):
        self.enterContext(patch.dict(os.environ, T3CODE_THREAD_ID="fixture"))

    def machine(self, enabled):
        self.t3.mkdir(mode=0o700, exist_ok=True)
        (self.t3 / "config.jsonc").write_text(json.dumps({"mcp": {"enabled": enabled}}))

    def user_off(self):
        (self.config / "runtime.local.jsonc").write_text('{"t3":{"mcp":"off"}}')

    def failure(self, age, message="refresh failed (T3 list timed out)"):
        from aos.host.poll import log_failure

        with patch("aos.host.poll.time.time", return_value=time.time() - age):
            log_failure(self.root, "threads", message)

    def output(self, *words):
        with redirect_stdout(StringIO()) as output:
            code = main(list(words))
        return code, output.getvalue()

    def advice(self):
        """Problems and suggestions that name the enable command."""
        code, text = self.output("--json", "doctor")
        data = json.loads(text)
        result = data["result"]
        self.assertEqual(code, int(bool(result["problems"])))
        self.assertTrue(result["config"]["valid"])
        self.assertEqual(result["suggestions"], [
            s for s in result["suggestions"] if s["next"] == "aos t3 mcp enable"])
        problems = [p["message"] for p in result["problems"] if p["next"] == "aos t3 mcp enable"]
        return len(problems), len(result["suggestions"])

    def test_init(self):
        init = "project", "init", "--alias", "dev"
        self.assertEqual(self.output(*init), (0, "Registered p7 on dev\n"))
        self.in_t3()
        with patch("builtins.input", side_effect=AssertionError):
            self.assertEqual(self.output(*init), (0, f"Registered p7 on dev\n{self.LINE}\n"))
        self.assertFalse(self.t3.exists())
        self.machine(False)
        self.assertIn(self.LINE, self.output(*init)[1])
        self.machine(True)
        self.assertEqual(self.output(*init), (0, "Registered p7 on dev\n"))
        self.machine(False)
        self.user_off()
        self.assertEqual(self.output(*init), (0, "Registered p7 on dev\n"))
        (self.config / "runtime.local.jsonc").unlink()
        (self.t3 / "config.jsonc").write_text('{"mcp":{"enabled":"broken"}}')
        self.assertEqual(self.output(*init), (0, "Registered p7 on dev\n"))

    def test_suggestion_is_not_a_problem(self):
        self.assertEqual(self.advice(), (0, 0))
        self.in_t3()
        with patch("shutil.which", return_value="t3"):
            self.assertEqual(self.advice(), (0, 1))
            code, text = self.output("doctor")
        self.assertEqual(code, 0, text)
        self.assertEqual(text.splitlines()[-1], self.LINE)

    def test_t3_adapter_counts_as_t3(self):
        self.project.write_text(self.project.read_text().replace('"local"', '"t3"'))
        self.assertEqual(self.advice(), (0, 1))

    def test_no_advice_when_on_or_off_by_choice(self):
        self.in_t3()
        self.failure(60)
        self.machine(True)
        self.assertEqual(self.advice(), (0, 0))
        self.machine(False)
        self.user_off()
        self.assertEqual(self.advice(), (0, 0))

    def test_recent_timeout_is_a_problem(self):
        self.failure(23 * 3600)
        self.assertEqual(self.advice(), (1, 0))
        code, text = self.output("doctor")
        self.assertEqual(code, 1)
        self.assertIn("! T3 thread list timed out in the last 24 hours and T3 MCP is off"
                      " · next aos t3 mcp enable\n", text)
        self.assertNotIn("Suggestion", text)

    def test_old_and_other_failures(self):
        self.in_t3()
        self.failure(25 * 3600)
        self.failure(60, "refresh failed (T3 show timed out)")
        self.failure(60, "source unavailable · T3 list timed out")
        with self.current_log().open("a") as log:
            log.write("T3 list timed out\n[]\n" + "[" * 4000 + "\n")
            log.write(json.dumps({"at": time.time(), "topic": "threads", "error": "other",
                                  "note": "refresh failed (T3 list timed out)"}) + "\n")
        self.assertEqual(self.advice(), (0, 1))

    def current_log(self):
        return self.root / "logs" / f"poll-{int(time.time() // 3600)}.jsonl"

    def test_oversized_records_are_skipped(self):
        from aos.integrations.t3 import advice

        self.in_t3()
        self.failure(0)  # in the hour that current_log() names
        record = self.current_log().read_bytes()
        # The tail of a long record is not a record of its own.
        self.current_log().write_bytes(b"x" * advice.MAX_RECORD + record)
        self.assertEqual(self.advice(), (0, 1))
        with self.current_log().open("ab") as log:
            log.write(record)
        self.assertEqual(self.advice(), (1, 0))
        with patch.object(advice, "MAX_FILE", advice.MAX_RECORD):
            self.assertEqual(self.advice(), (0, 1))

    def test_unsafe_logs_are_not_read(self):
        self.in_t3()
        self.failure(0)  # in the hour that current_log() names
        path = self.current_log()
        path.chmod(0o644)
        self.assertEqual(self.advice(), (0, 1))
        path.chmod(0o600)
        self.assertEqual(self.advice(), (1, 0))
        target = path.with_name("elsewhere")
        path.rename(target)
        path.symlink_to(target)
        self.assertEqual(self.advice(), (0, 1))
        path.unlink()
        os.mkfifo(path, 0o600)
        # Without the checks this open would block forever.
        self.assertEqual(self.advice(), (0, 1))

    def test_real_listing_failure_is_a_problem(self):
        from subprocess import TimeoutExpired

        from aos.adapters.harness import Harness
        from aos.core.store import Store
        from aos.host import reach

        with closing(sqlite3.connect(self.path)) as db:
            db.executescript("""
                INSERT INTO executions(id) VALUES(1);
                INSERT INTO seats(id,alias,role,execution,last_seen) VALUES('a','@a','owner',1,1);
                INSERT INTO threads(seat,provider,thread,project) VALUES('a','t3','target','fixture');
            """)
        with (closing(Store(self.root, "p7")) as store, patch("shutil.which", return_value="t3"),
              patch("aos.integrations.t3.transport.t3_cli.subprocess.run",
                    side_effect=TimeoutExpired("t3", 1)) as run):
            reach.refresh(store, Harness(None, "t3", "harness", settings={}), 120, force=True)
        self.assertEqual(run.call_args_list[0].args[0][:3], ["t3", "thread", "list"])
        self.assertEqual(self.advice(), (1, 0))

    def test_relative_home_still_reports(self):
        for home in ("relative", ""):
            with self.subTest(home=home), patch.dict(os.environ, AIRSTACK_AOS_HOME=home, HOME="relative"):
                code, text = self.output("--json", "doctor")
                self.assertEqual(code, 1)
                result = json.loads(text)["result"]
                self.assertFalse(result["config"]["valid"])
                self.assertEqual(result["suggestions"], [])
                self.assertIn(dict(message="Invalid T3 settings", next="aos t3 status"), result["problems"])
