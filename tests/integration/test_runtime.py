"""Resolve local routes and send lifecycle events through the ordinary authority."""

import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from aos.bundle import registry
from aos.core.api import Refused
from aos.core.context import Workspace
from aos.plugins import decode
from aos.plugins.runtime.commands import hook, models
from aos.plugins.runtime.policy import resolve


class Runtime(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.workspace = Workspace(self.root, decode, registry=registry)
        self.config = self.root / "config"
        self.config.mkdir()
        self.policy = {
            "schema": 1,
            "roles": {
                "implementer": {"models": ["astra", "opus"], "effort": "medium"},
                "review-reader": {
                    "models": ["astra", "opus"],
                    "effort": "high",
                    "differFrom": "implementer",
                },
                "council": {"models": ["astra", "opus"], "need": "all"},
                "director": {"compaction": {"compactAt": "120k", "autoCompact": True}},
            },
            "catalog": {"astra": {"vendor": "openai", "tier": "top"}},
        }
        self.machine = {
            "schema": 1,
            "instances": {
                "untrusted": {"driver": "codex", "models": ["opus"]},
                "codex": {"driver": "codex", "models": ["astra"]},
                "claudeAgent": {"driver": "claudeAgent", "models": ["claude-opus-5-5"]},
            },
            "harnessModels": {
                "codex": [
                    {
                        "model": "astra",
                        "slug": "astra-{effort}",
                        "efforts": ["medium", "high"],
                    }
                ]
            },
        }
        self.save()

    def save(self):
        (self.config / "config.json").write_text(json.dumps(self.policy))
        (self.config / "config.local.json").write_text(json.dumps(self.machine))

    def command(self, *args, exit_code=0):
        result = CliRunner().invoke(models, args, obj=self.workspace)
        self.assertEqual(result.exit_code, exit_code, (result.output, result.exception))
        return json.loads(result.output)

    def test_approved_override_is_scoped_and_policy_bound(self):
        selected = self.command("pick", "implementer", "--pr", "9")["data"]
        self.assertEqual(selected["choices"][0]["model"], "astra")
        reader = self.command("pick", "pr-security-reviewer", "--pr", "9")["data"]
        self.assertIn("inherited_review_reader", reader["notes"])
        self.assertEqual(reader["choices"][0]["instance"], "claudeAgent")
        self.assertIn("proxy_excluded", reader["notes"])
        self.command(
            "approve",
            "implementer",
            "--model",
            "claude-opus-5-5",
            "--reason",
            "Owner asked",
        )
        changed = self.command("pick", "implementer")["data"]
        self.assertEqual(changed["choices"][0]["instance"], "claudeAgent")
        self.assertIn("approved_override", changed["notes"])
        self.policy["roles"]["implementer"]["effort"] = "high"
        self.save()
        restored = self.command("pick", "implementer", "--harness", "codex")["data"]
        self.assertEqual(restored["choices"][0]["options"]["slug"], "astra-high")
        self.assertNotIn("approved_override", restored["notes"])

    def test_machine_gap_substitute_requires_current_role_and_unique_models(self):
        from hashlib import sha256

        from aos.core.api import encode

        policy = self.policy["roles"]["designer"] = {
            "models": ["missing"],
            "effort": "low",
        }
        self.machine["approvals"] = [
            {
                "role": "designer",
                "roleHash": "sha256:" + sha256(encode(policy)).hexdigest()[:16],
                "wanted": "missing",
                "use": "opus",
                "quote": "private",
            }
        ]
        self.save()
        chosen = self.command("pick", "pr-designer")["data"]
        self.assertIn("machine_approval", chosen["notes"])
        self.assertEqual(chosen["choices"][0]["model"], "claude-opus-5-5")
        self.assertNotIn("private", json.dumps(chosen))
        policy["effort"] = "high"
        self.save()
        gap = self.command("pick", "designer", exit_code=1)["data"]
        self.assertEqual(gap["gaps"], ["missing"])

    def test_no_silent_downgrade_or_missing_panel(self):
        self.command("avoid", "codex", "--minutes", "2", "--reason", "quota")
        picks = self.command("pick", "council", "--pr", "17", exit_code=1)["data"]
        with self.workspace.authority() as authority:
            self.assertFalse(authority.state.read("runtime/pick/17/council")[1])
        self.assertEqual(picks["gaps"], ["astra"])
        self.assertEqual(len(picks["choices"]), 1)
        blocked = self.command(
            "pick",
            "implementer",
            "--effort",
            "max",
            "--reason",
            "expensive",
            exit_code=1,
        )
        self.assertEqual(blocked["code"], "runtime.approval_required")
        with self.assertRaisesRegex(Refused, "ambiguous_reader"):
            resolve(self.root, "pr-reviewer")
        self.policy["roles"]["implementer"]["effort"] = "turbo"
        self.save()
        with self.assertRaisesRegex(Refused, "invalid_config"):
            resolve(self.root, "implementer")

    def bind(self, provider):
        with self.workspace.authority() as authority:
            result = authority.call(
                "seat.bind",
                {
                    "role": "director",
                    "identity": "lead",
                    "seat": "d",
                    "execution": "exec",
                    "route": provider + ":local",
                    "routing_verified": True,
                },
            )
        self.assertEqual(result.code, "committed")

    def observe(self, provider, event, **extra):
        data = json.dumps(
            {
                "session_id": "local",
                "hook_event_name": event,
                "transcript_path": "/private/transcript",
                "last_assistant_message": "private",
                **extra,
            }
        )
        result = CliRunner().invoke(
            hook, ["observe", provider], input=data, obj=self.workspace
        )
        self.assertEqual(result.exit_code, 0, result.exception)
        return result.output

    def test_codex_duplicate_and_subagent_boundaries(self):
        self.bind("codex")
        self.assertFalse(self.observe("codex", "PreCompact", agent_id="sub"))
        self.assertFalse(self.observe("codex", "SessionStart"))
        self.assertFalse(self.observe("codex", "PreCompact", session_id="unknown"))
        self.assertFalse(self.observe("codex", "PostCompact"))
        self.assertFalse(self.observe("codex", "PreCompact"))
        self.assertIn("handoff", self.observe("codex", "PostCompact"))
        self.assertFalse(self.observe("codex", "SessionStart"))
        with self.workspace.authority() as authority:
            state = authority.state.read("runtime/session/d")[1]
            self.assertNotIn(b"private", state)
            self.assertNotIn(b"local", state)

    def test_claude_thresholds_and_fail_open(self):
        self.bind("claude")
        self.assertFalse(self.observe("claude", "Stop", context_tokens=119999))
        self.assertIn("compact", self.observe("claude", "Stop", context_tokens=120000))
        self.assertFalse(self.observe("claude", "Stop", context_tokens=130000))
        self.assertIn("compact", self.observe("claude", "Stop", context_tokens=144000))
        with patch.object(Workspace, "authority", side_effect=OSError("private")):
            self.assertFalse(self.observe("claude", "PreCompact"))
        (self.config / "config.json").write_text("not JSON")
        self.assertFalse(self.observe("claude", "PreCompact"))

    def test_registered_t3_session_and_fence(self):
        from aos.core.registry import digest

        payload = {
            "role": "director",
            "identity": "lead",
            "seat": "d",
            "execution": "exec",
            "route": "t3:thread",
            "routing_verified": True,
            "harness": "codex",
            "native": "local",
        }
        with self.workspace.authority() as authority:
            self.assertEqual(authority.call("seat.bind", payload).code, "committed")
        self.assertFalse(self.observe("codex", "PreCompact", session_id="thread"))
        self.assertFalse(self.observe("claude", "PreCompact"))
        self.assertFalse(self.observe("codex", "PostCompact"))
        self.assertFalse(self.observe("codex", "PreCompact"))
        self.assertIn("handoff", self.observe("codex", "PostCompact"))
        self.assertFalse(self.observe("codex", "PreCompact"))
        with self.workspace.authority() as authority:
            self.assertEqual(
                authority.call(
                    "seat.retire",
                    {"seat": "d", "execution": "exec", "evidence": "shutdown"},
                ).code,
                "committed",
            )
            for address in ["t3:thread", "codex:local"]:
                row = authority.state.read("route/" + digest(address))[1]
                self.assertFalse(json.loads(row)["active"])
            retry = {
                **payload,
                "seat": "second",
                "execution": "next",
                "route": "t3:other",
            }
            self.assertEqual(
                authority.call("seat.bind", retry).code,
                "seat.receiver_in_use_or_fenced",
            )
            self.assertEqual(
                authority.call("seat.bind", {**retry, "native": "fresh"}).code,
                "committed",
            )
        self.assertFalse(self.observe("codex", "PostCompact"))
        self.assertFalse(self.observe("codex", "PreCompact", session_id="fresh"))
        self.assertIn(
            "handoff", self.observe("codex", "PostCompact", session_id="fresh")
        )

    def test_offline_checks_never_create_state_or_print_identifiers(self):
        from aos.plugins.runtime.commands import runtime, setup

        runner = CliRunner()
        self.machine["discoveredAt"] = "2020-01-01T00:00:00Z"
        self.save()
        with patch.dict(
            "os.environ",
            {
                "CLAUDECODE": "1",
                "CODEX_SESSION_ID": "privateID",
                "T3CODE_THREAD_ID": "privateID",
            },
            clear=True,
        ):
            result = runner.invoke(runtime, ["inspect"], obj=self.workspace)
        self.assertEqual(result.exit_code, 0, result.exception)
        data = json.loads(result.output)
        self.assertTrue(data["t3"])
        self.assertEqual(data["harness"], "codex")
        self.assertNotIn("privateID", result.output)
        self.assertNotIn(str(self.root), result.output)
        result = runner.invoke(
            setup,
            ["check", "--role", "implementer", "--harness", "codex"],
            obj=self.workspace,
        )
        self.assertEqual(result.exit_code, 0, result.exception)
        self.assertEqual(json.loads(result.output)["inventory"], "stale")
        result = runner.invoke(
            setup,
            ["check", "--role", "council", "--harness", "codex"],
            obj=self.workspace,
        )
        self.assertEqual(result.exit_code, 1, result.exception)
        self.assertIn("council.route_missing", result.output)
        (self.config / "config.local.json").unlink()
        result = runner.invoke(setup, ["check"], obj=self.workspace)
        self.assertEqual(result.exit_code, 1)
        self.assertIn("runtime.invalid_machine", result.output)
        self.assertEqual(list(self.root.iterdir()), [self.config])

    def test_installed_setup_shows_watch_defaults_and_skips_empty_activation(self):
        from aos.cli import cli

        repo = self.root

        subprocess.run(["git", "init", "-q", repo], check=True)
        directory = repo / ".aos-pr-skills/config"
        directory.mkdir(parents=True)
        (directory / "pr-skills.json").write_text(
            json.dumps({"schema": 1, "aos": {"path": "runtime"}, "plugins": []})
        )
        runner = CliRunner(env={"AOS_RAW_JSON": None})
        args = ["--repo-root", str(repo), "--operator", "setup", "check"]

        def check():
            return runner.invoke(cli, args, catch_exceptions=False).stdout

        self.assertIn("Unified watch disabled", check())
        local = directory / "pr-skills.local.env"
        local.write_text('AOS_UNIFIED_WATCH="yes"\nAOS_WATCH_TIMEOUT="900"\n')
        text = check()
        self.assertIn("aos watch starts the service on demand", text)
        self.assertIn("900s", text)
        self.assertIn("Plugins: none", text)
        self.assertNotIn("setup activate", text)
        self.assertNotIn("Candidate:", text)
        local.write_text("AOS_WATCH_TIMEOUT=bogus")
        self.assertIn("Watch settings unavailable", check())
        self.assertFalse((repo / ".git/aos").exists())

    def test_setup_and_pick_for_every_seat_alias_and_harness_block(self):
        from typing import get_args

        from aos.cli import cli
        from aos.plugins.seats import Role

        self.machine["options"] = {"claudeAgent/opus": {"fastMode": True}}
        self.policy["roles"]["director"]["compaction"]["compactAt"] = " 120 k "
        self.save()
        aliases = {"owner": "review-owner", "reviewer": "review-reader"}
        with patch("aos.cli.Workspace", return_value=self.workspace):
            runner = CliRunner(env={"AOS_RAW_JSON": None})
            report = runner.invoke(cli, ["setup", "check"])
            self.assertEqual(report.exit_code, 0, report.output)
            self.assertEqual(report.output.count("proxy_excluded"), 1)
            self.assertIn("Advisory", report.output)
            self.assertLess(len(report.output), 500)
            for name in get_args(Role):
                with self.subTest(name=name):
                    for args in [
                        ["setup", "check", "--role", name],
                        ["fleet", "models", "pick", name],
                    ]:
                        result = runner.invoke(cli, ["--raw-json", *args])
                        self.assertEqual(result.exit_code, 0, result.output)
                        data = json.loads(result.stdout)
                        row = data["roles"][0] if args[0] == "setup" else data["data"]
                        self.assertEqual(row["role"], aliases.get(name, name))
                        self.assertTrue(row["choices"])
            self.assertTrue(
                self.command("pick", "council")["data"]["choices"][1]["options"][
                    "fastMode"
                ]
            )
            block = self.machine["harnessModels"]["codex"][0]["unusable"] = {
                "class": "quota"
            }
            self.save()
            args = ["--role", "implementer", "--harness", "codex"]
            result = runner.invoke(cli, ["setup", "check", *args])
            self.assertEqual(result.exit_code, 1)
            self.assertIn(
                "aos fleet models explain implementer --harness codex", result.output
            )
            gap = self.command("pick", *args[1:], exit_code=1)
            self.assertEqual(gap["outcome"], "refused")
            self.assertEqual(gap["code"], "runtime.route_missing")
            self.assertIn("disabled", gap["data"]["notes"])
            block["until"] = "2020-01-01T00:00:00Z"
            self.save()
            self.command("pick", *args[1:])
            self.assertIn(
                "security-reader",
                self.command("pick", "pr-reviewer", exit_code=1)["next"]["action"],
            )
            from datetime import UTC, datetime

            self.policy = {"schema": 1}
            self.machine["discoveredAt"] = datetime.now(UTC).isoformat()
            del self.machine["instances"]["untrusted"]
            self.save()
            self.command("pick", "owner")
            clean = runner.invoke(cli, ["setup", "check"])
            self.assertEqual(clean.exit_code, 0, clean.output)
            self.assertNotIn("Advisory", clean.output)
            self.assertNotIn("Problem", clean.output)

    def test_director_dispatch_does_not_widen_or_persist_approval(self):
        from dataclasses import replace

        from aos.core.api import Caller

        self.bind("codex")
        operator = self.workspace
        self.workspace = replace(operator, caller=Caller("d", "exec"))
        with self.workspace.authority() as authority:
            result = authority.call(
                "seat.bind",
                {
                    "role": "coordinator",
                    "seat": "c",
                    "parent": "d",
                    "identity": "lane",
                    "execution": "coord",
                    "lane": "deploy",
                    "route": "t3:c",
                    "routing_verified": True,
                },
            )
            self.assertEqual(result.exit_code, 0, result)
        for role in ("ruler", "merger"):
            one = self.command(
                "pick", role, "--effort", "low", "--reason", "one dispatch"
            )
            self.assertEqual(one["data"]["choices"][0]["effort"], "low")
            self.assertEqual(
                self.command("pick", role)["data"]["choices"][0]["effort"], "medium"
            )
        args = (
            "approve",
            "ruler",
            "--effort",
            "high",
            "--reason",
            "owner requested deploy only",
            "--lane",
            "deploy",
        )
        self.command(*args, exit_code=1)
        coordinator = replace(operator, caller=Caller("c", "coord"))
        self.workspace = coordinator
        self.assertEqual(
            self.command("pick", "ruler")["data"]["choices"][0]["effort"], "medium"
        )
        self.workspace = operator
        self.command(*args)
        self.assertEqual(
            self.command("pick", "ruler")["data"]["choices"][0]["effort"], "medium"
        )
        self.workspace = coordinator
        self.assertEqual(
            self.command("pick", "ruler")["data"]["choices"][0]["effort"], "high"
        )

    def test_harness_fragments_and_callbacks_are_json_even_in_text_mode(self):
        from aos.cli import cli

        self.bind("codex")
        runner = CliRunner(env={"AOS_RAW_JSON": None})
        with patch("aos.cli.Workspace", return_value=self.workspace):
            for flags in [[], ["--trace"]]:
                result = runner.invoke(cli, [*flags, "machine", "hooks", "codex"])
                self.assertIn("PostCompact", json.loads(result.stdout)["hooks"])
                for event in ["PreCompact", "PostCompact"]:
                    result = runner.invoke(
                        cli,
                        [*flags, "hook", "observe", "codex", event],
                        input=json.dumps({"session_id": "local"}),
                    )
                    self.assertEqual(result.exit_code, 0, result.output)
                    if event == "PreCompact":
                        self.assertEqual(result.stdout, "")
                    else:
                        self.assertIn(
                            "handoff", json.loads(result.stdout)["systemMessage"]
                        )

    def test_offline_read_uses_current_directory(self):
        from contextlib import chdir

        from aos.entry import main

        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            Path("example.md").write_text("first\nsecond\n")
            with (
                patch("sys.argv", ["aos", "read", "example.md:2-2"]),
                patch("sys.stdout", new_callable=io.StringIO) as output,
                self.assertRaises(SystemExit) as stopped,
            ):
                main()
            self.assertEqual(stopped.exception.code, 0)
            self.assertIn(
                "==> example.md (lines 2-2 of 2)\n2 | second", output.getvalue()
            )
            self.assertEqual(list(Path.cwd().iterdir()), [Path.cwd() / "example.md"])

    def test_hook_examples_and_file_ranges(self):
        from aos.plugins.runtime.commands import runtime
        from aos.plugins.scoped.read import read

        runner = CliRunner()
        from contextlib import chdir

        with tempfile.TemporaryDirectory() as tmp, chdir(tmp):
            for harness, last in [("claude", "Stop"), ("codex", "PostCompact")]:
                result = runner.invoke(runtime, ["hooks", harness], obj=self.workspace)
                self.assertEqual(result.exit_code, 0, result.exception)
                events = json.loads(result.output)["hooks"]
                self.assertEqual(set(events), {"SessionStart", "PreCompact", last})
                self.assertIn(
                    f"hook observe {harness} {last}",
                    events[last][0]["hooks"][0]["command"],
                )
            self.assertFalse(list(Path.cwd().iterdir()))
            Path("a").write_text("alpha\nbeta\ngamma\ndelta\n")
            Path("b").symlink_to(self.config / "config.json")
            r = runner.invoke(read, ["-C", "0", "a:2-3", "a:/alpha|delta/", "b"])
            self.assertEqual(r.exit_code, 1)
            self.assertIn("==> a (lines 2-3 of 4)\n2 | beta", r.output)
            self.assertIn("==> a (lines 1-1 of 4)\n1 | alpha", r.output)
            self.assertIn("ERROR|3|outside_checkout", r.output)
            self.assertNotIn("astra", r.output)
            Path("c").write_text("long line\n" * 1000)
            r = runner.invoke(read, ["--max-chars", "200", "c"])
            self.assertEqual(r.exit_code, 0, r.exception)
            self.assertLessEqual(len(r.output), 200)
            self.assertIn("TRUNCATED|next=c:", r.output)
            self.assertIn(
                "ERROR|1|",
                runner.invoke(read, ["--max-chars", "200", "missing"]).output,
            )
