import json
import os
import signal
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aos.native import accounts, attribution


class Native(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.gh = self.root / "gh"
        self.gh.write_text(
            "#!/bin/sh\nprintf '%s\\n' \"$@\"\ncat\necho output-secret >&2\nexit 17\n"
        )
        self.gh.chmod(0o700)
        self.env = {
            "PATH": str(self.root) + os.pathsep + os.environ["PATH"],
            "HOME": str(self.root),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GH_TOKEN": "env-secret",
            "PYTHONPATH": str(Path(__file__).resolve().parents[2]),
        }
        self.git("init", "-q")
        self.git("config", "user.name", "example")
        self.git("config", "user.email", "test@example.org")

    def git(self, *args):
        return subprocess.run(
            ["git", *args],
            env=self.env,
            cwd=self.root,
            text=True,
            capture_output=True,
            check=True,
        ).stdout

    def invoke(self, *args):
        return subprocess.run(
            [sys.executable, "-m", "aos", *args],
            cwd=self.root,
            env=self.env,
            input="stdin-secret",
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )

    def trust(self, config):
        target = self.root / ".aos/config/config.jsonc"
        target.parent.mkdir(parents=True)
        target.write_text(json.dumps(config))
        self.git("add", ".aos")
        self.git("commit", "-m", "policy")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.git("symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        target.write_text(
            '{"forge":{"accounts":{"default":"admin"}},"signatures":{"tagFields":["machine"]}}'
        )

    def test_missing_trusted_policy_never_enables_default_signature(self):
        self.trust({})
        self.assertEqual(accounts.trusted(self.root), {})
        self.git("rm", "-f", ".aos/config/config.jsonc")
        self.git("commit", "-m", "remove policy")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertIsNone(accounts.trusted(self.root))

    def test_bootstrap_is_pinned_with_policy(self):
        self.trust({"signatures": {"footer": ""}})
        (self.root / ".aos.env").write_text("AOS_DIR=other")
        self.assertEqual(accounts.trusted(self.root)["signatures"]["footer"], "")
        self.git("restore", ".aos")
        self.git("mv", ".aos", "other")
        self.git("add", ".aos.env")
        self.git("commit", "-m", "move")
        self.git("update-ref", "refs/remotes/origin/main", "HEAD")
        self.assertEqual(accounts.trusted(self.root, with_directory=True)[0], "other")
        with patch.dict(os.environ, AOS_DIR="bad"):
            self.assertIsNone(accounts.trusted(self.root))

    def _db(self):
        return self.root / ".git/aos/events.sqlite"

    def _query_db(self, sql, params=()):
        db = self._db()
        if not db.exists():
            return None
        con = sqlite3.connect(str(db))
        con.row_factory = sqlite3.Row
        try:
            return con.execute(sql, params).fetchall()
        finally:
            con.close()

    def _latest_trace(self):
        rows = self._query_db(
            """
            SELECT t.id, t.exit_code, s.value AS operation
            FROM traces t JOIN strings s ON t.operation_id = s.id
            ORDER BY t.started_us DESC LIMIT 1
            """
        )
        return rows[0] if rows else None

    def _trace_events(self, trace_key):
        rows = self._query_db(
            """
            SELECT ev.attributes, st.value AS name
            FROM events ev
            JOIN strings st ON ev.type_id = st.id
            JOIN spans sp ON ev.span_key = sp.id
            WHERE sp.trace_key = ?
            """,
            (trace_key,),
        )
        return rows or []

    # --- tests ---

    def test_native_parity_and_privacy(self):
        args = ["arg-secret", "--as", "--dry-run", "--", "--help"]
        result = self.invoke("gh", *args)
        # Parity: stdout, stderr and exit code pass through unchanged.
        self.assertEqual(result.stdout, "\n".join(args) + "\nstdin-secret")
        self.assertEqual(result.stderr, "output-secret\n")
        self.assertEqual(result.returncode, 17)
        self.assertNotIn(b"secret", self._db().read_bytes())
        trace = self._latest_trace()
        self.assertIsNotNone(trace)
        # Unrecognised subcommand: operation stored as the tool name only.
        self.assertEqual(trace["operation"], "gh")
        self.assertEqual(trace["exit_code"], 17)
        # Resilience: a corrupt database must not prevent the native call.
        self._db().parent.mkdir(parents=True, exist_ok=True)
        self._db().write_bytes(b"corrupt")
        self.assertEqual(self.invoke("gh", *args).returncode, 17)

    def test_native_trace_uses_installed_versions_and_current_tag(self):
        config = self.root / ".aos/config"
        config.mkdir(parents=True)
        (config / "pr-skills.lock").write_text("tag v0.9.0-rc.20\n")
        for tag in ("before", "after"):
            (config / "config.local.jsonc").write_text(
                json.dumps({"telemetry": {"eventTag": tag}})
            )
            self.assertEqual(
                self.invoke("git", "rev-parse", "--git-dir").stdout, ".git\n"
            )
        rows = self._query_db(
            "SELECT event_tag, aos_version, skills_version, exit_code FROM trace_summary ORDER BY id"
        )
        self.assertEqual(
            [tuple(row) for row in rows],
            [(tag, "v0.9.0-rc.20", "v0.9.0-rc.20", 0) for tag in ("before", "after")],
        )

    def test_signal_and_preview(self):
        self.gh.write_text("#!/bin/sh\nkill -TERM $$\n")
        result = self.invoke("--dry-run", "gh", "secret")
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("secret", result.stdout)
        # Dry-run exits before tracing; no database must be created.
        self.assertFalse(self._db().exists())
        self.assertEqual(self.invoke("gh").returncode, -signal.SIGTERM)
        trace = self._latest_trace()
        events = self._trace_events(trace["id"])
        signal_events = [e for e in events if e["name"] == "native.signal"]
        self.assertTrue(signal_events, "expected a native.signal event")
        attrs = json.loads(signal_events[0]["attributes"] or "{}")
        self.assertEqual(attrs.get("signal"), signal.SIGTERM)

    def test_trusted_identity_only(self):
        self.trust(
            {
                "forge": {
                    "accounts": {"default": "reader", "roles": {"pr-merger": "admin"}}
                }
            }
        )
        self.gh.write_text(
            '#!/bin/sh\nif [ "$1" = auth ]; then echo "$6"; else echo "$GH_TOKEN"; fi\n'
        )
        self.env["AOS_SKILL"] = "pr-merger"
        self.assertEqual(self.invoke("gh", "pr", "merge").stdout, "reader\n")
        with patch.dict(os.environ, self.env, clear=True):
            env = accounts.environment(self.root, "git")
            self.assertEqual(env["GH_TOKEN"], "reader")
            self.assertEqual(env["GIT_ALLOW_PROTOCOL"], "https")
            self.assertEqual(os.environ["GH_TOKEN"], "env-secret")
        self.gh.write_text(
            '#!/bin/sh\nif [ "$1" = auth ]; then exit 1; else echo "$GH_TOKEN"; fi\n'
        )
        result = self.invoke("gh", "pr", "merge")
        self.assertEqual(result.returncode, 2)
        self.assertIn("--account current", result.stderr)
        self.assertEqual(
            self.invoke("--account", "current", "gh", "pr", "merge").stdout,
            "env-secret\n",
        )

    def test_inline_commit_replay_and_hook(self):
        self.trust({"signatures": {"tagFields": ["model"]}})
        self.env.update(
            AOS_SKILL="pr-reviewer",
            AOS_PUBLIC_AGENT="reader-auth",
            AOS_PUBLIC_MODEL="opus",
            AOS_PUBLIC_MACHINE="private",
        )
        args = ("git", "commit", "--allow-empty", "-m", "test")
        result = self.invoke(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        message = self.git("log", "-1", "--format=%B")
        self.assertIn("AOS-Model: ::opus:", message)
        self.assertNotIn("private", message)
        self.env["AOS_PUBLIC_AGENT"] = "other"
        self.assertEqual(
            self.invoke(
                "git", "commit", "--allow-empty", "--amend", "--no-edit"
            ).returncode,
            0,
        )
        self.assertEqual(self.git("log", "-1", "--format=%B"), message)
        hook = self.root / ".git/hooks/commit-msg"
        hook.write_text("#!/bin/sh\necho called >> hooks.log\nexit 1\n")
        hook.chmod(0o700)
        self.assertEqual(self.invoke(*args).returncode, 1)
        self.assertEqual((self.root / "hooks.log").read_text(), "called\n")

    def test_public_format(self):
        actor = {
            "skill": "pr-reviewer",
            "agent": "reader",
            "machine": "public",
            "model": "opus",
            "runtime": "private",
        }
        config = {"signatures": {"tagFields": ["model", "machine"], "footer": ""}}
        self.assertEqual(
            attribution.tag_fields(config, actor),
            "skill=pr-reviewer agent=reader model=::opus: machine=public",
        )
        self.assertEqual(
            attribution.trailers(config, actor),
            [
                "AOS-Skill: pr-reviewer",
                "AOS-Agent: reader",
                "AOS-Model: ::opus:",
                "AOS-Machine: public",
            ],
        )
        for config in (None, {"signatures": {"tagFields": []}}):
            self.assertEqual(
                attribution.tag_fields(config, actor), "skill=pr-reviewer agent=reader"
            )

    def test_concurrent_trusted_host_accounts(self):
        from concurrent.futures import ThreadPoolExecutor

        roles = {"pr-owner": "builder", "pr-reviewer": "reader"}
        self.trust({"forge": {"accounts": {"roles": roles}}})
        self.gh.write_text('#!/bin/sh\necho "$6"\n')

        def select(role):
            return accounts.environment(self.root, "git", trusted_role=role)["GH_TOKEN"]

        with (
            patch.dict(os.environ, self.env, clear=True),
            ThreadPoolExecutor(2) as pool,
        ):
            self.assertEqual(list(pool.map(select, roles)), list(roles.values()))
            self.assertEqual(select(None), "env-secret")
            self.assertEqual(select("unmapped"), "env-secret")
            self.assertEqual(os.environ["GH_TOKEN"], "env-secret")
            with self.assertRaises(accounts.AccountError):
                accounts.environment(
                    self.root, "gh", host="elsewhere.example", trusted_role="pr-owner"
                )

    def test_fast_path_keeps_heavy_modules_out(self):
        """The launcher pays for every import. Keep rarely needed ones lazy."""
        source = Path(__file__).resolve().parents[2]
        # The first call parses the new version strings. Later calls only read them.
        self.assertEqual(self.invoke("git", "rev-parse", "--git-dir").returncode, 0)
        code = (
            "import sys\n"
            f"sys.path.insert(0, {str(source)!r})\n"
            "from aos.native import run\n"
            f"code = run({str(self.root)!r}, 'git', ['rev-parse', '--git-dir'])\n"
            "heavy = ('hashlib', 'pathlib', 'base64', 'threading', 're', 'enum',"
            " 'signal', 'subprocess', 'sqlite3', 'datetime')\n"
            "print(code, [m for m in heavy if m in sys.modules])\n"
        )
        result = subprocess.run(
            [sys.executable, "-I", "-S", "-c", code],
            cwd=self.root,
            env=self.env,
            text=True,
            capture_output=True,
            check=False,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1], "0 []")
        # Capture still ran: the trace completed in the store.
        self.assertEqual(self._latest_trace()["exit_code"], 0)
