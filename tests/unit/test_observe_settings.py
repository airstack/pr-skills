"""Unit tests for aos.observe.settings — version_tuple and snapshot."""

import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aos.observe.settings import snapshot, version_tuple


class VersionTuple(unittest.TestCase):
    def test_stable_versions(self):
        self.assertEqual(version_tuple("0.9.0"), (0, 9, 0, 3, 0))
        self.assertEqual(version_tuple("1.0.0"), (1, 0, 0, 3, 0))
        self.assertEqual(version_tuple("10.20.300"), (10, 20, 300, 3, 0))
        self.assertEqual(version_tuple("0.0.0"), (0, 0, 0, 3, 0))

    def test_v_prefix(self):
        self.assertEqual(version_tuple("v0.9.0"), (0, 9, 0, 3, 0))
        self.assertEqual(version_tuple("v1.2.3"), (1, 2, 3, 3, 0))

    def test_rc(self):
        self.assertEqual(version_tuple("0.9.0-rc.20"), (0, 9, 0, 2, 20))
        self.assertEqual(version_tuple("v0.9.0-rc.20"), (0, 9, 0, 2, 20))
        self.assertEqual(version_tuple("0.9.0rc20"), (0, 9, 0, 2, 20))
        self.assertEqual(version_tuple("0.9.0.rc.1"), (0, 9, 0, 2, 1))
        self.assertEqual(version_tuple("0.9.0RC1"), (0, 9, 0, 2, 1))

    def test_rc_spellings_are_equivalent(self):
        self.assertEqual(version_tuple("0.9.0rc20"), version_tuple("v0.9.0-rc.20"))
        self.assertEqual(version_tuple("0.9.0-rc.19"), version_tuple("0.9.0rc19"))

    def test_alpha(self):
        self.assertEqual(version_tuple("0.9.0a1"), (0, 9, 0, 0, 1))
        self.assertEqual(version_tuple("0.9.0alpha1"), (0, 9, 0, 0, 1))
        self.assertEqual(version_tuple("0.9.0-a.3"), (0, 9, 0, 0, 3))
        self.assertEqual(version_tuple("0.9.0.alpha.2"), (0, 9, 0, 0, 2))

    def test_beta(self):
        self.assertEqual(version_tuple("0.9.0b2"), (0, 9, 0, 1, 2))
        self.assertEqual(version_tuple("0.9.0beta2"), (0, 9, 0, 1, 2))
        self.assertEqual(version_tuple("0.9.0-b.4"), (0, 9, 0, 1, 4))

    def test_stage_ordering(self):
        alpha = version_tuple("0.9.0a1")
        beta = version_tuple("0.9.0b1")
        rc = version_tuple("0.9.0rc1")
        stable = version_tuple("0.9.0")
        self.assertLess(alpha, beta)
        self.assertLess(beta, rc)
        self.assertLess(rc, stable)

    def test_rc_revision_ordering(self):
        self.assertLess(version_tuple("0.9.0-rc.19"), version_tuple("0.9.0-rc.20"))
        self.assertLess(version_tuple("0.9.0-rc.20"), version_tuple("0.9.0-rc.21"))

    def test_build_suffix_stripped(self):
        self.assertEqual(version_tuple("0.9.0+build.1"), (0, 9, 0, 3, 0))
        self.assertEqual(version_tuple("0.9.0-rc.20+local"), (0, 9, 0, 2, 20))

    def test_none_for_invalid(self):
        self.assertIsNone(version_tuple(None))
        self.assertIsNone(version_tuple(123))
        self.assertIsNone(version_tuple(""))
        self.assertIsNone(version_tuple("not-a-version"))
        self.assertIsNone(version_tuple("1.2"))
        self.assertIsNone(version_tuple("1.2.3.4"))
        self.assertIsNone(version_tuple("1.2.3-dev.5"))
        self.assertIsNone(version_tuple("1.2.3.post1"))
        self.assertIsNone(version_tuple("1.2.3-snapshot"))

    def test_whitespace_stripped(self):
        self.assertEqual(version_tuple("  0.9.0  "), (0, 9, 0, 3, 0))


