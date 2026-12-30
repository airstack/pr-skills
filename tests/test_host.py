import json
import os
import subprocess
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from aos.core import machines
from aos.host import projects
from aos.host.cli import Host
from aos.plugins.foundation import Fixture
from aos.sdk import Destination

LAUNCHER = Path.cwd() / ".aos/aos"


def slow_hook(call, result):
    import signal

    signal.pause()


def repo(root):
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    path = root / ".aos/config"
    path.mkdir(parents=True)
    (path / "project.jsonc").write_text("""{
        // A board without a repo
        "id":"p7","boards":{"main":{"lanes":["x"]},"second":{}},
        "adapters":{"harness":"local"}
    }""")
    (path / "runtime.jsonc").write_text("""{"roles":{"coordinator":{
        "model":"one","models":["a","b"],"timeout":600,"batch_window":1,"max_timeout":900},
        "review":{"model":"three"}}}""")
    (path / "runtime.local.jsonc").write_text(
        '{"roles":{"coordinator":{"model":"two","models":["c"]}}}'
    )
    return path


def fake_layers(cwd, forge="fake-github"):
    """Inject test doubles after loading a valid checkout."""
    layers = projects.resolve(cwd)
    layers["project"]["adapters"].update(forge=forge, chat="slack", harness="fake")
    return projects.Resolved(layers)


