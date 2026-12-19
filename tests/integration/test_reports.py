"""Local report behavior through Click and the actual seat, thread and store contracts."""

import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from aos.bundle import registry
from aos.core.api import Caller, Refused
from aos.core.context import Workspace
from aos.plugins import decode
from aos.plugins.reports.commands import reports
from aos.plugins.threads.commands import thread


class SessionReports(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"AOS_REPORTS_DIR": ""}))
        (self.root / "config").mkdir()
        (self.root / "config/config.jsonc").write_text(
            '{"managed": {"environment": {"AOS_SESSION_REPORTS": "pr-director"}}}'
        )
        self.op = Workspace(self.root, decode, registry=registry)
        self.lead = replace(self.op, caller=Caller("lead", "e1"))
        self.runner = CliRunner()
        with self.op.authority() as sdk:
            response = sdk.call(
                "seat.bind",
                {
                    "role": "director",
                    "seat": "lead",
                    "execution": "e1",
                    "identity": "supervisor",
                    "route": "t3:private-thread",
                    "routing_verified": True,
                    "harness": "codex",
                    "native": "private-session",
                },
            )
            self.assertEqual(response.exit_code, 0, response)

    def invoke(self, *args, command=reports, workspace=None, code=0):
        result = self.runner.invoke(command, args, obj=workspace or self.lead)
        self.assertEqual(result.exit_code, code, (result.output, result.exception))
        return result.output.strip()

    def done(self, code=0):
        return json.loads(self.invoke("done", command=thread, code=code))

    def finish(self, path):
        text = (
            path.read_text()
            .replace("## Summary\n", "## Summary\nKept the lane running.\n")
            .replace("## Worked\n", "## Worked\n- [pr-coordinator] Delayed a retry.\n")
        )
        path.write_text(text)
        self.assertEqual(self.invoke("check", str(path)), "CHECK|ok")
        return text

    def test_exact_bound_report_and_read_only_completion(self):
        self.assertEqual(self.invoke("required"), "yes")
        self.assertEqual(self.invoke("required", "--role", "coordinator", code=1), "no")
        self.assertEqual(self.done(1)["code"], "reports.missing")
        self.assertFalse((self.root / "reports").exists())
        path = Path(self.invoke("new", "--title", "Shift"))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertIn("Summary is empty", self.invoke("check", str(path), code=1))
        self.assertIn("UNFINISHED|", self.invoke("has", code=1))
        self.assertEqual(self.done(1)["code"], "reports.unfinished")
        original = self.finish(path)
        self.assertIn("usage: unknown", original)
        self.assertNotIn("private-", original)
        for opt, val in (
            ("--session", "private-session"),
            ("--thread", "private-thread"),
            ("--execution", "e1"),
        ):
            self.assertEqual(self.invoke("has", opt, val), str(path))
        self.assertFalse(
            self.invoke(
                "has", "--execution", "e2", "--thread", "private-thread", code=1
            )
        )
        for line in ("execution: e1", "role: pr-director", "agent: lead", "epoch: 1"):
            path.write_text(original.replace(line, line + "x"))
            self.assertEqual(self.done(1)["code"], "reports.missing")
        path.write_text(original)
        with self.lead.authority() as sdk:
            rev = sdk.state.describe()["rev"]
            self.assertEqual(
                self.done()["data"],
                {
                    "ready": True,
                    "seat": "lead",
                    "execution": "e1",
                    "report": "verified",
                },
            )
            self.assertEqual(sdk.state.describe()["rev"], rev)
            self.assertTrue(sdk.call("seat.status", {"seat": "lead"}).data["active"])
            self.assertEqual(
                sdk.call(
                    "thread.ready", {"execution": "e1", "report": "verified"}
                ).code,
                "provider_required",
            )

    def test_scope_validation_and_stale_execution(self):
        for args in (
            ("--role", "pr-owner"),
            ("--lane", "other"),
            ("--title", "oops\n---"),
        ):
            result = self.runner.invoke(reports, ["new", *args], obj=self.lead)
            self.assertIsInstance(result.exception, Refused)
        path = Path(self.invoke("new"))
        original = self.finish(path)
        for changed in (
            original.replace("[pr-coordinator] ", ""),
            original.replace("kind: session", "kind: other"),
            original + "\n" * 121,
            original.replace("execution: e1", "execution: e1\nexecution: e2"),
        ):
            path.write_text(changed)
            self.assertIn("PROBLEM|", self.invoke("check", str(path), code=1))
            self.assertEqual(self.done(1)["code"], "reports.unfinished")
        path.write_text(original)
        with self.op.authority() as sdk:
            self.assertEqual(
                sdk.call(
                    "seat.retire",
                    {"seat": "lead", "execution": "e1", "evidence": "stopped"},
                ).exit_code,
                0,
            )
        self.assertEqual(self.done(1)["code"], "stale_execution")

    def test_local_policy_digest_and_other_categories(self):
        (self.root / "config/config.local.jsonc").write_text(
            '{"managed": {"environment": {"AOS_SESSION_REPORTS": "", "AOS_REPORTS_DIR": "notes"}}}'
        )
        self.assertEqual(self.done()["data"]["report"], "not_required")
        self.assertEqual(self.invoke("dir"), str(self.root / "notes"))
        for i in range(2):
            self.finish(Path(self.invoke("new", "--title", str(i))))
        self.assertEqual(
            self.invoke("last", "--kind", "sessions", "--field", "title"), "1"
        )
        summary = self.invoke("list", "--role", "director", "--since", "2h", "-n", "1")
        self.assertEqual(summary.count("REPORT|"), 1)
        self.assertIn("COUNT|2", summary)
        self.assertIn(
            "## [pr-coordinator] (2)", self.invoke("digest", "--since", "2020-01-01")
        )
        self.assertIn("--since", self.invoke("list", "--since", "invalid", code=2))
        path = Path(self.invoke("dir", "analyze")) / "sample.md"
        path.write_text("---\nuntil: 2026-01-01\n---\n")
        self.assertEqual(
            self.invoke("last", "--kind", "analyze", "--field", "until"), "2026-01-01"
        )
        self.assertEqual(self.invoke("last", code=1), "")
        self.assertFalse((self.root / "notes/improve").exists())

    def test_unfinished_children_and_linked_report_refused(self):
        self.finish(Path(self.invoke("new")))
        with self.lead.authority() as sdk:
            resp = sdk.call(
                "seat.bind",
                {
                    "parent": "lead",
                    "role": "coordinator",
                    "seat": "lane",
                    "execution": "e2",
                    "identity": "scheduler",
                    "lane": "work",
                },
            )
            self.assertEqual(resp.exit_code, 0, resp)
        self.assertEqual(self.done(1)["code"], "seat.active_children")
        link = Path(self.invoke("dir", "sessions")) / "link.md"
        link.symlink_to(self.root / "config/config.jsonc")
        self.assertEqual(self.done(1)["code"], "reports.linked_path")
