"""Use the real mounted CLI in a temporary workspace without external services."""

import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from aos.bundle import registry
from aos.cli import cli


class DomainCommands(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "local").mkdir()
        source = patch("aos.cli.__file__", str(root / "aos" / "cli.py"))
        source.start()
        self.addCleanup(source.stop)
        self.runner = CliRunner(env={"AOS_RAW_JSON": "1"})

    def execute(self, args, stdin=None):
        result = self.runner.invoke(cli, args.split(), input=stdin)
        self.assertEqual(result.exit_code, 0, (result.output, result.exception))
        return json.loads(result.output)["data"]

    def test_all_public_domain_operations_have_commands(self):
        groups = {
            "control",
            "decision",
            "effect",
            "handoff",
            "inbox",
            "protocol",
            "retention",
            "scheduler",
            "seat",
        }
        actual = {
            command.aos_source
            for _, command in cli.commands.leaves()
            if command.aos_source.partition(".")[0] in groups
        }
        expected = {
            name
            for name, op in registry().operations.items()
            if name.partition(".")[0] in groups and not op.internal
        }
        # One startup command presents the pages and records a matching read.
        # protocol.current is an SDK inspection, not a second agent command.
        self.assertIn("protocol", actual)
        actual.remove("protocol")
        actual.update({"protocol.files", "protocol.record", "protocol.current"})
        self.assertEqual(
            actual, expected | {"scheduler.sync", "seat.whoami", "seat.retire-batch"}
        )

    def test_mail_and_assignment(self):
        self.execute("seat bind d --execution d1 --role director --identity lead")
        lead = "--as d d1 "
        owner = "--as o o1 "
        self.execute(
            lead + "seat bind o --execution o1 --role owner --identity jo --parent d"
        )
        self.execute(
            "scheduler observe 7 --state open --head "
            + "a" * 40
            + " --branch feature --generation 1 --issue 42"
        )
        self.execute(
            lead + "scheduler reserve o --request task7 --terminal land --pr 7"
        )
        self.execute(lead + "scheduler dispatch o --request task7")
        self.assertEqual(self.execute(owner + "scheduler status o")["issues"], [42])
        self.execute(
            lead + "inbox send note --target seat/o --subject brief --body-file -",
            "read the plan",
        )
        self.assertEqual(
            self.execute(owner + "inbox read note")["body"], "read the plan"
        )
        self.assertEqual(self.execute(owner + "inbox ack note")["messages"], ["note"])

    def test_claim_passes_only_through_stdin(self):
        self.execute("seat bind d --execution d1 --role director --identity lead")
        self.execute("handoff begin d t1 --execution d1 --reason rotate")
        claim = "f" * 64
        commitment = sha256(claim.encode()).hexdigest()
        self.execute(
            "handoff disable d t1 --execution d1 --evidence stopped --receiver-disabled --successor d2 --route t3:next --routing-verified --claim-sha256 "
            + commitment
        )
        args = ["--as", "d", "d2", "handoff", "bind", "d", "t1"]
        for extra, stdin in [([claim], None), ([], claim + "x"), ([], "0" * 64)]:
            result = self.runner.invoke(cli, [*args, *extra], input=stdin)
            self.assertNotEqual(result.exit_code, 0)
            self.assertNotIn(claim, result.output)
        result = self.runner.invoke(cli, args, input=claim + "\n")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(json.loads(result.output)["data"]["phase"], "bound")
        self.assertNotIn(claim, result.output)

    def test_diagnostics_join_the_command_without_recording_inputs(self):
        result = self.runner.invoke(
            cli,
            [
                "--history",
                "seat",
                "bind",
                "pilot",
                "--role",
                "director",
                "--identity",
                "PRIVATE-EXAMPLE",
                "--execution",
                "run",
            ],
        )
        self.assertEqual(result.exit_code, 0, result.output)
        operation = json.loads(result.output)["trace"]
        trace = self.runner.invoke(cli, ["events", "trace", operation])
        self.assertNotIn("PRIVATE-EXAMPLE", trace.output)
        data = json.loads(trace.output)
        self.assertEqual(data["missing"], [])
        self.assertEqual(data["events"][0]["type"], "cli.invoked")
        self.assertEqual(data["events"][0]["data"]["op"], "seat.bind")
        self.assertEqual(len(data["events"]), 5)

    def test_control_round_distinguishes_retry_from_next_cycle(self):
        self.execute("control hold maint")
        self.execute("control release maint")
        old = self.runner.invoke(cli, ["control", "hold", "maint"])
        self.assertEqual(old.exit_code, 1)
        self.assertIn("intent_superseded", old.output)
        for verb in ("hold", "release"):
            command = f"control {verb} maint --round second"
            self.assertEqual(self.execute(command), self.execute(command))

    def test_identity_and_advisory_checks_use_current_scope(self):
        self.execute("seat bind d --execution d1 --role director --identity lead")
        self.execute(
            "--as d d1 seat bind o --execution o1 --role owner --identity jo --parent d --lane dev"
        )
        me = self.execute("--as o o1 seat whoami")
        self.assertEqual(
            (me["role"], me["execution"], me["parent"]), ("owner", "o1", "d")
        )
        self.assertEqual(
            self.runner.invoke(cli, ["--as", "o", "stale", "seat", "whoami"]).exit_code,
            1,
        )
        self.execute("fleet hold builds --lane dev --action push")
        self.execute("fleet hold qa --issue 42")
        for args, expected in (
            ("--as o o1 fleet check", {"lane/dev": ["push"]}),
            ("--as o o1 fleet check --action commit", {}),
            ("--as d d1 fleet check --action push", {}),
            ("--as d d1 fleet check --issue 42", {"issue/42": ["all"]}),
        ):
            with self.subTest(args=args):
                result = self.runner.invoke(cli, args.split())
                self.assertEqual(result.exit_code, int(bool(expected)), result.output)
                self.assertEqual(
                    json.loads(result.output),
                    {"clear": not expected, "blocked": expected, "advisory": True},
                )
        self.execute("handoff begin d t1 --execution d1 --reason rotate")
        result = self.runner.invoke(cli, ["--as", "o", "o1", "fleet", "check"])
        self.assertEqual(result.exit_code, 1, result.output)
        self.assertEqual(
            json.loads(result.output)["blocked"]["seat/o"], ["handoff.frozen"]
        )

    def test_history_distinguishes_moved_command_from_alias(self):
        self.execute("--history fleet hold review")
        self.execute("--history control release review")
        page = json.loads(self.runner.invoke(cli, ["events", "read"]).output)
        routes = [e["data"]["op"] for e in page["events"] if e["type"] == "cli.invoked"]
        self.assertEqual(routes, ["fleet.hold", "control.release"])