class HostCases(unittest.TestCase):
    def test_series_pin_covers_only_one_minor(self):
        from aos.host import config, pin

        with patch.object(config, "VERSION", "1.10.2"):
            config.check_pin({"aos": "1.10"}, self.fail)
            for value in ("1.11", "1.1", "latest", "1", "v1.10", "1.10.*"):
                with self.subTest(value=value), self.assertRaises(pin.PinError):
                    config.check_pin({"aos": value}, self.fail)
        with self.assertRaises(pin.PinError):
            pin.version("1.10")

    def setUp(self):
        # A detached history writer can still create a file here during cleanup.
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.repo = self.root / "checkout"
        self.path = repo(self.repo)
        self.home = self.root / "home"
        self.enterContext(patch.dict(os.environ, AIRSTACK_AOS_HOME=str(self.home)))

    def test_lazy_command_loading_and_errors(self):
        import sys

        (self.path / "project.jsonc").write_text(json.dumps({
            "id": "p7", "boards": {"main": {"repo": "sample/project", "repo_id": 1}},
            "adapters": {"forge": "github"},
        }))
        projects.register(self.repo, "dev", "name")
        probe = """
import sys
from aos.host.cli import main
assert main(["config", "--json"]) == 0
for module in (
    "aos.adapters.github", "aos.adapters.fake", "aos.host.poll",
    "aos.observe.summary", "aos.integrations.telemetry.transcripts", "aos.integrations.telemetry.export",
    "aos.adapters.harness", "aos.integrations.t3.threads", "aos.integrations.t3.commands",
    "aos.integrations.t3.transport", "aos.integrations.t3.auth", "aos.integrations.t3.health",
    "aos.integrations.t3.settings",
    "aos.core.board", "aos.core.actions", "aos.core.views",
    "urllib.request", "shutil", "multiprocessing",
    "aos.net", "http", "socket", "aos.core.fallback", "aos.integrations.t3.fallback",
    "aos.observe.log", "aos.observe.reader", "aos.core.reports", "aos.core.plans",
    "aos.core.machines", "aos.integrations.t3.transport.remote", "http", "socket",
):
    assert module not in sys.modules, module
sys.exit(main(["--json", "report"]))
"""
        result = subprocess.run(
            [sys.executable, "-P", "-c", probe],
            cwd=self.repo,
            env=dict(os.environ, PYTHONPATH=str(Path.cwd())),
            text=True,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 2, result.stderr)
        config = json.loads(result.stdout)["result"]
        self.assertEqual(config["machine"]["request"], 8.0)
        self.assertEqual(config["machine"]["lease"], 45.0)
        self.assertEqual(config["project"]["adapters"]["tracker"], "github-issues")
        error = json.loads(result.stderr)
        self.assertEqual(error["code"], "USAGE")
        self.assertIn("board:<name>, lane:<name>, pr:<n>, issue:<n>, @<alias>", error["message"])
        self.assertIn("pr:<owner>/<repo>#<n>", error["message"])
        self.assertEqual(error["next"], "aos report board:main")

    def test_config_text_and_prefixes(self):
        (self.path / "runtime.jsonc").write_text(json.dumps({"roles": {
            "owner": {"model": "a\nb", "effort": "low", "options": {"api_key": "hidden", "fast": True}},
            "owner-2": {"model": "other", "references": {"file": "@x", "description": "Read it"}},
        }}))
        (self.path / "runtime.local.jsonc").write_text('{"roles":{"owner":{"effort":"high"}}}')
        projects.register(self.repo, "dev", "name")
        shared, local = (str(self.path / name) for name in ("runtime.jsonc", "runtime.local.jsonc"))

        def run(*args, status=0):
            result = subprocess.run([LAUNCHER, "config", *args], cwd=self.repo, text=True, capture_output=True)
            self.assertEqual(result.returncode, status, result.stderr)
            return result.stderr if status else result.stdout

        full = json.loads(run("--json"))["result"]
        self.assertEqual(json.loads(run("--json", "--verbose"))["result"], full)
        lines = run("--verbose").splitlines()
        shown, source = {}, None
        for line in lines:
            if line.startswith("  "):
                path, value = line[2:].split(" = ", 1)
                shown[path] = json.loads(value), source
            else:
                self.assertNotIn(line, [s for _, s in shown.values()])
                source = line
        for path, source in full["sources"].items():
            if path != "runtime.roles.owner-2.references":
                self.assertEqual(shown[path][1], source, path)
        self.assertEqual(shown["runtime.roles.owner-2.references.file"], ("@x", shared))
        self.assertEqual(shown["project.limits"], ({}, "empty, source not recorded"))

        *compact, last = run().splitlines()
        kept = {line[2:].split(" = ", 1)[0] for line in compact if line.startswith("  ")}
        hidden = shown.keys() - kept
        self.assertEqual({k for k in shown if shown[k][1].startswith("/") or "." not in k
                          or k.startswith("project.visibility.")}, kept)
        self.assertIn('  project.visibility.pr = "public"', compact)
        self.assertEqual(last, f"{len(hidden)} more settings are defaults or empty. Show them: aos config --verbose")
        self.assertIn("machine.poll_seconds = ", run("machine"))
        self.assertEqual(run("machine"), run("machine", "--verbose"))

        self.assertEqual(run("runtime.roles.owner").splitlines(), [
            shared,
            '  runtime.roles.owner.model = "a\\nb"',
            '  runtime.roles.owner.options.api_key = "[redacted]"',
            '  runtime.roles.owner.options.fast = true',
            local,
            '  runtime.roles.owner.effort = "high"',
        ])
        part = json.loads(run("runtime.roles.owner", "project.id", "--json"))["result"]
        self.assertEqual(part, {
            "project": {"id": "p7"},
            "runtime": {"roles": {"owner": full["runtime"]["roles"]["owner"]}},
            "sources": {k: v for k, v in full["sources"].items()
                        if k == "project.id" or k.startswith("runtime.roles.owner.")},
        })
        part = json.loads(run("runtime.roles.owner-2.references.file", "--json"))["result"]
        self.assertEqual(part["sources"], {"runtime.roles.owner-2.references": shared})

        for args, parent in ((["runtime.roles.own"], "runtime.roles"), (["runtime", "runtime.roles.x.y"], "runtime.roles"),
                             (["project.id.x"], "project.id"), (["sources"], "")):
            error = json.loads(run(*args, "--json", status=2))
            self.assertEqual((error["code"], error["next"]), ("USAGE", f"aos config {parent}".strip()))
            self.assertIn(f"Nearest: {parent or 'top level'}", error["message"])
        self.assertIn("(owner, owner-2)", run("runtime.roles.own", status=2))
        self.assertNotIn("hidden", run("runtime.roles.owner.options.api_key.x", status=2))

    def test_config_redacted_objects_and_dotted_keys(self):
        from aos.host import config

        (self.path / "runtime.jsonc").write_text(json.dumps({"telemetry": {"enabled": True}, "roles": {"owner": {
            "options": {"token": {"child": "hidden"}, "secret": {"one": "hidden"}, "password": {},
                        "a": "one", "a.b": "two", "c": {"d": 1}, "c.d": 2},
        }}}))
        (self.path / "runtime.local.jsonc").write_text('{"roles":{"owner":{"options":{"secret":{"two":"hidden"}}}}}')
        projects.register(self.repo, "dev", "name")
        layers = config.printable(projects.resolve(self.repo))
        shared, local = (str(self.path / name) for name in ("runtime.jsonc", "runtime.local.jsonc"))
        base = "runtime.roles.owner.options"

        def shown(prefixes=(), **options):
            found, source = {}, None
            for line in config.text(config.select(layers, prefixes), **options).splitlines():
                self.assertNotIn("hidden", line)
                if line.startswith("  "):
                    found[line[2:].split(" = ")[0]] = source
                else:
                    source = line
            return found

        for found in (shown(), shown(compact=True), shown([base])):
            self.assertEqual(found[base + ".token"], shared)
            self.assertEqual(found[base + ".secret"], f"{shared} + {local}")
        self.assertEqual(shown()[base + ".password"], "empty, source not recorded")
        self.assertEqual(shown()["worktree"], "this checkout")
        self.assertEqual(shown(compact=True)["worktree"], "this checkout")

        def picked(path):
            result = config.select(layers, [path])
            return result["runtime"]["roles"]["owner"]["options"], set(result["sources"])

        self.assertEqual(picked(base + ".a"), ({"a": "one"}, {base + ".a"}))
        self.assertEqual(picked(base + ".a.b"), ({"a.b": "two"}, {base + ".a.b"}))
        self.assertEqual(picked(base + ".c.d"), ({"c": {"d": 1}, "c.d": 2}, {base + ".c.d"}))
        self.assertEqual(picked(base + ".token"), ({"token": "[redacted]"}, {base + ".token.child"}))

    def test_report_default_board(self):
        from aos.core.store import Failure

        projects.register(self.repo, "dev", "name")
        layers = projects.resolve(self.repo)
        layers["project"]["board"] = "second"
        with closing(Host(layers)) as host:
            with self.assertRaises(Failure) as error:
                host.dispatch(["report"])
            self.assertEqual(error.exception.details["next"], "aos report board:second")

    def test_plain_command_import_budgets(self):
        import sys

        (self.path / "project.jsonc").write_text('{"id":"p7","boards":{"main":{}}}')
        projects.register(self.repo, "dev", "name")
        # A running server without machines must not add a module.
        machines.write_server(machines.directory(self.home))
        # Count additions to the isolated interpreter, including dynamic imports.
        probe = """
import sys
sys.path.insert(0, sys.argv[1])
initial = set(sys.modules)
if sys.argv[2] == "hook":
    import aos.host.cli, aos.host.projects, aos.host.config
    from aos.adapters.harness import Harness
    assert Harness(None, "local", "harness", settings={}).current_thread() == ""
else:
    from aos.host.cli import main
    if sys.argv[2:4] in (["seat", "start"], ["inbox"]):
        from aos.core.store import Store
        begin = Store._begin
        writes = []

        def track_begin(self, deadline):
            result = begin(self, deadline)
            locked = set(sys.modules)

            # Store calls timing after commit/rollback, before history delivery.
            def released(*args):
                writes.append(sys.modules.keys() - locked)

            self.timing = released
            return result

        Store._begin = track_begin
        assert main(sys.argv[2:]) == 0
        assert writes and not any(writes), writes
    else:
        assert main(sys.argv[2:]) == 0
loaded = sys.modules.keys() - initial
assert "aos.host.fork" not in loaded
new = {"aos.core.machines", "aos.core.fallback", "aos.integrations.t3.transport.remote", "http"}
if sys.argv[2:4] != ["seat", "start"]:  # This command loaded it before there were other machines.
    new.add("socket")
assert not new & loaded, new & loaded
print(len(loaded), *sorted(loaded))
"""

        def run(command):
            result = subprocess.run(
                [sys.executable, "-I", "-c", probe, str(Path.cwd()), *command.split()],
                cwd=self.repo,
                env={"PATH": os.environ["PATH"], "AIRSTACK_AOS_HOME": str(self.home),
                     "CODEX_THREAD_ID": "director"},
                capture_output=True, text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.splitlines()[-1]

        loaded = run("seat start director")
        self.assertNotIn("aos.docs.expect", loaded)
        self.assertNotIn("aos.docs.steering", loaded)
        for command, budget in (
            ("config", 95),
            ("config runtime.roles.coordinator", 95),
            ("seat list", 103),
            ("inbox", 110),
            ("report board:main", 130),
            ("hook", 52),
        ):
            with self.subTest(command=command):
                modules = run(command)
                self.assertLessEqual(int(modules.split()[0]), budget, modules)

    def test_health_only_checks_constructed_adapters_and_bounds_each(self):
        projects.register(self.repo, "dev", "name")
        with closing(Host(fake_layers(self.repo))) as host:
            self.assertEqual(host.health(), [])
            self.assertEqual(list(host.providers.constructed()), [])
            forge = host.providers["fake-github"]
            chat = host.providers["slack"]
            self.assertEqual(host.health(), [])

            def warnings(name):
                yield name + " one"
                yield name + " two"
                self.fail("read beyond the per-adapter limit")

            forge.health = lambda: warnings("forge")
            chat.health = lambda: warnings("chat")
            self.assertEqual(host.health(), ["forge one", "forge two", "chat one", "chat two"])
            self.assertEqual(list(host.providers.constructed()), [forge, chat])

    def test_forkserver_can_transfer_unloaded_providers(self):
        from multiprocessing.reduction import ForkingPickler

        projects.register(self.repo, "dev", "name")
        layers = fake_layers(self.repo)
        copy = ForkingPickler.loads(ForkingPickler.dumps(layers))
        self.assertEqual(copy.providers["fake-github"].slot, "forge")
        self.assertEqual(copy.providers["fake"].slot, "harness")

    def test_lazy_import_failure_keeps_traceback(self):
        import shutil
        import sys

        projects.register(self.repo, "dev", "name")
        runtime = self.root / "runtime"
        shutil.copytree("aos", runtime / "aos", ignore=shutil.ignore_patterns("__pycache__"))
        (runtime / "aos/core/plans.py").write_text('raise ValueError("corrupt module")')
        result = subprocess.run(
            [sys.executable, "-P", "-m", "aos.entry", "seat", "start", "owner"],
            cwd=self.repo,
            env=dict(os.environ, PYTHONPATH=str(runtime)),
            text=True,
            capture_output=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Traceback", result.stderr)
        self.assertIn("ValueError: corrupt module", result.stderr)
        self.assertNotIn("CONFIG", result.stderr)

    def test_registration(self):
        with self.assertRaisesRegex(ValueError, "not registered"):
            projects.resolve(self.repo)
        self.assertFalse(self.home.exists())
        with self.assertRaises(ValueError):
            projects.register(self.repo, "", "name")
        clone = self.root / "other"
        repo(clone)
        with ThreadPoolExecutor(2) as pool:
            a, b = pool.map(
                lambda cwd: projects.register(cwd, "dev", "name"), (self.repo, clone)
            )
        self.assertEqual(a, b)
        first = projects.resolve(self.repo)
        projects.register(clone, "new", "renamed")
        second = projects.resolve(self.repo)
        for key in ("directory", "database_uuid", "machine_id"):
            self.assertEqual(first[key], second[key])
        self.assertEqual(second["alias"], "new")
        (self.path / "project.jsonc").write_text('{"id":"p8"}')
        with self.assertRaisesRegex(ValueError, "not registered"):
            projects.resolve(self.repo)
        self.assertNotEqual(projects.register(self.repo, "new", "second"), a)

    def test_missing_registered_project_directory(self):
        identity = projects.register(self.repo, "dev", "name")
        root = self.home / "projects/p7"
        moved = self.home / "moved"
        root.rename(moved)
        registry = self.home / "projects.json"
        before = registry.read_bytes()
        for args in (("project", "init"), ("config",)):
            result = subprocess.run(
                [LAUNCHER, *args],
                cwd=self.repo,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 2)
            self.assertIn(
                f"Registered project directory is missing: {root}", result.stderr
            )
            self.assertIn("Restore", result.stderr)
            self.assertIn(f"remove the p7 entry from {registry}", result.stderr)
            self.assertIn("aos project init", result.stderr)
            self.assertFalse(root.exists())
            self.assertEqual(registry.read_bytes(), before)
        moved.rename(root)
        (root / "state").rename(moved)
        with self.assertRaisesRegex(ValueError, f"Restore {root}/state"):
            projects.register(self.repo, "dev", "name")
        moved.rename(root / "state")
        self.assertEqual(projects.register(self.repo, "dev", "name"), identity)

    def test_separate_git_dir_primary_and_linked(self):
        meta = self.root / "metadata"
        linked = self.root / "linked"

        def git(*args):
            subprocess.run(["git", *args], cwd=self.repo, check=True)

        git("init", "-q", "--separate-git-dir", meta)
        git("commit", "-qm", "seed", "--allow-empty")
        git("worktree", "add", "-q", linked)
        with self.assertRaisesRegex(ValueError, "primary checkout first"):
            projects.resolve(linked)
        projects.register(self.repo, "dev", "name")
        (linked / ".aos/config").mkdir(parents=True)
        (linked / ".aos/config/project.jsonc").write_text("invalid")
        for cwd in (self.repo, linked):
            self.assertEqual(projects.resolve(cwd)["project"]["id"], "p7")
        projects.save(self.home / "checkouts.json", {str(meta): str(linked)})
        with self.assertRaisesRegex(ValueError, "primary checkout first"):
            projects.resolve(linked)

    def test_primary_and_native(self):
        projects.register(self.repo, "dev", "name")
        linked = self.root / "linked"
        subprocess.run(
            ["git", "-C", str(self.repo), "commit", "-qm", "seed", "--allow-empty"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(self.repo), "worktree", "add", "-q", str(linked)],
            check=True,
        )
        with patch(
            "aos.host.config.git_layout", wraps=projects.config.git_layout
        ) as layout:
            projects.resolve(linked)
            layout.assert_called_once_with(linked)
        other = linked / ".aos/config"
        other.mkdir(parents=True)
        for path in self.path.iterdir():
            (other / path.name).write_text("invalid")
        result = json.loads(
            subprocess.check_output([LAUNCHER, "config", "--json"], cwd=linked)
        )["result"]
        self.assertEqual(result["runtime"]["roles"]["coordinator"]["model"], "two")
        self.assertIn(
            "runtime.local", result["sources"]["runtime.roles.coordinator.model"]
        )
        self.assertEqual(result["runtime"]["roles"]["coordinator"]["models"], ["c"])
        self.assertEqual(result["runtime"]["roles"]["coordinator"]["timeout"], 600)
        self.assertEqual(result["runtime"]["roles"]["review"]["model"], "three")
        (self.path / "runtime.local.jsonc").unlink()
        self.assertEqual(
            projects.resolve(linked)["runtime"]["roles"]["coordinator"]["model"], "one"
        )
        for bad in (
            '{"roles":{"coordinator":{"timeout":901}}}',
            '{"id":"other"}',
            '{"lease":2}',
        ):
            (self.path / "runtime.local.jsonc").write_text(bad)
            with self.assertRaises(ValueError):
                projects.resolve(linked)
        self.assertEqual(
            subprocess.check_output([LAUNCHER, "git", "--version"], cwd=linked),
            subprocess.check_output(["git", "--version"]),
        )

    def test_registry_and_hooks(self):
        projects.register(self.repo, "dev", "name")
        with closing(Host(fake_layers(self.repo))) as host:
            from aos.host import registry
            from dataclasses import replace

            original = registry.isolate

            def hook(fn, *args):
                return original(fn, *args, timeout=0.1 if fn is slow_hook else 5)

            self.enterContext(patch.object(registry, "isolate", side_effect=hook))
            host.policy = replace(host.policy, request=3)
            r = host.registry
            with self.assertRaisesRegex(ValueError, "fixture and fixture"):
                r.add(Fixture())
            with self.assertRaises(ValueError):
                r.select("forge", "gitlab")
            with self.assertRaises(ValueError):
                r.routing_policy(None)
            self.assertEqual(r.commands["pr tests"][0], "pr")
            self.assertEqual(r.commands["pr tests publish"][0], "test-broker")
            r.owner = "test-broker"
            with self.assertRaises(ValueError):
                r.command("pr close", "write", None)
            r.hook("fixture send", "before", __import__("operator").truediv)
            r.hook("fixture send", "after", slow_hook)
            host.store.db.execute("INSERT INTO seats(id) VALUES('a')")
            dest = Destination("fake-github", "user", "pr:1", "pr.comment")
            host.invoke("fixture send", [dest], seat="a", dry_run=True)
            self.assertEqual(
                host.store.db.execute("SELECT seq FROM project").fetchone()[0], 0
            )
            result, warnings = host.invoke(
                "fixture send", [dest], seat="a", body=b"text"
            )
            self.assertEqual(result["status"], "confirmed")
            self.assertEqual(warnings, ["hook failed", "hook timed out"])
        host.writer.worker.wait(timeout=3)

    def test_shared_reads_and_body_integrity(self):
        from aos.core import content
        from aos.core.store import Failure

        projects.register(self.repo, "dev", "name")
        clone = self.root / "second"
        repo(clone)
        with closing(Host(fake_layers(self.repo))) as author:
            author.store.db.execute("INSERT INTO seats(id) VALUES('a')")
            result, _ = author.invoke(
                "fixture send",
                [Destination("fake-github", "one", "pr:1", "pr.comment")],
                seat="a",
                body=b"body",
            )
            file, name = author.store.db.execute(
                "SELECT id,name FROM files WHERE subject=?", (result["subject"],)
            ).fetchone()
        author.writer.worker.wait(timeout=3)
        with closing(Host(fake_layers(clone))) as other:
            self.assertEqual(content.read(other.store, file), b"body")
            status, _ = other.invoke("events status")
            self.assertEqual(status["gaps"], [])
            first, _ = other.invoke("events read", [("seat", "a"), ("limit", 1)])
            self.assertEqual(first["events"][0]["id"], result["event"])
            cursor = first["cursor"]
            with self.assertRaisesRegex(ValueError, "Replaced store"):
                other.invoke("events read", [("cursor", ("replaced", cursor[1]))])
            (other.store.root / name).write_bytes(b"xxxx")
            with self.assertRaisesRegex(Failure, "STORAGE"):
                content.read(other.store, file)

    def test_unshipped_adapters(self):
        path = self.path / "project.jsonc"
        original = path.read_text()
        for slot, name in (("forge", "gitlab"), ("chat", "slack"),
                           ("forge", "fake-github"), ("harness", "fake"),
                           ("forge", "githb"), ("unknown", "github")):
            with self.subTest(name=name):
                path.write_text(original.replace('"harness":"local"', f'"{slot}":"{name}"'))
                reason = (f"{name} adapter is not shipped in 0.10"
                          if name in {"gitlab", "slack"} else f"Unknown adapter {name}")
                with self.assertRaisesRegex(ValueError, reason):
                    projects.register(self.repo, "dev", "name")

    def test_gitlab_replaces_github(self):
        projects.register(self.repo, "dev", "name")
        with closing(Host(fake_layers(self.repo, "gitlab"))) as host:
            host.store.db.execute("INSERT INTO seats(id) VALUES('a')")
            result, _ = host.invoke(
                "fixture send",
                [Destination("gitlab", "acct", "pr:1", "pr.comment")],
                seat="a",
                body=b"gitlab",
            )
            self.assertEqual(result["status"], "confirmed")
            from aos.core.sync import latest

            attempt = latest(host.store.db, result["operation"])
            self.assertEqual(
                host.providers["gitlab"].inspect(attempt).status, "confirmed"
            )
        host.writer.worker.wait(timeout=3)

    def test_mandatory_write_fence_and_event_arity(self):
        from aos.core.store import Failure
        from aos.sdk import ResultPlan

        projects.register(self.repo, "dev", "name")
        with closing(Host(fake_layers(self.repo))) as host:
            host.store.db.execute("INSERT INTO seats(id,generation) VALUES('a',2)")
            calls = []

            def malformed(call, snapshot):
                calls.append(call)
                return ResultPlan(events=(("inbox.acked", "missing-revision"),))

            host.registry.owner = "fixture"
            host.registry.command("probe", "write", malformed)
            with self.assertRaisesRegex(Failure, "FENCED"):
                host.invoke("probe", seat="a")
            self.assertFalse(calls)
            with self.assertRaisesRegex(Failure, "USAGE"):
                host.invoke("probe", seat="a", generation=2)
