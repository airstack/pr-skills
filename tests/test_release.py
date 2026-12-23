"""Disposable consumers, two clones, and the installed command surface."""

import json
import os
import re
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from aos.core import labels, claims, retention, backup, imports, reports
from aos.core.store import Failure
from aos.host import config, projects
from aos.host.cli import Host
from aos.sdk import Instance
from tests.test_host import fake_layers, LAUNCHER, repo


STARTERS = {
    name: f"aos:starters/{name}.md"
    for name in ("review", "security", "testing", "landing", "issues", "worktrees", "development", "versions", "improve")
} | {"protocol": "pr:protocol.md"}


class Release(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(
            patch.dict(os.environ, AIRSTACK_AOS_HOME=str(self.root / "home"))
        )
        self.checkout = self.root / "checkout"
        self.cfg = repo(self.checkout)
        self.people = [Instance("dev", claims.identity(), str(i)) for i in range(3)]

    def host(self):
        projects.register(self.checkout, "dev", "test")
        host = Host(fake_layers(self.checkout))

        def close():
            host.close()
            if hasattr(host.writer, "worker"):
                host.writer.worker.wait(timeout=8)

        self.addCleanup(close)
        return host

    def test_model_ids_and_sources(self):
        (self.cfg / "runtime.jsonc").write_text(
            json.dumps(
                {
                    "roles": {
                        "coordinator": {
                            "model": "org/model:pro[1m]",
                            "models": ["gpt-6.3-astra"],
                            "effort": "high",
                            "options": {
                                "x": 1,
                                "nested": {"y": 2},
                                "token": "private-value",
                            },
                        }
                    }
                }
            )
        )
        local = self.cfg / "runtime.local.jsonc"
        local.write_text(
            json.dumps(
                {
                    "roles": {
                        "coordinator": {
                            "model": "gpt-6.3-astra",
                            "options": {"nested": {"z": 3}},
                        }
                    }
                }
            )
        )
        self.host()

        def read(*args):
            return subprocess.check_output(
                [LAUNCHER, "config", *args], cwd=self.checkout, text=True
            )

        table = read()
        self.assertIn("runtime.roles.coordinator.model", table)
        self.assertIn("runtime.local.jsonc", table)
        self.assertIn("machine.json", table)
        self.assertNotIn("private-value", table)
        data = json.loads(read("--json"))["result"]
        role = data["runtime"]["roles"]["coordinator"]
        self.assertEqual(role["effort"], "high")
        self.assertEqual(role["options"]["nested"], {"y": 2, "z": 3})
        self.assertEqual(role["options"]["token"], "[redacted]")
        self.assertEqual(
            data["sources"]["runtime.roles.coordinator.options.nested.z"], str(local)
        )

    def test_validation(self):
        for data in [
            {"review": {"required": True}},
            {"review": {"independent": "no"}},
            {"visibility": {"issue": "open"}},
            {"routing": {"unknown": "owner"}},
            {"labels": {"hot": "lane:missing"}},
            {"limits": {"local": {"file_limit": 0}}},
        ]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                config.validate("project", dict(id="p", **data))
        for settings in (
            {"options": []},
            {"effort": 1},
            {"model": 42},
            {"models": [{}]},
        ):
            with self.assertRaises(ValueError):
                config.validate("runtime", dict(roles=dict(owner=settings)))

    def test_project_routing_and_advice(self):
        path = self.cfg / "project.jsonc"
        settings = config.load(path)
        settings.update(
            labels={"ios": "lane:x"},
            visibility={"pr": "local"},
            routing={"lane": "lead"},
            review={"required": 2, "independent": True},
            limits={"local": {"subject_limit": 12}},
        )
        path.write_text(json.dumps(settings))
        host = self.host()
        self.assertEqual(
            list(labels.lanes(host.layers["project"], ["ios", "lane:main/x"])),
            [("main", "x")] * 2,
        )

        def call(*args, i=0):
            return host.dispatch(args, instance=self.people[i])[0]

        call("seat", "start", "director")
        key = call(
            "board", "assign", "lane:x", "--role", "coordinator", "--brief", "check"
        ).split()[2]
        call("seat", "start", "coordinator", "--assignment", key, i=1)
        call("seat", "start", "lead", "--lane", "x", i=2)
        call("inbox", "send", "lane:x", "heads up")
        for i in (1, 2):
            self.assertIn("heads up", call("inbox", i=i))
        self.assertIn("local pr:1", call("inbox", "send", "pr:1", "private"))
        with self.assertRaises(Failure):
            call("inbox", "send", "pr:1", "subject too long")
        for verb in ("ready", "merge"):
            result, warnings = host.dispatch(["pr", verb, "1"], instance=self.people[0])
            self.assertTrue(result)
            self.assertNotIn("Readiness not recorded", warnings)
            self.assertIn("Review evidence 0/2 reviewers", warnings)
            self.assertIn("Missing independent review evidence", warnings)

    def test_machine_clocks_are_shared(self):
        host = self.host()
        other = self.root / "other"
        cfg = repo(other)
        (cfg / "runtime.local.jsonc").write_text(
            '{"roles":{"coordinator":{"model":"other"}}}'
        )
        projects.save(
            host.store.root / "config.jsonc", {"acked_days": 3, "sweep_seconds": 1}
        )
        host.store.db.execute("UPDATE maintenance SET swept=0")
        for checkout, model in [(other, "other"), (self.checkout, "two")]:
            layers = projects.resolve(checkout)
            self.assertEqual(layers["runtime"]["roles"]["coordinator"]["model"], model)
            self.assertEqual(layers["machine"]["acked_days"], 3)
            self.assertEqual(layers["directory"], str(host.store.root))
            self.assertTrue(retention.sweep(host.store, layers["machine"]))

    def test_installed_session_and_rollback(self):
        consumer = self.root / "empty"
        subprocess.run(["git", "init", "-q", str(consumer)], check=True)
        output = subprocess.check_output(
            ["scripts/rehearse.sh", str(consumer)], text=True
        )
        self.assertIn("Installed .aos/aos cold config (ms)", output)
        self.assertIn("Rollback verified", output)

    def test_alias_prompt_and_reuse(self):
        cwd = self.root / "empty"
        subprocess.run(["git", "init", "-q", str(cwd)], check=True)
        args = [LAUNCHER, "project", "init", "--id", "shared"]
        self.assertIn(
            "Machine alias",
            subprocess.check_output(args, cwd=cwd, input="studio\n", text=True),
        )
        machine = config.load(config.home() / "machine.json")
        self.assertEqual(machine["alias"], "studio")
        self.assertEqual(config.load(cwd / ".aos/config/project.jsonc")["docs"], config.DOCS)
        subprocess.check_output(args, cwd=cwd, input="", text=True)
        self.assertEqual(machine, config.load(config.home() / "machine.json"))

    def test_guided_setup_installed_and_upgrade(self):
        self.enterContext(patch.dict(os.environ, AIRSTACK_AOS_HOME=str(self.root / "machine home")))
        source, git = self.distribution()
        fresh = self.root / "fresh"
        subprocess.run(["git", "init", "-q", fresh], check=True)
        self.install(source, fresh)
        subprocess.run([".aos/aos", "project", "init", "--id", "demo", "--alias", "dev",
                        "--name", "Demo"], cwd=fresh, check=True, capture_output=True)

        def check(version, status=0):
            script = config.home() / "cli" / version / "guides/check-config.py"
            run = subprocess.run(["python3.15", "-IB", script], cwd=fresh,
                                 text=True, capture_output=True)
            self.assertEqual(run.returncode, status, run.stderr)
            return run.stdout + run.stderr

        command = r"""python3.15 -IB "$(aos read --dirs | sed -n 's/^aos: *\(.*\) · built in$/\1/p')/check-config.py" ."""
        guide = config.home() / "cli/0.10.0/guides/setup.md"
        self.assertIn(command, guide.read_text())
        env = dict(os.environ, PATH=str(fresh / ".aos") + os.pathsep + os.environ["PATH"])
        result = subprocess.check_output(["sh", "-ec", command], cwd=fresh, env=env, text=True)
        self.assertIn("Valid configuration", result)
        project = fresh / ".aos/config/project.jsonc"
        project.write_text(json.dumps(config.load(project) | {"aos": "0.10"}))
        self.assertNotIn("running", check("0.10.0"))
        project.write_text(json.dumps(config.load(project) | {"aos": "0.11"}))
        self.assertIn("install a release in series 0.11", check("0.10.0", 1))
        project.write_text(json.dumps(config.load(project) | {"aos": "1.0.0"}))
        error = check("0.10.0", 1)
        self.assertIn(f"{project}: pin 1.0.0", error)
        self.assertIn("install 1.0.0 and run its guides/check-config.py", error)
        self.assertNotIn("setup update", error)
        project.write_text(json.dumps(config.load(project) | {"aos": "0.10.1"}))
        warning = check("0.10.0")
        self.assertIn("install 0.10.1 and run its guides/check-config.py", warning)
        self.assertNotIn("setup update", warning)
        git("tag", "v0.10.1")
        other = self.root / "other"
        repo(other)
        self.install(source, other, "v0.10.1")
        project.write_text(json.dumps(config.load(project) | {"aos": "0.10.0"}))
        subprocess.run([".aos/aos", "setup", "update", "0.10.1"], cwd=fresh,
                       check=True, capture_output=True)
        self.assertIn("Valid configuration", check("0.10.1"))
        for hint in ("aliases-and-starters", "doc-directories-and-aliases"):
            subprocess.run([".aos/aos", "read", "aos:setup.md#" + hint],
                           cwd=fresh, check=True, capture_output=True)

    def test_candidate_layers_and_errors(self):
        project = self.cfg / "project.jsonc"
        project.write_text(json.dumps(config.load(project) | {"aos": "0.10.0"}))
        tree = self.root / "candidate"
        for args in (["add", ".aos/config/project.jsonc", ".aos/config/runtime.jsonc"],
                     ["commit", "-qm", "Consumer"], ["worktree", "add", "-q", "--detach", tree]):
            subprocess.run(["git", *args], cwd=self.checkout, check=True)
        draft = tree / ".aos/config"
        (draft / "runtime.local.jsonc").write_text("ignored")
        local = self.cfg / "runtime.local.jsonc"
        script = Path.cwd() / "guides/check-config.py"

        def snapshot():
            return {p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
                    for root in (self.cfg, config.home()) for p in root.rglob("*")}

        def check(status):
            before = snapshot()
            run = subprocess.run(["python3.15", "-IB", script, tree], capture_output=True, text=True)
            self.assertEqual(snapshot(), before)
            self.assertEqual(run.returncode, status, run.stderr)
            self.assertNotIn("Traceback", run.stderr)
            return run.stderr if status else run.stdout

        self.assertIn("Machine: defaults", check(0))
        self.assertFalse(config.home().exists())
        projects.register(self.checkout, "dev", "Demo")
        machine = config.home() / "projects/p7/config.jsonc"
        self.assertIn(str(machine), check(0))
        runtime = draft / "runtime.jsonc"
        candidate = draft / "project.jsonc"
        for path, content, message in [
            (candidate, '{/*first\nsecond*/\n"id":}', ":3: Expecting value"),
            (candidate, '{"id":"p7","id":"p8"}', "Duplicate setting"),
            (candidate, '[]', "Expected object"),
            (candidate, '{"id":"p7","aos":"latest"}', "Invalid aos pin"),
            (candidate, '{"id":"p7","extra":1}', "Unknown project key"),
            (candidate, '{"id":"p7","boards":{"main":{"repo_id":0}}}', "boards.main.repo_id: Invalid repository ID"),
            (candidate, '{"id":"p7","aos":"0.10.0","adapters":{"forge":"bad"}}', "adapters.forge: Unknown adapter bad"),
            (runtime, '{"roles":{"owner":{"models":[1]}}}', "roles.owner.models: Invalid model"),
            (runtime, '{"roles":{"owner":{"effort":0}}}', "roles.owner.effort: Invalid effort"),
            (local, '{"log":{"level":"bad"}}', "Invalid log.level"),
            (local, '{"roles":{"coordinator":{"max_timeout":10}}}', "coordinator exceeds max_timeout"),
            (machine, '{"fence_days":2}', "Minimum fence retention"),
        ]:
            with self.subTest(message):
                original = path.read_bytes()
                path.write_text(content)
                error = check(1)
                path.write_bytes(original)
                self.assertIn(str(path), error)
                self.assertIn(message, error)
        runtime.unlink()
        self.assertIn(str(runtime), check(1))
        runtime.symlink_to(self.cfg / "runtime.jsonc")
        self.assertIn("Linked config", check(1))

    def test_read_installed_guides_and_worktree(self):
        from aos.docs.reader import render

        source, _ = self.distribution()
        project = self.cfg / "project.jsonc"
        docs = {"pr": "docs/agents/pr"}
        project.write_text(json.dumps(config.load(project) | {"docs": docs}))
        self.install(source, self.checkout)
        launcher = self.checkout / ".aos/aos"
        pr = self.checkout / docs["pr"]
        self.assertTrue((pr / "protocol.md").exists())
        self.assertEqual(config.load(project)["docs"], docs)
        self.assertFalse((pr / "setup").exists())

        def run(*args, cwd=pr):
            return subprocess.check_output([launcher, *args], cwd=cwd, text=True).rstrip()

        release = config.home() / "cli/0.10.0"
        self.assertIn(str(release / "guides/setup.md"), run("read", "aos:setup.md"))
        settings = project.read_text()
        project.write_text(json.dumps(config.load(project) | {"aos": "1.0.0"}))
        self.assertIn("# Configure a checkout", run("read", "aos:setup.md"))
        project.write_text(settings)
        (self.checkout / "policy.md").write_text("# Policy\n" + "item\n" * 60)
        for args in (["policy.md"], ["policy.md:2-5"], ["policy.md#Policy"], ["policy.md:/item/"],
                     ["--toc", "policy.md"], ["pr:"], ["policy.md", "policy.md:2-3"]):
            data = json.loads(run("read", "--json", *args))["result"]
            self.assertEqual(render(data, 25000), run("read", *args))
        # The reader charges the absolute path against each page.
        budget = str(270 + len(str(self.checkout / "policy.md")))
        for regex in (False, True):
            selector = "policy.md:/item/" if regex else "policy.md"
            args = [selector]
            seen = []
            for _ in range(15):
                data = json.loads(run("read", "--json", "--max-chars", budget, *args))["result"]
                for b in data["blocks"]:
                    seen.extend(range(b["start"], b["end"] + 1))
                if not (mark := data.get("truncated")):
                    break
                args = [selector, "--resume", mark["resume"]] if regex else [mark["next"]]
            self.assertEqual(seen, list(range(1, 62)))
        run("project", "init", "--alias", "dev")
        (pr / "protocol.md").write_text("Local rules")
        self.assertIn("Local rules", run("seat", "start", "owner"))
        linked = self.root / "linked"
        for args in (["add", "-f", ".aos/config/project.jsonc", "docs"],
                     ["commit", "-qm", "Consumer"], ["worktree", "add", "-q", "--detach", linked]):
            subprocess.run(["git", *args], cwd=self.checkout, check=True)
        (linked / docs["pr"] / "protocol.md").write_text("Branch rules")
        (linked / ".aos/config/project.jsonc").write_text("{")
        self.assertIn("Branch rules", run("read", "pr:protocol.md", cwd=linked))
        self.assertIn("Local rules", run("seat", "start", "owner", cwd=linked))

    def test_standard_aliases_installed_and_remapped(self):
        source, git = self.distribution()
        self.install(source, self.checkout)
        project = self.cfg / "project.jsonc"
        installed = self.checkout / ".agents/skills"
        self.assertEqual(config.load(project)["docAliases"], STARTERS)
        self.assertFalse((self.checkout / "docs").exists())

        def run(*args):
            return subprocess.check_output([".aos/aos", *args], cwd=self.checkout, text=True)

        def check_files():
            for file in (source / "skills").rglob("*.md"):
                self.assertEqual((installed / file.relative_to(source / "skills")).read_bytes(),
                                 file.read_bytes(), file)

        check_files()
        reads = {}
        for skill in installed.rglob("*.md"):
            for command in re.findall(r"`aos read ([^`\n]*@[^`\n]*)`", skill.read_text()):
                reads[command] = run("read", *command.split())
                self.assertIn("Starter only", reads[command])
        self.assertEqual({word[1:] for cmd in reads for word in cmd.split() if word.startswith("@")},
                         set(STARTERS) - {"protocol"})
        self.assertIn("need security review?", reads["@review"])
        self.assertIn("private reporting channel", reads["@security pr:review/security.md"])
        self.assertIn("# Security review", reads["@security pr:review/security.md"])
        run("project", "init", "--alias", "dev")
        self.assertNotIn("Starter only", run("seat", "start", "owner"))

        docs = self.checkout / "docs"
        docs.mkdir()
        policy = docs / "team.md"
        policy.write_text("# Team\n## Review\nRequest security review for changes to billing.\n## Other\nHidden\n")
        copy = docs / "security.md"
        starter = (source / "guides/starters/security.md").read_text()
        copy.write_text(starter.split("\n")[0] + "\nReport privately to the billing team.\n")
        settings = config.load(project)
        settings["docAliases"].update(review="docs:team.md#Review", security="docs:security.md")
        project.write_text(json.dumps(settings))
        check_files()
        review = run("read", "@review")
        self.assertIn("changes to billing", review)
        self.assertNotIn("Hidden", review)
        self.assertIn("billing team", run("read", "@security", "pr:review/security.md"))

        before = [file.read_bytes() for file in (policy, copy)]
        with (source / "skills/pr-owner/SKILL.md").open("a") as out:
            out.write("\nUpdated guidance.\n")
        git("commit", "-qam", "Update owner guidance")
        git("tag", "v0.10.1")
        other = self.root / "other"
        repo(other)
        self.install(source, other, "v0.10.1")
        run("setup", "update", "v0.10.1")
        run("setup", "skills", "update")
        check_files()
        self.assertEqual(config.load(project)["docAliases"], settings["docAliases"])
        self.assertEqual([file.read_bytes() for file in (policy, copy)], before)
        self.assertEqual(run("read", "@review"), review)

    def test_prepare_keeps_existing_aliases(self):
        from aos.host import installation

        project = self.cfg / "project.jsonc"
        for aliases in ('{}', '{/* keep */ "review": "team.md#Review"}'):
            project.write_text('{"id":"p7","docAliases":' + aliases + '}')
            with projects.locked():
                installation.prepare(project, "0.10.0")
            self.assertIn('"docAliases":' + aliases, project.read_text())
            self.assertEqual(project.read_text().count('"docAliases"'), 1)
            self.assertEqual(config.load(project)["docs"], config.DOCS)

    def test_read_install_updates(self):
        from aos.host import skills

        source, _ = self.distribution()
        self.install(source, self.checkout)
        project = self.cfg / "project.jsonc"
        self.assertIn("// A board", project.read_text())
        self.assertEqual(config.load(project)["docs"], config.DOCS)
        self.assertEqual(config.load(project)["docAliases"], STARTERS)
        file = self.checkout / config.DOCS["pr"] / "protocol.md"
        file.write_text("Custom")
        pristine = source / "skills/pr-protocol/protocol.md"
        pristine.write_text("Updated")
        manifest = self.checkout / ".agents/skills/.aos-skills"
        before = manifest.read_bytes()
        args = self.checkout, source, "0.10.1"
        notice = skills.install(*args, True)
        self.assertIn(str(pristine), notice[0])
        self.assertEqual(before, manifest.read_bytes())
        self.assertEqual(skills.install(*args, False), notice)
        self.assertEqual(file.read_text(), "Custom")
        self.assertEqual(skills.install(*args, False), [])
        before = manifest.read_bytes()
        for docs, reason in (({"pr": "moved"}, "git mv"), ({}, "add .docs")):
            project.write_text(json.dumps(config.load(project) | {"docs": docs}))
            with self.assertRaisesRegex(ValueError, reason):
                skills.install(*args, False)
            self.assertEqual(before, manifest.read_bytes())
            self.assertFalse((self.checkout / "moved").exists())
        self.assertIn("Warning:", self.host().dispatch(["seat", "start", "owner"], instance=self.people[0])[0])

    def test_installed_protocol(self):
        project = self.cfg / "project.jsonc"
        project.write_text(json.dumps(config.load(project) | {"docs": config.DOCS}))
        skills = self.checkout / ".agents/skills"
        (skills / "pr-protocol").mkdir(parents=True)
        (skills / "pr-protocol/protocol.md").write_text("Installed shared rules")
        for name in ("pr-owner", "custom"):
            (skills / name).mkdir()
            (skills / name / "SKILL.md").write_text("---\nname: private-marker\n---\nRole body")
        host = self.host()
        hint = "If your role instructions are missing from context, read "
        for role, name, flags in (("owner", "pr-owner", []), ("owner", "pr-owner", []),
                                  ("custom", "custom", ["--delegated"])):
            text = host.dispatch(["seat", "start", role, *flags], instance=self.people[0])[0]
            self.assertIn("Installed shared rules", text)
            self.assertNotIn("private-marker", text)
            self.assertNotIn("Role body", text)
            self.assertEqual(text.count(hint), 1)
            self.assertIn(hint + f".agents/skills/{name}/SKILL.md", text.splitlines())

    def test_resolve_foreground_attempt(self):
        host = self.host()
        adapter = host.providers["fake-github"]
        adapter.control.write_text("absent")
        with self.assertRaises(Failure) as error:
            host.dispatch(["pr", "merge", "12"], instance=self.people[0])
        operation = error.exception.details["attempt"]
        result, _ = host.dispatch(
            ["inbox", "resolve", operation], instance=self.people[0], operator=True
        )
        self.assertIn("no resend", result)
        self.assertFalse(adapter.path.exists())
        self.assertFalse(host.store.db.execute("SELECT * FROM merge_locks").fetchone())
        self.assertEqual(
            tuple(
                host.store.db.execute(
                    "SELECT status,event_type FROM attempts"
                ).fetchone()
            ),
            ("resolved", "sync.resolved"),
        )

    def test_offline_restore_command(self):
        host = self.host()
        bundle = self.root / "bundle"
        destination = self.root / "target"
        backup.snapshot(host.store, bundle)
        result = subprocess.check_output(
            [
                LAUNCHER,
                "project",
                "restore",
                str(bundle),
                str(destination),
                "--ledger",
                str(host.store.root),
            ],
            cwd=self.checkout,
            text=True,
        )
        self.assertIn("0 messages quarantined", result)
        self.assertTrue((destination / "state/state.sqlite").is_file())

    def test_expiry_does_not_resume_pause(self):
        host = self.host()

        def call(*args, i=0):
            return host.dispatch(args, instance=self.people[i])[0]

        call("seat", "start", "director")
        call("seat", "start", "owner", i=1)
        key = call("board", "pause", "FREEZE").split()[0]
        host.store.db.execute("UPDATE mail SET expires=0")
        self.assertNotIn("FREEZE", call("inbox", i=1))
        with self.assertRaisesRegex(Failure, "PAUSED"):
            call("pr", "ready", "1", i=1)
        call("board", "resume", key)
        self.assertEqual(call("pr", "ready", "1", i=1)["status"], "confirmed")

    def test_imported_lane_labels_follow_the_current_version(self):
        from aos.sdk import Source, Observation

        host = self.host()
        host.store.routing.project["labels"] = {"Team X": "lane:x"}
        source = Source("fake-github", "org/repo", 1, "pr:org/repo#1", "login", ())
        for version, names in [("1", ["Team X"]), ("2", [])]:
            item = Observation(
                "repo",
                "state",
                version,
                version,
                "state",
                {"labels": names, "state": "open"},
            )
            host.store.write(lambda tx: imports.accept(tx, source, item, (), 1))
            self.assertEqual(
                source.topic in reports.scope(host.store.db, "lane:main/x"), bool(names)
            )

    def test_active_writer_is_busy_and_defers_expiry(self):
        import time
        from aos.core import waits
        from aos.host.duties import Duties

        host = self.host()
        db = host.store.db
        host.dispatch(["seat", "start", "director"], instance=self.people[0])
        host.dispatch(["seat", "start", "owner"], instance=self.people[1])
        host.dispatch(["issue", "claim", "7"], instance=self.people[1])
        host.dispatch(["board", "pause", "FREEZE"], instance=self.people[0])
        seat = db.execute("SELECT id FROM seats WHERE role='owner'").fetchone()[0]
        grace = host.layers["machine"]["listener_grace"]
        db.execute("UPDATE obligations SET opened=?", (time.time() - 2 * grace,))
        db.execute(
            "UPDATE seats SET last_seen=? WHERE id=?", (time.time() - grace - 1, seat)
        )
        self.assertEqual(waits.health(db, seat, grace), "deaf")
        host.duties = Duties(host)
        with patch("aos.core.mail.expire") as expire:
            host.dispatch(["inbox"], instance=self.people[1])
            self.assertEqual(waits.health(db, seat, grace), "busy")
            self.assertIsNone(
                db.execute(
                    "SELECT deaf_since FROM seats WHERE id=?", (seat,)
                ).fetchone()[0]
            )
            self.assertFalse(
                db.execute(
                    "SELECT 1 FROM mail WHERE title LIKE '%no waiter%'"
                ).fetchone()
            )
            db.execute("UPDATE mail SET expires=0")
            result, _ = host.dispatch(["inbox"], instance=self.people[1])
            self.assertNotIn("FREEZE", result)
            expire.assert_not_called()

    def test_sweep_start_lock_is_inherited_and_released(self):
        from aos.host.duties import Duties
        from unittest.mock import Mock

        host = self.host()
        host.store.db.execute("UPDATE maintenance SET swept=0")
        children = []

        def launch(*args, pass_fds, **kwargs):
            children.append(os.fdopen(os.dup(pass_fds[0]), "r+"))
            self.addCleanup(children[-1].close)
            return Mock()

        with patch("aos.host.duties.subprocess.Popen", side_effect=launch):
            for _ in range(64):
                Duties(host).turn()
            self.assertEqual(len(children), 1)
            children.pop().close()
            Duties(host).turn()
            self.assertEqual(len(children), 1)

    def test_hook_process_context_depends_on_invocation(self):
        from aos.host import cli
        from contextlib import redirect_stdout
        from io import StringIO

        host = self.host()
        self.assertEqual(host.registry.hook_context.get_start_method(), "forkserver")
        self.assertFalse(host.registry.hooks.get(("config", "before")))
        self.assertTrue(host.registry.hooks["fixture send", "before"])
        build = cli.registry.build

        def with_hooks(*args):
            registry = build(*args)
            for path in ("config", "inbox --wait"):
                registry.hook(path, "before", lambda call, result: ())
            return registry

        for words, method in (
            (["config"], "fork"),
            (["inbox", "--wait"], "forkserver"),
        ):
            with (
                patch.object(cli.registry, "build", side_effect=with_hooks),
                patch.object(projects, "resolve", return_value=host.layers),
                patch.object(
                    Host, "dispatch", autospec=True, return_value=("done", [])
                ) as dispatch,
                redirect_stdout(StringIO()),
            ):
                self.assertEqual(cli.main(words), 0)
                invocation = dispatch.call_args.args[0]
                self.assertEqual(
                    invocation.registry.hook_context.get_start_method(), method
                )

    def distribution(self):
        import shutil

        source = self.root / "distribution"
        source.mkdir()

        def git(*args):
            subprocess.run(["git", *args], cwd=source, check=True)

        git("init", "-q")
        for name in ("aos", "scripts", "skills", "guides"):
            shutil.copytree(name, source / name, ignore=shutil.ignore_patterns("__pycache__"))
        git("add", ".")
        git("commit", "-qm", "Runtime")
        git("tag", "v0.10.0")
        return source, git

    def test_python_selection(self):
        import sys

        env = dict(os.environ, PATH=str(self.root))
        env.pop("AOS_PYTHON", None)

        def resolve(**overrides):
            return subprocess.run(
                ["scripts/python.sh"], env=env | overrides, capture_output=True, text=True
            )

        fallback = self.root / "python3"
        preferred = self.root / "python3.15"
        wrong = self.root / "wrong"
        wrong.write_text("#!/bin/sh\necho 3.14\n")
        wrong.chmod(0o755)
        fallback.symlink_to(wrong)
        missing = resolve()
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("Python 3.15", missing.stderr)
        fallback.unlink()
        fallback.symlink_to(sys.executable)
        self.assertEqual(resolve().stdout.strip(), str(fallback))
        preferred.symlink_to(sys.executable)
        self.assertEqual(resolve().stdout.strip(), str(preferred))
        for value in ("python3", str(wrong), str(self.root / "missing")):
            bad = resolve(AOS_PYTHON=value)
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("AOS_PYTHON", bad.stderr)

    def test_python_search_uses_base_interpreter_outside_venv(self):
        import sys

        venv = self.root / "venv"
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", venv], check=True)
        python = venv / "bin/python3.15"
        env = dict(os.environ, PATH=str(python.parent))
        env.pop("AOS_PYTHON", None)
        selected = subprocess.check_output(["scripts/python.sh"], env=env, text=True).strip()
        self.assertFalse(Path(selected).is_relative_to(venv))
        self.assertTrue(Path(selected).samefile(sys._base_executable or sys.executable))
        env["AOS_PYTHON"] = str(python)
        self.assertEqual(
            subprocess.check_output(["scripts/python.sh"], env=env, text=True).strip(),
            str(python),
        )

    def test_launcher_runs_recorded_python_without_uv(self):
        import sys

        source, _ = self.distribution()
        python = self.root / "test's python"
        python.write_text("""#!/bin/sh
if [ -n "$COUNT_STARTS" ]; then echo "$0"; fi
exec "$REAL_PYTHON" "$@"
""")
        python.chmod(0o755)
        env = dict(
            os.environ,
            AOS_PYTHON=str(python),
            REAL_PYTHON=sys.executable,
        )
        subprocess.check_output(
            [source / "scripts/install.sh", self.checkout, "v0.10.0", "--exact"], env=env
        )
        del env["AOS_PYTHON"]
        env["COUNT_STARTS"] = "1"
        launcher = self.checkout / ".aos/aos"
        # Only the machine launcher starts Python, once.
        self.assertNotIn("uv run", launcher.read_text())
        self.assertNotIn("python", launcher.read_text())
        self.assertEqual(
            subprocess.check_output([launcher, "--version"], env=env, text=True).splitlines(),
            [str(python), "aos v0.10.0"]
        )
        python.unlink()
        missing = subprocess.run(
            [launcher], check=False, env=env, capture_output=True, text=True
        )
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn(str(python), missing.stderr)
        self.assertIn("install.sh", missing.stderr)
        machine = config.home() / "cli/0.10.0/aos"
        missing = subprocess.run(
            [machine], check=False, env=env, capture_output=True, text=True
        )
        self.assertIn("remove " + str(machine.parent), missing.stderr)
        self.assertIn("reinstall", missing.stderr)

    def install(self, source, repo, tag="v0.10.0"):
        subprocess.check_output(
            [source / "scripts/install.sh", repo, tag, "--exact"],
            text=True,
            stderr=subprocess.PIPE,
        )

    def test_atomic_immutable_install_and_missing_launcher(self):
        source, git = self.distribution()
        cli = config.home() / "cli"
        entry = source / "aos/entry.py"
        entry.write_text("invalid python\n")
        git("commit", "-qam", "Bad release")
        git("tag", "v0.10.1")
        for tag in ("main", "v0.10.1", "v0.10.2"):
            with self.assertRaises(subprocess.CalledProcessError):
                self.install(source, self.checkout, tag)
        self.assertEqual(list(cli.iterdir()), [])
        self.install(source, self.checkout)
        directory = cli / "0.10.0"
        compiled = directory / "lib/aos/host/__pycache__/cli.cpython-315.pyc"
        before = {p: p.stat().st_mtime_ns for p in directory.rglob("*")}
        self.assertIn(compiled, before)
        self.install(source, self.checkout)
        self.assertEqual(
            before, {p: p.stat().st_mtime_ns for p in directory.rglob("*")}
        )
        self.assertFalse((self.checkout / ".aos/runtime").exists())
        path = self.cfg / "project.jsonc"
        self.assertEqual(config.load(path)["aos"], "0.10.0")
        self.assertIn("// A board", path.read_text())
        # The checkout launcher fails only when its own version cannot run.
        machine = directory / "aos"
        moved = self.root / "moved"
        for broken, repair in (
            (lambda: machine.chmod(0o644), lambda: machine.chmod(0o755)),
            (lambda: directory.rename(moved), lambda: moved.rename(directory)),
        ):
            broken()
            missing = subprocess.run(
                [self.checkout / ".aos/aos", "--version"],
                check=False,
                capture_output=True,
                text=True,
            )
            repair()
            self.assertEqual(missing.returncode, 1)
            self.assertIn("AOS 0.10.0 unavailable", missing.stderr)
            self.assertIn("aos setup install 0.10.0", missing.stderr)
            self.assertIn(f'scripts/install.sh "{self.checkout}" v0.10.0', missing.stderr)

    def test_latest_install_and_project_init_from_machine_launcher(self):
        source, git = self.distribution()
        git("tag", "v0.10.1")
        gh = self.root / "gh"
        gh.write_text(
            '#!/bin/sh\ntest "$1 $2" = "release view" || exit 1\necho v0.10.1\n'
        )
        gh.chmod(0o755)
        env = dict(
            os.environ,
            PATH=f"{self.root}:{os.environ['PATH']}",
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0=f"url.{source.as_uri()}.insteadOf",
            GIT_CONFIG_VALUE_0="https://github.com/airstack/pr-skills.git",
        )
        empty = self.root / "empty"
        subprocess.run(["git", "init", "-q", empty], check=True)
        for flags in (["--dry-run"], []):
            raw = subprocess.check_output(
                [LAUNCHER, "--json", "setup", "install", *flags],
                env=env,
                cwd=empty,
            )
            self.assertEqual(json.loads(raw)["result"]["version"], "0.10.1")
            self.assertEqual(config.home().exists(), not flags)
            self.assertEqual([f.name for f in empty.iterdir()], [".git"])
        launcher = config.home() / "cli/0.10.1/aos"
        subprocess.check_output(
            [launcher, "project", "init", "--id", "fresh", "--alias", "dev"],
            cwd=empty,
        )
        self.assertEqual(
            config.load(empty / ".aos/config/project.jsonc"),
            {"aos": "0.10", "id": "fresh", "docs": config.DOCS, "docAliases": STARTERS},
        )
        subprocess.check_output([".aos/aos", "setup", "skills", "install"], cwd=empty)
        self.assertTrue((empty / ".claude/skills/pr-owner/SKILL.md").is_file())
        machine = config.home() / "machine.json"
        registry = config.home() / "projects.json"
        projects.save(machine, config.load(machine) | {"future": True})
        # An older registry stores a string name per ID and has no checkout pin index.
        pins = config.home() / "checkout-pins.json"
        pins.unlink()
        projects.save(registry, {"fresh": "Original"})
        self.assertEqual(projects.resolve(empty)["name"], "Original")
        subprocess.check_output([".aos/aos", "project", "init"], cwd=empty)
        self.assertEqual(config.load(registry), {"fresh": "Original"})
        self.assertTrue(config.load(machine)["future"])
        self.assertEqual(config.load(pins)["roots"], [str(empty)])
        for file, bad, commands in (
            (registry, {"fresh": {}}, [("config",), ("project", "init")]),
            (machine, {"id": 1}, [("config",), ("project", "init")]),
            (pins, {"roots": [42]}, [("setup", "list"), ("setup", "prune")]),
        ):
            original = config.load(file)
            projects.save(file, bad)
            for args in commands:
                result = subprocess.run(
                    [".aos/aos", *args],
                    cwd=empty,
                    check=False,
                    capture_output=True,
                    text=True,
                )
                self.assertIn(f"Repair {file}", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
            projects.save(file, original)

    def test_relative_shim_repair_and_config_links(self):
        source, _ = self.distribution()
        self.install(source, self.checkout)
        launcher = self.checkout / ".aos/aos"
        machine = config.home() / "cli/0.10.0/aos"
        sub = self.checkout / "sub"
        sub.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(self.checkout)
        for command in ("../.aos/aos", alias / ".aos/aos", machine):
            self.assertEqual(
                subprocess.check_output(
                    [command, "--version"],
                    cwd=sub,
                    env=dict(os.environ, PATH=str(sub)),
                ),
                b"aos v0.10.0\n",
            )
        # A link from a directory on PATH runs the release it points to.
        link = self.root / "bin/aos"
        link.parent.mkdir()
        link.symlink_to(machine)
        self.assertEqual(
            subprocess.check_output(["aos", "--version"], cwd=sub, env=dict(
                os.environ, PATH=f"{link.parent}:{os.environ['PATH']}"
            )),
            b"aos v0.10.0\n",
        )
        # Installation checks cover the entire release tree.
        from aos.host import installation

        moved = self.root / "launcher"
        machine.rename(moved)
        machine.symlink_to(moved)
        self.assertIsNone(installation.installed_commit(machine.parent))
        machine.unlink()
        moved.rename(machine)
        nested = machine.parent / "lib/aos/host/link"
        nested.symlink_to(machine)
        self.assertIsNone(installation.installed_commit(machine.parent))
        with self.assertRaises(subprocess.CalledProcessError):
            self.install(source, self.checkout)
        nested.unlink()
        for file in (self.cfg, self.cfg / "project.jsonc"):
            moved = self.root / "moved"
            file.rename(moved)
            file.symlink_to(moved)
            result = subprocess.run(
                [launcher, "config"],
                capture_output=True,
                check=False,
                cwd=self.checkout,
            )
            self.assertIn(b"Linked config", result.stderr)
            file.unlink()
            moved.rename(file)
        stale = "#!/bin/sh\n# AOS checkout launcher\nexit 1\n"
        launcher.write_text(stale)
        self.install(source, self.checkout)
        self.assertEqual(
            subprocess.check_output([launcher, "--version"]), b"aos v0.10.0\n"
        )
        launcher.write_text(stale)
        subprocess.check_output(
            [machine, "project", "init", "--alias", "dev"], cwd=self.checkout
        )
        self.assertEqual(
            subprocess.check_output([launcher, "--version"]), b"aos v0.10.0\n"
        )
        launcher.write_text("#!/bin/sh\nexit 42\n")
        with self.assertRaises(subprocess.CalledProcessError):
            self.install(source, self.checkout)
        self.assertIn("exit 42", launcher.read_text())

    def test_prune_respects_other_process_and_recovers_interrupted_removal(self):
        from aos.host import installation

        source, git = self.distribution()
        git("tag", "v0.10.1")
        self.install(source, self.checkout)
        other = self.root / "other"
        subprocess.run(["git", "init", "-q", other], check=True)
        self.install(source, other, "v0.10.1")
        cli = config.home() / "cli"
        old = cli / "0.10.0"
        launcher = other / ".aos/aos"

        def run(command, *args):
            return json.loads(
                subprocess.check_output(
                    [launcher, "setup", command, *args, "--json"],
                    cwd=self.root,
                )
            )

        # A real command waits for input before registration. Move its pin while
        # it holds the shared lock, then prune from a different running version.
        with subprocess.Popen(
            [old / "aos", "project", "init"],
            cwd=self.checkout,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
        ) as process:
            try:
                prompt = b"Machine alias: "
                self.assertEqual(process.stdout.read(len(prompt)), prompt)
                installation.prepare(self.cfg / "project.jsonc", "0.10.1")
                for action in ("list", "prune"):
                    rows = run(action)["result"]["versions"]
                    self.assertEqual([r["running"] for r in rows], [True, True])
                    self.assertEqual(rows[0]["projects"], [])
                    self.assertFalse(rows[0]["remove"])
                    self.assertTrue(old.is_dir())
            finally:
                process.terminate()
        (cli / ".install-abandoned").mkdir()
        preview = run("prune", "--dry-run")["result"]
        self.assertTrue(preview["versions"][0]["remove"])
        self.assertEqual(preview["cleanup"], [".install-abandoned"])
        self.assertTrue(old.exists())
        self.assertTrue((cli / ".install-abandoned").is_dir())
        # Interrupt after the rename, before recursive deletion.
        import shutil

        remove = shutil.rmtree

        def interrupt(path):
            if path.name.startswith(".remove-"):
                self.assertFalse(old.exists())
                raise InterruptedError
            remove(path)

        with (
            patch.object(shutil, "rmtree", side_effect=interrupt),
            self.assertRaises(InterruptedError),
        ):
            installation.inventory(True, False)
        self.assertTrue(list(cli.glob(".remove-*")))
        run("prune")
        self.assertEqual(list(cli.iterdir()), [cli / "0.10.1"])

    def fork_distribution(self):
        source, git = self.distribution()
        git("commit", "--allow-empty", "-qm", "Release")
        git("tag", "v0.10.2")
        self.enterContext(patch.dict(
            os.environ, GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0=f"url.{source.as_uri()}.insteadOf",
            GIT_CONFIG_VALUE_0="https://github.com/airstack/pr-skills.git", CODEX_THREAD_ID="fork-wait"))
        return source, git

    def test_fork_cycle(self):
        source, git = self.fork_distribution()
        install = source / "scripts/install.sh"
        other = self.root / "other"
        (repo(other) / "project.jsonc").write_text('{"id":"other"}')
        for root in (self.checkout, other):
            subprocess.check_output([install, root, "v0.10.2"])
        self.aos("project", "init", "--alias", "dev").check_returncode()
        linked = self.root / "linked"
        for args in (["add", "."], ["commit", "-qm", "Install"],
                     ["worktree", "add", "-q", "--detach", linked]):
            subprocess.run(["git", *args], cwd=self.checkout, check=True)
        clone = self.checkout / ".aos/cli"
        cli = config.home() / "cli"
        selection = cli / "selected-0.10"

        def run(*args):
            result = self.aos(*args, cwd=linked)
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            for cwd in (self.checkout, linked):
                self.assertFalse(subprocess.check_output(["git", "status", "--porcelain"], cwd=cwd))
            self.assertEqual(subprocess.check_output([other / ".aos/aos", "--version"], cwd=other,
                                                     text=True).strip(), "aos v" + selection.read_text().strip())
            return result.stdout

        self.assertIn("blocking AOS bug", run("read", "aos:fork.md"))
        run("seat", "start", "owner")
        with subprocess.Popen([self.checkout / ".aos/aos", "inbox", "--wait", "--timeout", "90"],
                              cwd=linked, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as wait:
            try:
                self.assertIn("AGENTS.md", run("setup", "fork"))
                self.assertIn("aos-fix", run("setup", "fork"))
                for i in (1, 2):
                    (clone / "fix").write_text(str(i))
                    subprocess.run(["git", "add", "fix"], cwd=clone, check=True)
                    subprocess.run(["git", "commit", "-qm", f"Fix {i}"], cwd=clone, check=True)
                    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=clone, text=True).strip()
                    version = f"0.10.2-fork.{head[:12]}"
                    run("setup", "fork", "apply", "--dry-run")
                    self.assertFalse((cli / version).exists())
                    self.assertIn(version, run("setup", "fork", "apply"))
                    self.assertIn(version, run("--version"))
                    self.assertEqual(selection.read_text(), "0.10.2\n")
                    self.assertIn(version, run("config"))
                    self.assertIn(version, run("setup", "list"))
                    doctor = json.loads(self.aos("doctor", "--json", cwd=linked).stdout)["result"]["launcher"]
                    self.assertEqual((doctor["shim"], doctor["local_commits"]), (version, i))
                    run("setup", "prune")
                    self.assertTrue((cli / version).exists())
                    if i == 1:
                        first = cli / version
                self.assertFalse(first.exists())
                # A newer release has the first fix. The clone has an unapplied commit.
                git("fetch", "-q", str(clone), "HEAD")
                git("merge", "--ff-only", "-q", "FETCH_HEAD~1")
                subprocess.run(["git", "commit", "--allow-empty", "-qm", "Unapplied"], cwd=clone, check=True)
                git("commit", "--allow-empty", "-qm", "Next patch")
                git("tag", "v0.10.3")
                run("setup", "install", "v0.10.3")
                subprocess.check_output([install, linked, "v0.10.2"])
                self.assertIn(version, run("--version"))
                update = run("setup", "update", "v0.10.3")
                self.assertNotIn("Fix 1", update)
                self.assertNotIn("Unapplied", update)
                for phrase in ("Fix 2", "rebase", "fork drop"):
                    self.assertIn(phrase, update)
                self.assertEqual(selection.read_text(), "0.10.2\n")
                self.aos("setup", "update", "v0.10.3", cwd=other, launcher=other / ".aos/aos").check_returncode()
                self.assertIn(version, run("--version"))
                run("setup", "fork", "drop")
                self.assertIn("v0.10.3", run("--version"))
                self.assertTrue((clone / "fix").exists())
                run("setup", "prune")
                self.assertFalse((cli / version).exists())
                self.assertIsNone(wait.poll())
                self.assertTrue((cli / "0.10.2").exists())
                self.assertIn(cli / "0.10.2/.aos-release",
                              [fd.resolve() for fd in Path(f"/proc/{wait.pid}/fd").iterdir()])
                self.assertFalse((linked / ".aos/aos").exists())
            finally:
                wait.terminate()
                wait.communicate(timeout=10)

    def test_fork_init_and_drop_without_selection(self):
        from aos.host import installation

        source, git = self.fork_distribution()
        git("commit", "--allow-empty", "-qm", "New patch")
        git("tag", "v0.10.3")
        subprocess.check_output([source / "scripts/install.sh", self.checkout, "v0.10.2"])
        self.aos("project", "init", "--alias", "dev").check_returncode()
        self.aos("setup", "fork", "--from", "0.10.3").check_returncode()
        self.assertIn("0 local commits", self.aos("setup", "fork", "apply").stdout)
        fork = installation.shim_version(self.checkout)
        project = self.cfg / "project.jsonc"
        selection = installation.selection("0.10")
        with self.assertRaises(ValueError):
            installation.select("0.10", fork)
        with self.assertRaises(ValueError):
            installation.set_pin(project, fork)
        selection.write_text(fork + "\n")
        with self.assertRaises(ValueError):
            installation.selected("0.10")
        selection.unlink()
        self.assertFalse((config.home() / "cli/0.10.3").exists())
        (self.checkout / ".git/aos-fork.json").unlink()
        again = self.aos("setup", "fork", "apply")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("0.10.2/aos setup fork drop", again.stdout)
        self.aos("project", "init").check_returncode()
        self.assertEqual(installation.selected("0.10"), "0.10.3")
        self.assertEqual(installation.shim_version(self.checkout), fork)
        project.write_text('{"id":"p7"}')
        self.aos("project", "init", "--exact").check_returncode()
        self.assertEqual(config.load(project)["aos"], "0.10.3")

        selection.unlink()
        machine = config.home() / "cli" / fork / "aos"
        for series in ("0.10", "0.11"):
            installation.set_pin(project, series)
            result = self.aos("setup", "fork", "drop", launcher=machine)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(f"No release selected for {series}", result.stdout)
            self.assertIn(f"v{series}.", result.stdout)
            self.assertEqual(installation.shim_version(self.checkout), series)
            self.assertIn(f"v{series}.", self.aos("--version").stderr)

    def test_fork_release_base_and_lost_clone(self):
        source, git = self.fork_distribution()
        git("commit", "--allow-empty", "-qm", "New series")
        git("tag", "v0.11.0")
        subprocess.check_output([source / "scripts/install.sh", self.checkout, "v0.10.2"])
        self.aos("project", "init", "--alias", "dev").check_returncode()
        for tag in ("0.10.0", "0.11.0"):
            self.aos("setup", "fork", tag, "--from", tag).check_returncode()
            failed = self.aos("setup", "fork", "apply")
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("series", failed.stderr)
            self.assertEqual(self.aos("--version").stdout, "aos v0.10.2\n")
        clone = self.checkout / "fix"
        self.aos("setup", "fork", "fix").check_returncode()
        schema = clone / "aos/core/schema.sql"
        content = schema.read_text()
        schema.write_text(content + "\nCREATE TABLE added (id INTEGER);\n")
        subprocess.run(["git", "commit", "-qam", "Change schema"], cwd=clone, check=True)
        self.assertIn("schema.sql", self.aos("setup", "fork", "apply").stderr)
        schema.write_text(content)
        subprocess.run(["git", "commit", "-qam", "Restore schema"], cwd=clone, check=True)
        for tag in ("v0-mytest", "v0.10.4-local"):
            subprocess.run(["git", "tag", tag], cwd=clone, check=True)
        applied = self.aos("setup", "fork", "apply")
        self.assertIn(f"from {clone} · 2 local commits", applied.stdout)
        self.assertIn("0.10.2-fork.", applied.stdout)
        self.assertIn("Restore schema", self.aos("setup", "update", "v0.10.2").stdout)
        record = self.checkout / ".git/aos-fork.json"
        for item in (record, clone):
            moved = item.rename(self.root / "moved")
            doctor = json.loads(self.aos("doctor", "--json").stdout)["result"]
            self.assertEqual(doctor["launcher"]["local_commits"], "unknown")
            self.assertNotIn("Invalid checkout launcher", str(doctor["problems"]))
            error = self.aos("setup", "update").stderr
            self.assertIn("fork drop", error)
            self.assertNotIn("Errno", error)
            moved.rename(item)
        version = self.aos("--version").stdout.strip().split(" v")[1]
        (config.home() / "cli" / version).rename(self.root / "missing")
        error = self.aos("--version").stderr
        self.assertIn("0.10.2/aos", error)
        self.assertIn("setup fork drop", error)
        self.assertNotIn("setup install", error)

    def test_fork_check_leaves_due_sync_alone(self):
        import sqlite3
        from contextlib import closing
        from aos.core import sync

        source, _ = self.fork_distribution()
        subprocess.check_output([source / "scripts/install.sh", self.checkout, "v0.10.2"])
        self.aos("project", "init", "--alias", "dev").check_returncode()
        self.aos("setup", "fork").check_returncode()
        clone = self.checkout / ".aos/cli"
        entry = clone / "aos/entry.py"
        entry.write_text("""import sys
def record(event, args):
    if event == "subprocess.Popen" and any(str(arg).startswith("aos.") for arg in args[1]):
        open("worker-started", "w").close()
sys.addaudithook(record)
""" + entry.read_text())
        subprocess.run(["git", "commit", "-qam", "Record background launches"], cwd=clone, check=True)
        (self.cfg / "runtime.local.jsonc").write_text('{"log":{"level":"debug"}}')
        state = config.home() / "projects/p7/state"
        with closing(sqlite3.connect(state / "state.sqlite")) as db:
            db.execute("INSERT INTO outbox(id,kind,status,due) VALUES('due','chat.post','pending',0)")
            db.commit()
            self.assertIsNotNone(sync.next_item(db))
            result = self.aos("setup", "fork", "apply")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((state / "sync.start").exists())
            self.assertFalse((self.checkout / "worker-started").exists())
        (self.checkout / ".git/aos-fork.json").unlink()
        (config.home() / "cli/selected-0.10").unlink()
        again = self.aos("setup", "fork", "apply")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("0.10.2/aos setup fork drop", again.stdout)

    def test_fork_apply_from_source_without_recovery(self):
        (self.cfg / "project.jsonc").write_text('{"id":"p7","aos":"0.10"}')
        result = self.aos("setup", "fork", "apply", launcher=LAUNCHER)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("installed release launcher", result.stderr)
        self.assertNotIn("Traceback", result.stderr)

    def test_fork_start_timeout(self):
        from aos.host.fork import check_start

        failed = subprocess.CompletedProcess([], 2, stdout="", stderr='error: Bad state [CONFIG]\naos doctor\n{"code": "CONFIG"}\n')
        with patch.object(subprocess, "run", return_value=failed):
            with self.assertRaisesRegex(ValueError, r"failed\. error: Bad state \[CONFIG\]\. Fix the clone"):
                check_start(self.root, "0.10.3", self.checkout)

        with patch.object(subprocess, "run", side_effect=[
            subprocess.CompletedProcess([], 0, stdout="aos v0.10.3"),
            subprocess.TimeoutExpired(["seat", "list"], 15),
        ]):
            with self.assertRaisesRegex(ValueError, "aos seat list did not finish in 15 seconds.*setup fork apply"):
                check_start(self.root, "0.10.3", self.checkout)

    def test_fork_start_and_recovery(self):
        import shlex

        source, git = self.fork_distribution()
        install = source / "scripts/install.sh"
        subprocess.check_output([install, self.checkout, "v0.10.2"])
        self.aos("project", "init", "--alias", "dev").check_returncode()
        clone = self.root / "existing clone"
        subprocess.run(["git", "clone", "-q", source, clone], check=True)
        self.assertIn("aos read aos:fork.md", self.aos("setup", "fork", str(clone)).stdout)
        entry = clone / "aos/entry.py"
        original = entry.read_text()
        launcher = self.checkout / ".aos/aos"
        before = launcher.read_bytes()
        for change, message in [("if :\n", "aos/entry.py:2"),
                                ("\0", "aos/entry.py: source code string cannot contain null bytes"),
                                ("if 'seat' in sys.argv: raise RuntimeError('cannot list seats')\n", "cannot list seats. Fix")]:
            entry.write_text("import sys\n" + change + original)
            subprocess.run(["git", "commit", "-qam", "Broken patch"], cwd=clone, check=True)
            result = self.aos("setup", "fork", "apply")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(message, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertIn("launcher did not change", result.stderr)
            self.assertEqual(launcher.read_bytes(), before)

        entry.write_text("import os, sys\nif os.getenv('BREAK_FORK'): sys.exit(1)\n" + original)
        subprocess.run(["git", "commit", "-qam", "Fix startup"], cwd=clone, check=True)
        applied = self.aos("setup", "fork", "apply")
        self.assertEqual(applied.returncode, 0, applied.stderr)
        recovery = shlex.split(applied.stdout.split("To restore the pin, run ")[1])
        self.assertEqual(recovery, [str(config.home() / "cli/0.10.2/aos"), "setup", "fork", "drop"])
        git("fetch", "-q", str(clone), "HEAD")
        git("merge", "-q", "--ff-only", "FETCH_HEAD")
        git("tag", "v0.10.3")
        update = self.aos("setup", "update", "v0.10.3").stdout
        self.assertIn("contains all local commits", update)
        self.assertNotIn("rebase", update)
        self.assertIn("stays active", self.aos("project", "init").stdout)
        self.assertIn("stays active", subprocess.check_output([install, self.checkout, "v0.10.3"], text=True))
        self.aos("setup", "prune").check_returncode()
        with patch.dict(os.environ, BREAK_FORK="1"):
            self.assertNotEqual(self.aos("--version").returncode, 0)
            subprocess.check_output(recovery, cwd=self.checkout)
        self.assertEqual(self.aos("--version").stdout, "aos v0.10.3\n")

    def test_fork_exact_and_errors(self):
        source, git = self.fork_distribution()
        self.install(source, self.checkout, "v0.10.2")
        self.aos("project", "init", "--alias", "dev").check_returncode()
        clone = self.checkout / "my [fix]"
        self.aos("setup", "fork", clone.name, "--from", "0.10.2").check_returncode()
        store = clone / "aos/core/store.py"
        original = store.read_text()
        store.write_text(re.sub(r"SCHEMA = \d+", "SCHEMA = 999", original))
        (clone / "extra").touch()
        dirty = self.aos("setup", "fork", "apply")
        self.assertNotEqual(dirty.returncode, 0)
        for name in ("extra", "store.py"):
            self.assertIn(name, dirty.stderr)
        subprocess.run(["git", "add", "."], cwd=clone, check=True)
        subprocess.run(["git", "commit", "-qm", "Change schema"], cwd=clone, check=True)
        self.assertIn("schema", self.aos("setup", "fork", "apply").stderr)
        store.write_text(original)
        subprocess.run(["git", "commit", "-qam", "Restore schema"], cwd=clone, check=True)
        self.aos("setup", "fork", "apply").check_returncode()
        self.assertIn("-fork.", self.aos("--version").stdout)
        self.assertIn("fork drop", self.aos("setup", "update", "v0.10.0").stdout)
        self.assertIn("-fork.", self.aos("--version").stdout)
        self.aos("setup", "fork", "drop").check_returncode()
        self.assertEqual(self.aos("--version").stdout, "aos v0.10.2\n")
        self.assertFalse((config.home() / "cli/selected-0.10").exists())

    def test_series_selection_and_exact_checkout(self):
        from aos.host import installation

        source, git = self.distribution()
        git("tag", "v0.10.1")
        git("tag", "v0.10.10")
        install = source / "scripts/install.sh"
        launcher = self.checkout / ".aos/aos"
        project = self.cfg / "project.jsonc"
        exact = self.root / "exact"
        repo(exact)
        self.install(source, exact)
        other = self.root / "other"
        directory = repo(other)
        (directory / "project.jsonc").write_text('{"id":"other"}')
        for checkout in (self.checkout, other):
            subprocess.check_output([install, checkout, "v0.10.1"])
        self.assertEqual(config.load(project)["aos"], "0.10")
        self.assertEqual(installation.shim_version(self.checkout), "0.10")
        self.aos("project", "init", "--alias", "dev").check_returncode()
        worktree = self.root / "linked"
        for args in (["add", "."], ["commit", "-qm", "Install"],
                     ["worktree", "add", "-q", "--detach", worktree]):
            subprocess.run(["git", *args], cwd=self.checkout, check=True)
        before = {p: p.stat().st_mtime_ns for p in (project, launcher)}
        gh = self.root / "gh"
        gh.write_text('#!/bin/sh\ntest "$1 $2" = "api --paginate" || exit 1\n'
                      'printf "%s\\n" v0.11.0 v0.10.12-rc.1 v0.10.9 v0.10.10\n')
        gh.chmod(0o755)
        with patch.dict(os.environ, PATH=f"{self.root}:{os.environ['PATH']}",
                        GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0=f"url.{source.as_uri()}.insteadOf",
                        GIT_CONFIG_VALUE_0="https://github.com/airstack/pr-skills.git"):
            for flags in (["--dry-run"], []):
                result = json.loads(subprocess.check_output(
                    [launcher, "setup", "update", "--json", *flags], cwd=worktree))
                self.assertEqual(result["warnings"], [])
                self.assertEqual(result["result"]["projects"], ["other", "p7"])
                self.assertEqual(result["result"]["checkout"], str(self.checkout))
                self.assertEqual(installation.selected("0.10"), "0.10.1" if flags else "0.10.10")
        for checkout, version in ((self.checkout, "0.10.10"), (other, "0.10.10"), (exact, "0.10.0")):
            self.assertEqual(subprocess.check_output([".aos/aos", "--version"], cwd=checkout,
                                                     text=True), f"aos v{version}\n")
        self.assertNotEqual(self.aos("setup", "update", "v0.11.0").returncode, 0)
        self.assertEqual(installation.selected("0.10"), "0.10.10")
        preview = self.aos("setup", "update", "v0.10.1", "--dry-run")
        self.assertIn("0.10.10 → 0.10.1 (downgrade)", preview.stdout)
        message = subprocess.check_output([install, other, "v0.10.1"], text=True)
        self.assertIn("0.10.10 → 0.10.1 (downgrade)", message)
        self.assertIn("other, p7", message)
        self.aos("setup", "update", "v0.10.10").check_returncode()
        self.aos("setup", "update", "v0.10.1").check_returncode()
        self.assertEqual(installation.selected("0.10"), "0.10.1")
        self.assertTrue((config.home() / "cli/0.10.10/aos").exists())
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in before})
        subprocess.run(["git", "diff", "--exit-code", "HEAD"], cwd=self.checkout, check=True)
        self.aos("setup", "skills", "update").check_returncode()
        self.assertEqual(config.load(self.checkout / ".agents/skills/.aos-skills")["version"], "0.10.1")

    def test_series_migration_selection_safety_and_prune(self):
        from aos.host import installation

        source, git = self.distribution()
        git("tag", "v0.10.1")
        self.install(source, self.checkout)
        install = source / "scripts/install.sh"
        subprocess.check_output([install, self.checkout, "v0.10.1", "--series"])
        path = installation.selection("0.10")
        self.assertEqual(path.read_text(), "0.10.1\n")
        with patch.object(os, "replace", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            installation.select("0.10", "0.10.1")
        for bad in ("0.11.0", "0.10.99", "0.10.0"):
            with self.assertRaises(ValueError):
                installation.select("0.10", bad)
        for args in (["project", "init", "--exact"],
                     ["setup", "update", "v0.10.0"], ["setup", "update", "--dry-run", "v0.10.0"]):
            error = self.aos(*args)
            self.assertNotEqual(error.returncode, 0)
            self.assertIn("install.sh", error.stderr)
            self.assertIn("--exact", error.stderr)
        with patch.object(subprocess, "check_output", return_value="v0.10.0\nv0.11.0\n"):
            with self.assertRaisesRegex(ValueError, "v0.10.0 --exact"):
                installation.target(None, "0.10")
        rejected = subprocess.run([install, self.checkout, "v0.10.0"], capture_output=True, text=True)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertIn("v0.10.0 --exact", rejected.stderr)
        self.assertEqual(path.read_text(), "0.10.1\n")
        path.unlink()
        command = f"scripts/install.sh {self.checkout} v0.10.1"
        self.assertIn(command, self.aos("--version").stderr)
        abandoned = path.parent / ".install-abandoned"
        abandoned.touch()
        machine = path.parent / "0.10.1/aos"
        for value in ("", "0.11.0\n", "0.10.99\n", "0.10.0\n", "0.10.1\nextra", "unknown\n"):
            path.write_text(value)
            self.assertIn(command, self.aos("--version").stderr)
            for action in ("list", "prune"):
                result = json.loads(self.aos("setup", action, "--json", launcher=machine).stdout)
                self.assertIn("Invalid AOS selection", result["warnings"][0])
                self.assertFalse(any(row["remove"] for row in result["result"]["versions"]))
                self.assertTrue(abandoned.exists())
            installation.select("0.10", "0.10.1")
            self.assertEqual(installation.selected("0.10"), "0.10.1")
        path.unlink()
        project = self.cfg / "project.jsonc"
        before = project.read_bytes()
        path.symlink_to(project)
        result = json.loads(self.aos("setup", "update", "v0.10.1", "--json", launcher=machine).stdout)
        self.assertIsNone(result["result"]["previous"])
        self.assertFalse(path.is_symlink())
        self.assertEqual(project.read_bytes(), before)
        with patch.object(Path, "read_bytes", side_effect=PermissionError):
            self.assertIsNone(installation.previous("0.10"))
            installation.select("0.10", "0.10.1")
        path.write_text("0.10.99\n")
        subprocess.check_output([install, self.checkout, "v0.10.1"])
        self.aos("setup", "prune", "--dry-run").check_returncode()
        self.assertTrue(abandoned.exists())
        self.install(source, self.checkout)
        self.assertEqual(installation.shim_version(self.checkout), "0.10.0")
        self.aos("setup", "prune").check_returncode()
        self.assertFalse(abandoned.exists())
        self.assertEqual(installation.selected("0.10"), "0.10.1")

    def test_series_switch_keeps_lazy_imports_and_running_release(self):
        source, git = self.distribution()
        entry = source / "aos/entry.py"
        entry.write_text(entry.read_text().replace("    release_fds()", """    release_fds()
    if sys.argv[1:] == ["probe"]:
        input("ready")
        from aos.probe import value
        print(value)
        sys.exit(0)"""))
        for patch_number in (1, 2):
            (source / "aos/probe.py").write_text(f"value = {patch_number}\n")
            git("add", "aos")
            git("commit", "-qm", "Probe")
            git("tag", f"v0.10.{patch_number}")
        install = source / "scripts/install.sh"
        subprocess.check_output([install, self.checkout, "v0.10.1"])
        with subprocess.Popen([".aos/aos", "probe"], cwd=self.checkout, text=True,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE) as process:
            try:
                self.assertEqual(process.stdout.read(5), "ready")
                subprocess.check_output([install, self.checkout, "v0.10.2"])
                self.aos("setup", "prune").check_returncode()
                self.assertTrue((config.home() / "cli/0.10.1").is_dir())
                self.assertEqual(process.communicate("\n", timeout=10)[0], "1\n")
            finally:
                if process.poll() is None:
                    process.kill()
        self.aos("setup", "prune").check_returncode()
        self.assertFalse((config.home() / "cli/0.10.1").exists())

    def test_pin_compatibility(self):
        from aos.host.pin import compatibility

        for a, b, verdict in (
            ("0.10.0", "0.10.0", "equal"),
            ("0.10.0", "0.10.1", "compatible"),
            ("0.10.0-rc.2", "0.10.0", "compatible"),
            ("0.10.1", "0.11.0", "incompatible"),
            ("0.10.1", "1.10.1", "incompatible"),
            ("1.0.0", "1.9.2-beta.1", "compatible"),
            ("1.0.0", "2.0.0", "incompatible"),
        ):
            with self.subTest(a=a, b=b):
                self.assertEqual(compatibility(a, b), verdict)
                self.assertEqual(compatibility(b, a), verdict)

    def test_pulled_pin_warns_until_explicit_update(self):
        source, git = self.distribution()
        git("tag", "v0.10.1")
        self.install(source, self.checkout)
        self.aos("project", "init", "--alias", "dev").check_returncode()
        path = self.cfg / "project.jsonc"
        settings = config.load(path) | {"aos": "0.10.1"}
        path.write_text(json.dumps(settings))
        warning = "pin 0.10.1 · running 0.10.0 · aos setup update 0.10.1"
        plain = self.aos("config")
        plain.check_returncode()
        self.assertIn(warning, plain.stderr)
        success = self.aos("config", "--json")
        self.assertIn(warning, json.loads(success.stdout)["warnings"])
        failed = self.aos("unknown-command", "--json")
        self.assertIn(warning, json.loads(failed.stderr)["warnings"])

        path.write_text(json.dumps({"future": True} | settings))
        failed = self.aos("config", "--json")
        error = json.loads(failed.stderr)
        self.assertIn(warning, error["warnings"])
        self.assertIn("Unknown project key", error["message"])
        self.assertIn(warning, self.aos("config").stderr)
        path.write_text('{"future":true,"aos":"0.11.0"}')
        error = json.loads(self.aos("config", "--json").stderr)
        self.assertEqual(
            error["message"],
            "pin 0.11.0 · running 0.10.0 · incompatible · aos setup update 0.11.0",
        )
        self.assertEqual(error["next"], "aos setup update 0.11.0")
        self.assertEqual(self.aos("--version").stdout, "aos v0.10.0\n")
        path.write_text(json.dumps(settings))
        with patch.dict(
            os.environ,
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0=f"url.{source.as_uri()}.insteadOf",
            GIT_CONFIG_VALUE_0="https://github.com/airstack/pr-skills.git",
        ):
            self.aos("setup", "update", "0.10.1").check_returncode()
        self.assertEqual(self.aos("--version").stdout, "aos v0.10.1\n")
        self.assertEqual(self.aos("config").stderr, "")

    def test_prune_protects_pin_and_exact_launcher(self):
        from aos.host import installation

        other = self.two_versions()
        self.aos("project", "init", "--alias", "dev").check_returncode()
        installation.set_pin(self.cfg / "project.jsonc", "0.10.1")
        old = config.home() / "cli/0.10.0"

        def prune():
            result = self.aos("setup", "prune", "--json", cwd=other, launcher=other / ".aos/aos")
            result.check_returncode()
            return json.loads(result.stdout)

        self.assertIn("running 0.10.0", self.aos("config").stderr)
        self.assertEqual(prune()["warnings"], [])
        self.assertTrue(old.exists())
        launcher = self.checkout / ".aos/aos"
        # A launcher from a release with other wording still protects its version.
        launcher.write_bytes(launcher.read_bytes().replace(b"unavailable", b"missing"))
        self.assertEqual(prune()["warnings"], [])
        self.assertTrue(old.exists())
        launcher.write_text("#!/bin/sh\nexec aos \"$@\"\n")
        result = prune()
        self.assertIn("Unrecognized launcher", result["warnings"][0])
        self.assertIn("p7", result["result"]["versions"][1]["projects"])
        self.assertFalse(old.exists())

    def two_versions(self):
        """Install 0.10.0 here and 0.10.1 for a second checkout."""
        source, git = self.distribution()
        git("tag", "v0.10.1")
        self.install(source, self.checkout)
        other = self.root / "other"
        subprocess.run(["git", "init", "-q", other], check=True)
        self.install(source, other, "v0.10.1")
        return other

    def aos(self, *args, launcher=None, cwd=None, **kwargs):
        return subprocess.run(
            [launcher or self.checkout / ".aos/aos", *args],
            cwd=cwd or self.checkout,
            capture_output=True,
            text=True,
            timeout=60,
            **kwargs,
        )

    def test_installed_commands_need_a_valid_pin(self):
        source, git = self.distribution()
        git("tag", "v0.10.1")
        self.install(source, self.checkout, "v0.10.1")
        self.aos("project", "init", "--alias", "dev").check_returncode()
        path = self.cfg / "project.jsonc"
        settings = config.load(path)
        for value, message, commands in (
            (None, "Missing aos pin", [("config", "--json")]),
            (123, "Invalid aos pin", [("config", "--json"), ("project", "init")]),
        ):
            path.write_text(json.dumps({k: v for k, v in settings.items() if k != "aos"}
                                       | ({} if value is None else {"aos": value})))
            for args in commands:
                result = self.aos(*args)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
        # Initialization may create a missing pin.
        path.write_text(json.dumps({k: v for k, v in settings.items() if k != "aos"}))
        self.aos("project", "init").check_returncode()
        self.assertEqual(config.load(path)["aos"], "0.10")

    def test_launcher_and_runtime_agree_on_the_home(self):
        from aos.host import pin

        source, _ = self.distribution()
        self.install(source, self.checkout)
        machine = config.home() / "cli/0.10.0/aos"
        base = {k: v for k, v in os.environ.items() if k not in ("HOME", "AIRSTACK_AOS_HOME")}
        for env, message in (
            ({}, "Set AIRSTACK_AOS_HOME or HOME to an absolute path."),
            ({"AIRSTACK_AOS_HOME": "relative"}, "AOS home relative is not absolute."),
            ({"AIRSTACK_AOS_HOME": "", "HOME": "relative"}, "AOS home relative/.airstack/aos is not absolute."),
        ):
            for launcher in (self.checkout / ".aos/aos", machine):
                result = self.aos("config", launcher=launcher, env=base | env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
            with patch.dict(os.environ, env, clear=True), self.assertRaises(ValueError):
                pin.home()
        # An empty override counts as unset in both.
        user = self.root / "user"
        (user / ".airstack").mkdir(parents=True)
        (user / ".airstack/aos").symlink_to(config.home())
        env = base | {"AIRSTACK_AOS_HOME": "", "HOME": str(user)}
        self.assertEqual(self.aos("--version", env=env).stdout, "aos v0.10.0\n")
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(pin.home(), user / ".airstack/aos")

    def test_bootstrap_pin_and_broken_checkout(self):
        source, git = self.distribution()
        git("tag", "v0.10.1")
        self.install(source, self.checkout)
        launcher = self.checkout / ".aos/aos"
        subprocess.check_output(
            [launcher, "project", "init", "--alias", "dev"], cwd=self.checkout
        )
        with self.assertRaises(subprocess.CalledProcessError) as conflict:
            self.install(source, self.checkout, "v0.10.1")
        self.assertIn("Different project pin", conflict.exception.stderr)
        self.assertFalse((config.home() / "cli/0.10.1").exists())
        other = self.root / "unregistered"
        subprocess.run(["git", "init", "-q", other], check=True)
        self.install(source, other, "v0.10.1")
        machine = config.home() / "cli/0.10.0/aos"
        for text in ("invalid", "{}", '{"aos":"latest"}', None):
            path = self.cfg / "project.jsonc"
            if text:
                path.write_text(text)
            else:
                path.unlink()
            for action in ("list", "prune"):
                result = json.loads(
                    subprocess.check_output([machine, "setup", action, "--json"])
                )
                self.assertIn(str(self.checkout), result["warnings"][0])
                self.assertEqual(
                    result["result"]["versions"][1]["projects"], [str(other)]
                )
                self.assertTrue((config.home() / "cli/0.10.1").is_dir())
        result = subprocess.run(
            [machine, "setup", "update", "0.10.0", "--json"],
            cwd=self.checkout,
            capture_output=True,
            check=False,
        )
        error = json.loads(result.stderr)
        self.assertIn("No AOS project", error["message"])
        self.assertEqual(error["next"], "aos setup --help")

    def test_moved_tag_does_not_change_installation(self):
        source, git = self.distribution()
        self.install(source, self.checkout)
        launcher = self.checkout / ".aos/aos"
        commit = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=source, text=True
        ).strip()
        marker = config.home() / "cli/0.10.0/.aos-release"
        self.assertEqual(marker.read_text().splitlines(), ["v0.10.0", commit])
        self.assertIn(
            commit, subprocess.check_output([launcher, "setup", "list"], text=True)
        )
        git("commit", "--allow-empty", "-qm", "Moved")
        git("tag", "-f", "v0.10.0")
        with self.assertRaises(subprocess.CalledProcessError) as moved:
            self.install(source, self.checkout)
        self.assertIn("moved from", moved.exception.stderr)
        with patch.dict(
            os.environ,
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0=f"url.{source.as_uri()}.insteadOf",
            GIT_CONFIG_VALUE_0="https://github.com/airstack/pr-skills.git",
        ):
            result = subprocess.run(
                [launcher, "setup", "install", "v0.10.0", "--json"],
                capture_output=True,
                check=False,
            )
        self.assertIn("moved from", json.loads(result.stderr)["message"])
        self.assertEqual(marker.read_text().splitlines(), ["v0.10.0", commit])

    def test_shared_installs_pins_and_prune(self):
        source, git = self.distribution()
        git("tag", "v0.10.1")
        git("tag", "v0.10.2")
        other = self.root / "second"
        subprocess.run(["git", "init", "-q", other], check=True)
        self.install(source, self.checkout)
        self.install(source, other, "v0.10.1")
        cli = config.home() / "cli"

        def run(*args, cwd=self.checkout, launcher=".aos/aos"):
            return subprocess.check_output([launcher, *args], text=True, cwd=cwd)

        run("project", "init", "--alias", "dev")
        run("project", "init", "--id", "other", cwd=other)
        self.assertEqual(run("--version"), "aos v0.10.0\n")
        self.assertEqual(run("--version", cwd=other), "aos v0.10.1\n")
        self.assertIn("0.10.0 · p7", run("setup", "list"))
        self.assertIn("0.10.1 · other", run("setup", "list"))
        path = self.cfg / "project.jsonc"
        text = '{/* "aos": "ignore" */"id":"p7","labels":{"aos":"lane:x"}, "aos": /*pin*/ "0.10.0"}'
        path.write_text(text)
        preview = json.loads(run("setup", "update", "v0.10.1", "--dry-run", "--json"))
        self.assertTrue(preview["result"]["preview"])
        self.assertEqual(path.read_text(), text)
        result = json.loads(run("setup", "update", "0.10.1", "--json"))
        self.assertEqual(
            result["warnings"],
            [],
        )
        defaults = {"docs": config.DOCS, "docAliases": STARTERS}
        text = text.replace("{", json.dumps(defaults)[:-1] + ", ", 1)
        self.assertEqual(path.read_text(), text.replace("0.10.0", "0.10.1"))
        self.assertEqual(run("--version"), "aos v0.10.1\n")
        self.assertIn("0.10.1 · other, p7", run("setup", "list"))
        with patch.dict(
            os.environ,
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0=f"url.{source.as_uri()}.insteadOf",
            GIT_CONFIG_VALUE_0="https://github.com/airstack/pr-skills.git",
        ):
            preview = json.loads(
                run("setup", "install", "0.10.2", "--dry-run", "--json")
            )
            self.assertTrue(preview["result"]["install"])
            self.assertFalse((cli / "0.10.2").exists())
            run(
                "setup",
                "install",
                "v0.10.2",
                cwd=self.root,
                launcher=cli / "0.10.1/aos",
            )
        self.assertEqual(path.read_text(), text.replace("0.10.0", "0.10.1"))
        # The running 0.10.0 is unpinned. The two projects still pin 0.10.1.
        old = cli / "0.10.0/aos"
        self.assertIn(
            "0.10.2 · unpinned · would remove",
            run("setup", "prune", "--dry-run", launcher=old),
        )
        self.assertTrue((cli / "0.10.2").exists())
        run("setup", "prune", launcher=old, cwd=self.root)
        self.assertEqual(set(cli.iterdir()), {old.parent, cli / "0.10.1"})

    def test_skill_update_conflicts_and_seat_note(self):
        source, git = self.distribution()
        dest = self.checkout / ".agents/skills"
        names = ("pr-protocol/protocol.md", "pr-owner/SKILL.md")
        for name in names:
            (source / "skills" / name).write_text("New " + name)
        (source / "skills/pr-assistant/SKILL.md").unlink()
        git("commit", "-qam", "Guidance")
        git("tag", "v0.10.1")
        (source / "skills/pr-owner/SKILL.md").write_text("Untagged edit")
        self.install(source, self.checkout)
        other = self.root / "other"
        repo(other)
        self.install(source, other, "v0.10.1")
        (dest / "pr-owner/extra").write_text("local")

        def run(*args, check=True):
            return subprocess.run(
                [".aos/aos", *args],
                cwd=self.checkout,
                check=check,
                capture_output=True,
                text=True,
            )

        run("project", "init", "--alias", "dev")
        run("setup", "update", "v0.10.1")
        note = "skills 0.10.0 · runtime 0.10.1 · aos setup skills update"
        self.assertEqual(
            run("seat", "start", "owner").stderr.splitlines().count(note), 1
        )
        originals = {name: (dest / name).read_text() for name in names}
        for name in names:
            (dest / name).write_text("local edit")
        conflict = run("setup", "skills", "update", "--json", check=False)
        self.assertNotEqual(conflict.returncode, 0)
        for name in names:
            self.assertEqual(name in json.loads(conflict.stderr)["message"], name == names[1])
            self.assertEqual((dest / name).read_text(), "local edit")
            (dest / name).write_text(originals[name])
        retired = dest / "pr-assistant/SKILL.md"
        self.assertTrue(retired.exists())
        moved = self.root / "moved"
        (dest / "pr-owner").rename(moved)
        (dest / "pr-owner").symlink_to(moved)
        self.assertNotEqual(run("setup", "skills", "update", check=False).returncode, 0)
        (dest / "pr-owner").unlink()
        moved.rename(dest / "pr-owner")
        # Simulate interruption after one file was copied, before the manifest.
        (dest / names[0]).write_text("New " + names[0])
        run("setup", "skills", "update", "--dry-run")
        self.assertTrue(retired.exists())
        run("setup", "skills", "update")
        self.assertFalse(retired.exists())
        for name in names:
            self.assertEqual((dest / name).read_text(), "New " + name)
        self.assertEqual((dest / "pr-owner/extra").read_text(), "local")
        self.assertEqual((self.checkout / ".claude/skills").resolve(), dest)
        self.assertEqual(config.load(dest / ".aos-skills")["version"], "0.10.1")
        self.assertNotIn(note, run("seat", "start", "owner").stderr)

    def test_old_config_inventory(self):
        import sys

        # Unique AOS_* names in the v0.8.3 and v0.8.5 install references.
        keys = Path("tests/fixtures/v0.8-install-keys.txt").read_text().splitlines()
        (self.cfg / "pr-skills.env").write_text(
            "".join(f'{key}="private-value"\n' for key in keys)
        )
        (self.cfg / "config.json").write_text(
            json.dumps(
                {
                    "roles": {
                        "security-slice": {
                            "need": "all",
                            "requiredReads": ["private-value"],
                            "compaction": {"compactAt": "private-value"},
                        }
                    },
                    "tools": {"build": {"run": "private-value"}},
                }
            )
        )
        local = self.cfg / "config.local.json"
        local.write_text(
            json.dumps(
                {
                    "approvals": [{"quote": "private-value"}],
                    "catalog": {"model.1": {"tier": "private-value"}},
                }
            )
        )

        def check(code):
            result = subprocess.run(
                [sys.executable, "migrations/v0.10.0/inventory.py", self.cfg],
                check=False,
                text=True,
                capture_output=True,
            )
            self.assertNotIn("private-value", result.stdout + result.stderr)
            self.assertEqual(result.returncode, code, result.stdout + result.stderr)
            return result.stdout

        output = check(0)
        custom = self.root / "team.env"
        custom.write_text('AOS_CUSTOM="private-value"\n')
        extra = subprocess.run([sys.executable, "migrations/v0.10.0/inventory.py", self.cfg, custom],
                               text=True, capture_output=True)
        self.assertEqual(extra.returncode, 1)
        self.assertIn('unmapped team.env "AOS_CUSTOM"', extra.stdout)
        for key in keys:
            self.assertIn(f'listed pr-skills.env "{key}"', output)
        self.assertIn("roles.security-slice.compaction.compactAt", output)
        self.assertIn("approvals.quote", output)
        (self.cfg / "pr-skills.local.env").write_text('AOS_NEW="private-value"\n')
        local.write_text('{"roles":{"review-reader":{"new":"private-value"}}}')
        output = check(1)
        self.assertIn('unmapped pr-skills.local.env "AOS_NEW"', output)
        self.assertIn('unmapped config.local.json "roles.review-reader.new"', output)
        local.write_text('{"malformed":private-value}')
        check(2)

    def test_inventory_keeps_multiline_values_private(self):
        import sys

        env = self.cfg / "pr-skills.env"
        value = 'AOS_PRIMARY_LINK_CHECK="cd x\nSECRET=private-value\nghp_fixture=abc ./run"\n'
        for suffix, code in [
            ('# comment\n\nAOS_DIR=".aos"\n', 0),
            ("invalid=private-value\n", 2),
        ]:
            env.write_text(value + suffix)
            result = subprocess.run(
                [sys.executable, "migrations/v0.10.0/inventory.py", self.cfg],
                check=False,
                text=True,
                capture_output=True,
            )
            for fragment in ("SECRET", "private-value", "ghp_fixture", "invalid"):
                self.assertNotIn(fragment, result.stdout + result.stderr)
            self.assertEqual(result.returncode, code)
            if code:
                self.assertEqual(result.stderr.strip(), "unreadable pr-skills.env")
            else:
                self.assertEqual(
                    result.stdout.splitlines(),
                    [
                        'listed pr-skills.env "AOS_DIR"',
                        'listed pr-skills.env "AOS_PRIMARY_LINK_CHECK"',
                    ],
                )

    def test_primary_health_check_runs_before_cleanup(self):
        scripts = self.checkout / "scripts"
        scripts.mkdir()
        command = scripts / "check-primary-links"
        command.write_text("""#!/bin/sh
test "$AOS_PRIMARY" = "$PWD" || exit 2
case "$(readlink -f node_modules)" in
    "$AOS_PRIMARY"/*) exit 0 ;;
    *) printf '1\\nReinstall in primary\\n'; exit 1 ;;
esac
""")
        command.chmod(0o755)
        (self.checkout / ".gitignore").write_text("node_modules\n")
        subprocess.run(["git", "add", "."], check=True, cwd=self.checkout)
        subprocess.run(
            ["git", "commit", "-qm", "Health check"], check=True, cwd=self.checkout
        )
        guide = Path("migrations/v0.10.0/README.md").read_text()
        check = (
            guide.split("Keep its diagnostics visible.")[1]
            .split("```sh")[1]
            .split("```")[0]
        )
        link = self.checkout / "node_modules"
        for target, code in [(self.root, 1), (self.checkout, 0)]:
            (target / "deps").mkdir()
            link.symlink_to(target / "deps")
            self.assertFalse(
                subprocess.check_output(
                    ["git", "status", "--porcelain"], cwd=self.checkout
                )
            )
            result = subprocess.run(
                ["sh", "-ec", check],
                cwd=self.checkout,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, code)
            if code:
                self.assertEqual(result.stdout, b"1\nReinstall in primary\n")
            link.unlink()
