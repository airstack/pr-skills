"""Unit tests for aos.observe.hints (spec §7 director hints)."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from aos.observe import hints


def _write_cap(path, payload, mode=0o600):
    with open(path, "wb") as f:
        f.write(json.dumps(payload).encode())
    os.chmod(path, mode)


def _valid_payload(**overrides):
    base = {
        "schema": 1,
        "source": "4ab23a26-e334-40f2-9db4-413fa3804974",
        "repo": "airship",
        "as_of": int(time.time()) - 12,
        "coverage": "partial",
        "commands": ["problems", "pr", "trace"],
    }
    base.update(overrides)
    return base


class HintsEnabledTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.root = Path(self.tmp) / "repo"
        self.root.mkdir()
        git = self.root / ".git"
        git.mkdir()
        self.aos_dir = git / "aos"
        self.aos_dir.mkdir()
        self.cap = self.aos_dir / hints._CAP_FILE
        self.uuid = "4ab23a26-e334-40f2-9db4-413fa3804974"

        self._patches = [
            patch(
                "aos.native.accounts.directories",
                return_value=(str(self.root / ".git"), str(self.root / ".git")),
            ),
            patch("aos.core.local_config.primary", return_value=self.root),
            patch(
                "aos.core.local_config.settings",
                return_value={"AOS_TELEMETRY": "shadow"},
            ),
            patch("aos.observe.inspection.source", return_value=self.uuid),
            patch("shutil.which", return_value="/usr/bin/pr-telemetry"),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        import shutil as _shutil

        _shutil.rmtree(self.tmp)

    def _attach(self, data=None, **extra):
        if data is None:
            data = {"work": [{"pr": 203, "title": "fix"}], "attention": [], **extra}
        hints.attach(self.root, data)
        return data

    # --- enabled/disabled ---

    def test_disabled_no_telemetry_field(self):
        with patch(
            "aos.core.local_config.settings",
            return_value={"AOS_TELEMETRY": "off"},
        ):
            data = {}
            hints.attach(self.root, data)
            self.assertNotIn("telemetry", data)

    def test_enabled_adds_telemetry(self):
        _write_cap(self.cap, _valid_payload())
        data = self._attach()
        self.assertIn("telemetry", data)

    # --- capability file states ---

    def test_missing_file_unavailable(self):
        data = self._attach()
        tel = data["telemetry"]
        self.assertEqual(tel["freshness"], "unavailable")
        self.assertEqual(tel["next"], ["aos", "events", "status"])

    def test_shared_file_unavailable(self):
        payload = _valid_payload()
        _write_cap(self.cap, payload, 0o640)
        self.assertEqual(
            hints._read_cap(self.cap.parent, payload["source"])["freshness"],
            "unavailable",
        )

    def test_symlink_unavailable(self):
        target = Path(self.tmp) / "real.json"
        _write_cap(target, _valid_payload())
        self.cap.symlink_to(target)
        data = self._attach()
        self.assertEqual(data["telemetry"]["freshness"], "unavailable")

    def test_too_large_incompatible(self):
        with open(self.cap, "wb") as f:
            f.write(b"x" * 4097)
        os.chmod(self.cap, 0o600)
        data = self._attach()
        self.assertEqual(data["telemetry"]["freshness"], "incompatible")

    def test_invalid_json_incompatible(self):
        with open(self.cap, "wb") as f:
            f.write(b"{not valid json}")
        os.chmod(self.cap, 0o600)
        data = self._attach()
        self.assertEqual(data["telemetry"]["freshness"], "incompatible")

    def test_wrong_schema_incompatible(self):
        _write_cap(self.cap, _valid_payload(schema=2))
        data = self._attach()
        self.assertEqual(data["telemetry"]["freshness"], "incompatible")

    def test_missing_field_incompatible(self):
        payload = _valid_payload()
        del payload["repo"]
        _write_cap(self.cap, payload)
        data = self._attach()
        self.assertEqual(data["telemetry"]["freshness"], "incompatible")

    def test_wrong_source_incompatible(self):
        _write_cap(
            self.cap, _valid_payload(source="00000000-0000-0000-0000-000000000000")
        )
        data = self._attach()
        self.assertEqual(data["telemetry"]["freshness"], "incompatible")

    def test_invalid_repo_incompatible(self):
        _write_cap(self.cap, _valid_payload(repo="bad repo!"))
        data = self._attach()
        self.assertEqual(data["telemetry"]["freshness"], "incompatible")

    def test_invalid_coverage_value_incompatible(self):
        _write_cap(self.cap, _valid_payload(coverage="unknown_value"))
        data = self._attach()
        self.assertEqual(data["telemetry"]["freshness"], "incompatible")

    # --- source matching ---

    def test_missing_source_cannot_identify_collector(self):
        with patch("aos.observe.inspection.source", return_value=None):
            _write_cap(self.cap, _valid_payload(source="any-uuid"))
            data = self._attach()
            self.assertEqual(data["telemetry"]["freshness"], "incompatible")

    # --- as_of=0 ---

    def test_as_of_zero_unavailable(self):
        _write_cap(self.cap, _valid_payload(as_of=0, coverage="unavailable"))
        data = self._attach()
        tel = data["telemetry"]
        self.assertEqual(tel["freshness"], "unavailable")
        self.assertIsNone(tel["age_seconds"])
        self.assertEqual(tel["next"], ["aos", "events", "status"])

    # --- age boundaries ---

    def test_age_12_fresh(self):
        now = time.time()
        with patch("time.time", return_value=now):
            _write_cap(self.cap, _valid_payload(as_of=int(now) - 12))
            data = self._attach(
                {"work": [{"pr": 203, "title": "fix"}], "attention": []}
            )
        tel = data["telemetry"]
        self.assertEqual(tel["freshness"], "fresh")
        self.assertEqual(tel["coverage"], "partial")
        self.assertIsInstance(tel["age_seconds"], int)

    def test_age_120_still_fresh(self):
        now = time.time()
        with patch("time.time", return_value=now):
            _write_cap(self.cap, _valid_payload(as_of=int(now) - 120))
            data = self._attach()
        self.assertEqual(data["telemetry"]["freshness"], "fresh")

    def test_age_121_stale(self):
        now = time.time()
        with patch("time.time", return_value=now):
            _write_cap(self.cap, _valid_payload(as_of=int(now) - 121))
            data = self._attach()
        tel = data["telemetry"]
        self.assertEqual(tel["freshness"], "stale")
        self.assertGreaterEqual(tel["age_seconds"], 121)
        self.assertEqual(tel["next"], ["aos", "events", "status"])

    def test_stale_preserves_coverage(self):
        now = time.time()
        with patch("time.time", return_value=now):
            _write_cap(
                self.cap, _valid_payload(as_of=int(now) - 200, coverage="complete")
            )
            data = self._attach()
        tel = data["telemetry"]
        self.assertEqual(tel["freshness"], "stale")
        self.assertEqual(tel["coverage"], "complete")

    # --- future skew ---

    def test_future_skew_clamped_within_tolerance(self):
        now = time.time()
        with patch("time.time", return_value=now):
            _write_cap(self.cap, _valid_payload(as_of=int(now) + 1))
            data = self._attach()
        tel = data["telemetry"]
        self.assertEqual(tel["freshness"], "fresh")
        self.assertEqual(tel["age_seconds"], 0)

    def test_future_skew_beyond_tolerance_incompatible(self):
        now = time.time()
        with patch("time.time", return_value=now):
            _write_cap(self.cap, _valid_payload(as_of=int(now) + 3))
            data = self._attach()
        self.assertEqual(data["telemetry"]["freshness"], "incompatible")

    # --- next action selection ---

    def test_single_failed_trace_prefers_trace_command(self):
        _write_cap(self.cap, _valid_payload(commands=["problems", "pr", "trace"]))
        data = self._attach({"trace": "K7m2X9qa", "work": [], "attention": []})
        self.assertEqual(
            data["telemetry"]["next"],
            ["pr-telemetry", "trace", "airship", "K7m2X9qa"],
        )

    def test_invalid_alias_skips_to_pr(self):
        _write_cap(self.cap, _valid_payload(commands=["problems", "pr", "trace"]))
        data = self._attach(
            {
                "trace": "toolong!!",
                "work": [{"pr": 203, "title": "fix"}],
                "attention": [],
            }
        )
        self.assertEqual(
            data["telemetry"]["next"],
            ["pr-telemetry", "pr", "airship", "203"],
        )

    def test_json_report_and_text_report_route_to_same_pr(self):
        _write_cap(self.cap, _valid_payload())
        for field in ("rows", "work"):
            data = self._attach({field: [{"pr": 203}], "attention": []})
            self.assertEqual(
                data["telemetry"]["next"], ["pr-telemetry", "pr", "airship", "203"]
            )

    def test_single_pr_work(self):
        _write_cap(self.cap, _valid_payload(commands=["problems", "pr", "trace"]))
        data = self._attach({"work": [{"pr": 203, "title": "fix"}], "attention": []})
        self.assertEqual(
            data["telemetry"]["next"],
            ["pr-telemetry", "pr", "airship", "203"],
        )

    def test_multiple_work_items_problems(self):
        _write_cap(self.cap, _valid_payload(commands=["problems", "pr", "trace"]))
        data = self._attach(
            {
                "work": [{"pr": 1, "title": "a"}, {"pr": 2, "title": "b"}],
                "attention": [],
            }
        )
        self.assertEqual(
            data["telemetry"]["next"],
            ["pr-telemetry", "problems", "airship"],
        )

    def test_no_work_items_problems(self):
        _write_cap(self.cap, _valid_payload(commands=["problems", "pr", "trace"]))
        data = self._attach({"work": [], "attention": []})
        self.assertEqual(
            data["telemetry"]["next"],
            ["pr-telemetry", "problems", "airship"],
        )

    def test_single_attention_pr(self):
        _write_cap(self.cap, _valid_payload(commands=["problems", "pr"]))
        data = self._attach(
            {"attention": [{"pr": 99, "id": "x", "summary": "s", "priority": 0}]}
        )
        self.assertEqual(
            data["telemetry"]["next"],
            ["pr-telemetry", "pr", "airship", "99"],
        )

    # --- command not advertised ---

    def test_pr_command_not_advertised_falls_to_problems(self):
        _write_cap(self.cap, _valid_payload(commands=["problems", "trace"]))
        data = self._attach({"work": [{"pr": 203, "title": "fix"}], "attention": []})
        self.assertEqual(
            data["telemetry"]["next"],
            ["pr-telemetry", "problems", "airship"],
        )

    def test_no_matching_commands_null_next(self):
        _write_cap(self.cap, _valid_payload(commands=[]))
        data = self._attach({"work": [{"pr": 203, "title": "fix"}], "attention": []})
        self.assertIsNone(data["telemetry"]["next"])

    # --- absent executable ---

    def test_absent_executable_null_next(self):
        with patch("shutil.which", return_value=None):
            _write_cap(self.cap, _valid_payload())
            data = self._attach(
                {"work": [{"pr": 203, "title": "fix"}], "attention": []}
            )
        self.assertIsNone(data["telemetry"]["next"])

    # --- no mutation of unrelated data ---

    def test_telemetry_excluded_from_other_fields(self):
        _write_cap(self.cap, _valid_payload())
        data = {
            "work": [{"pr": 203, "title": "fix"}],
            "attention": [],
            "coverage": "On demand.",
            "warnings": [],
        }
        hints.attach(self.root, data)
        self.assertIn("work", data)
        self.assertEqual(data["coverage"], "On demand.")
        self.assertEqual(data["warnings"], [])

    # --- errors swallowed ---

    def test_exceptions_do_not_propagate(self):
        with patch("aos.observe.hints._attach", side_effect=RuntimeError("boom")):
            data = {}
            hints.attach(self.root, data)
        self.assertNotIn("telemetry", data)


class OutputTelemetryTest(unittest.TestCase):
    def test_fresh_partial_text(self):
        from aos.core.output import _telemetry_line

        hint = {
            "coverage": "partial",
            "freshness": "fresh",
            "age_seconds": 12,
            "next": ["pr-telemetry", "pr", "airship", "203"],
        }
        result = _telemetry_line(hint)
        self.assertIn("Telemetry", result)
        self.assertIn("partial", result)
        self.assertIn("12s old", result)
        self.assertIn("Investigate", result)
        self.assertIn("pr-telemetry pr airship 203", result)

    def test_stale_text(self):
        from aos.core.output import _telemetry_line

        hint = {
            "coverage": "partial",
            "freshness": "stale",
            "age_seconds": 150,
            "next": ["aos", "events", "status"],
        }
        result = _telemetry_line(hint)
        self.assertIn("stale", result)
        self.assertIn("150s old", result)
        self.assertIn("Diagnose", result)
        self.assertIn("aos events status", result)

    def test_unavailable_no_age(self):
        from aos.core.output import _telemetry_line

        hint = {
            "coverage": "unavailable",
            "freshness": "unavailable",
            "age_seconds": None,
            "next": ["aos", "events", "status"],
        }
        result = _telemetry_line(hint)
        self.assertIn("unavailable", result)
        self.assertNotIn("None", result)

    def test_null_next_no_action_line(self):
        from aos.core.output import _telemetry_line

        hint = {
            "coverage": "partial",
            "freshness": "fresh",
            "age_seconds": 10,
            "next": None,
        }
        result = _telemetry_line(hint)
        self.assertNotIn("Investigate", result)
        self.assertNotIn("Diagnose", result)

    def test_render_strips_telemetry_from_generic_lines(self):
        from aos.core.output import render

        value = {
            "attention": [],
            "work": [],
            "coverage": "On demand.",
            "warnings": [],
            "conflicts": [],
            "telemetry": {
                "coverage": "partial",
                "freshness": "fresh",
                "age_seconds": 5,
                "next": ["pr-telemetry", "problems", "airship"],
            },
        }
        result = render("report", value)
        self.assertIn("Telemetry", result)
        self.assertNotIn("telemetry:", result.lower().replace("telemetry ·", ""))

    def test_render_watch_rename_and_telemetry(self):
        from aos.core.output import render

        value = {
            "pending": [{"id": "x"}],
            "status": "timeout",
            "telemetry": {
                "coverage": "complete",
                "freshness": "fresh",
                "age_seconds": 8,
                "next": None,
            },
        }
        result = render("watch", value)
        self.assertIn("fleet_pending", result)
        self.assertIn("Telemetry", result)
        self.assertNotIn("telemetry:", result.lower().replace("telemetry ·", ""))