class Snapshot(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        subprocess.run(
            ["git", "init", "-q", str(self.root)],
            check=True,
            capture_output=True,
        )

    def _write_config(self, lines, filename="config.local.jsonc"):
        config_dir = self.root / ".aos/config"
        config_dir.mkdir(parents=True, exist_ok=True)
        import json

        values = dict(line.split("=", 1) for line in lines)
        if "AOS_EVENT_TAG" in values:
            data = {"telemetry": {"eventTag": values["AOS_EVENT_TAG"].strip('"')}}
        else:
            (config_dir / "config.local.jsonc").write_text(
                '{"machine":{"alias":"builder-1"}}'
            )
            data = {"repository": "org/app"}
        (config_dir / filename).write_text(json.dumps(data))

    def test_returns_four_tuple(self):
        result = snapshot(self.root)
        self.assertIsInstance(result, tuple)
        self.assertEqual(len(result), 4)

    def test_directory_is_path_under_aos(self):
        directory, _, _, _ = snapshot(self.root)
        self.assertIsInstance(directory, Path)
        self.assertEqual(directory.name, "aos")

    def test_resource_keys(self):
        _, resource, _, _ = snapshot(self.root)
        self.assertIn("aos_version", resource)
        self.assertIn("skills_version", resource)
        self.assertIn("event_tag", resource)
        self.assertIn("machine", resource)
        self.assertIn("repository", resource)

    def test_default_event_tag_when_absent(self):
        _, resource, _, _ = snapshot(self.root)
        self.assertEqual(resource["event_tag"], "default")
        self.assertNotIn("warning", resource)

    def test_valid_event_tag(self):
        self._write_config(['AOS_EVENT_TAG="review-v2"'])
        _, resource, _, _ = snapshot(self.root)
        self.assertEqual(resource["event_tag"], "review-v2")
        self.assertNotIn("warning", resource)

    def test_event_tag_max_length(self):
        tag = "a" * 64
        self._write_config([f'AOS_EVENT_TAG="{tag}"'])
        _, resource, _, _ = snapshot(self.root)
        self.assertEqual(resource["event_tag"], tag)

    def test_event_tag_too_long_produces_unknown(self):
        tag = "a" * 65
        self._write_config([f'AOS_EVENT_TAG="{tag}"'])
        _, resource, _, _ = snapshot(self.root)
        self.assertEqual(resource["event_tag"], "unknown")
        self.assertEqual(resource["warning"], "config.invalid_event_tag")

    def test_invalid_event_tag_produces_unknown(self):
        self._write_config(['AOS_EVENT_TAG="bad tag!"'])
        _, resource, _, _ = snapshot(self.root)
        self.assertEqual(resource["event_tag"], "unknown")
        self.assertEqual(resource.get("warning"), "config.invalid_event_tag")

    def test_event_tag_allowed_chars(self):
        for tag in ("dots.ok", "under_score", "hyphen-ok", "Mix3d.Val_ue-1"):
            with self.subTest(tag=tag):
                self._write_config([f'AOS_EVENT_TAG="{tag}"'])
                _, resource, _, _ = snapshot(self.root)
                self.assertEqual(resource["event_tag"], tag)

    def test_machine_and_repository_from_config(self):
        self._write_config(
            ['AOS_MACHINE_ALIAS="builder-1"', 'AOS_REPOSITORY="org/app"'],
            filename="config.jsonc",
        )
        _, resource, _, _ = snapshot(self.root)
        self.assertEqual(resource["machine"], "builder-1")
        self.assertEqual(resource["repository"], "org/app")

    def test_machine_and_repository_absent(self):
        _, resource, _, _ = snapshot(self.root)
        self.assertIsNone(resource["machine"])
        self.assertIsNone(resource["repository"])

    def test_context_keys(self):
        _, _, context, _ = snapshot(self.root)
        for key in (
            "participant",
            "role",
            "skill",
            "lane",
            "harness",
            "session",
            "worktree",
        ):
            self.assertIn(key, context)

    def test_context_worktree_is_root(self):
        _, _, context, _ = snapshot(self.root)
        self.assertEqual(context["worktree"], str(self.root))

    def test_local_harness_session_fallback(self):
        for env, expected in [
            ({"CLAUDE_CODE_SESSION_ID": "c"}, ("claude", "c")),
            ({"CODEX_SESSION_ID": "d"}, ("codex", "d")),
            ({"CODEX_THREAD_ID": "e"}, ("codex", "e")),
            ({"CLAUDE_CODE_SESSION_ID": "c", "CODEX_SESSION_ID": "d"}, (None, None)),
            ({"T3CODE_THREAD_ID": "t"}, (None, None)),
            (
                {"CLAUDE_CODE_SESSION_ID": "c", "AOS_SESSION_ID": "explicit"},
                (None, "explicit"),
            ),
            ({"CLAUDE_CODE_SESSION_ID": "bad value"}, (None, None)),
        ]:
            with self.subTest(env=env), patch.dict(os.environ, env, clear=True):
                context = snapshot(self.root)[2]
                self.assertEqual((context["harness"], context["session"]), expected)

    def test_context_from_env(self):
        env_patch = {
            "AOS_PUBLIC_AGENT": "alice",
            "AOS_SKILL": "pr-reviewer",
            "AOS_PUBLIC_HARNESS": "claude",
            "AOS_SESSION_ID": "sess-abc123",
        }
        with patch.dict(os.environ, env_patch):
            _, _, context, _ = snapshot(self.root)
        self.assertEqual(context["participant"], "alice")
        self.assertEqual(context["role"], "pr-reviewer")
        self.assertEqual(context["harness"], "claude")
        self.assertEqual(context["session"], "sess-abc123")

    def test_context_skill_and_lane_are_none(self):
        _, _, context, _ = snapshot(self.root)
        self.assertIsNone(context["skill"])
        self.assertIsNone(context["lane"])

    def test_levels_empty_by_default(self):
        clean = {k: v for k, v in os.environ.items() if not k.startswith("AOS_LOG")}
        with patch.dict(os.environ, clean, clear=True):
            _, _, _, levels = snapshot(self.root)
        self.assertEqual(levels.get("default", "off"), "off")

    def test_levels_from_aos_log_level(self):
        with patch.dict(os.environ, {"AOS_TELEMETRY_LOG_LEVEL": "debug"}):
            _, _, _, levels = snapshot(self.root)
        self.assertEqual(levels.get("default"), "debug")

    def test_retired_component_override_ignored(self):
        with patch.dict(
            os.environ, {"AOS_LOG_FORGE": "trace", "AOS_TELEMETRY_LOG_LEVEL": "info"}
        ):
            _, _, _, levels = snapshot(self.root)
        self.assertNotIn("forge", levels)
        self.assertEqual(levels.get("default"), "info")

    def test_levels_reject_uppercase(self):
        with patch.dict(os.environ, {"AOS_TELEMETRY_LOG_LEVEL": "DEBUG"}):
            _, _, _, levels = snapshot(self.root)
        self.assertNotIn("default", levels)

    def test_levels_invalid_value_ignored(self):
        with patch.dict(os.environ, {"AOS_TELEMETRY_LOG_LEVEL": "verbose"}):
            _, _, _, levels = snapshot(self.root)
        self.assertEqual(levels.get("default", "off"), "off")

    def test_levels_all_valid(self):
        for level in ("off", "error", "warn", "info", "debug", "trace"):
            with self.subTest(level=level):
                with patch.dict(os.environ, {"AOS_TELEMETRY_LOG_LEVEL": level}):
                    _, _, _, levels = snapshot(self.root)
                self.assertEqual(levels.get("default"), level)

    def test_no_raise_outside_git(self):
        with TemporaryDirectory() as tmp:
            result = snapshot(Path(tmp))
        self.assertEqual(len(result), 4)

    def test_aos_version_is_string_or_none(self):
        _, resource, _, _ = snapshot(self.root)
        v = resource["aos_version"]
        self.assertTrue(v is None or isinstance(v, str))

    def test_skills_version_absent_without_lock(self):
        _, resource, _, _ = snapshot(self.root)
        self.assertIsNone(resource["skills_version"])

    def test_skills_version_from_lock(self):
        config_dir = self.root / ".aos/config"
        config_dir.mkdir(parents=True, exist_ok=True)
        lock = config_dir / "pr-skills.lock"
        lock.write_text(
            "tag v0.9.0-rc.20\nfile abc123 .agents/skills/pr-protocol/SKILL.md\n"
        )
        _, resource, _, _ = snapshot(self.root)
        self.assertEqual(resource["skills_version"], "v0.9.0-rc.20")


class PatternParity(unittest.TestCase):
    """The hand-written checks replace regular expressions on the native path."""

    def test_event_tag_and_log_component_match_their_patterns(self):
        import random
        import re

        from aos.observe import settings

        tag = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
        component = re.compile(r"[a-z][a-z0-9_]*")
        alphabet = "aZ09._- _\n\u00e9\u0661\u0130\"'"
        rng = random.Random(7)
        samples = ["", "a", "a" * 64, "a" * 65, "9a", "_a", "a\n", "\u00e9", "ab c"]
        samples += [
            "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 6)))
            for _ in range(3000)
        ]
        for value in samples:
            self.assertEqual(settings._tag(value), bool(tag.fullmatch(value)), value)
            self.assertEqual(
                settings._component(value), bool(component.fullmatch(value)), value
            )
