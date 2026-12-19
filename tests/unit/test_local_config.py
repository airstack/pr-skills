import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from aos.core import jsonc, layout


class ConsumerConfig(unittest.TestCase):
    def test_comments_and_commas(self):
        self.assertEqual(
            jsonc.loads(r"""{
            // URL with comment characters
            "a": ["https://example.test/*tag*/", "07", true, null,],
            "b": "a\n\"//", /* keep */
        }"""),
            {"a": ["https://example.test/*tag*/", "07", True, None], "b": 'a\n"//'},
        )
        for raw in (
            "[1/*gap*/2]",
            "[,]",
            "{,}",
            "[1,,]",
            '{"x":NaN}',
            "[1e999]",
            '{"x":1,"\\u0078":2}',
            "[]/*",
            '"unterminated',
            '"\n"',
            " " * 65537,
        ):
            with self.subTest(raw=raw[:40]), self.assertRaises(ValueError):
                jsonc.loads(raw)

    def test_invalid_roots_give_policy_errors(self):
        from aos.core.api import Refused
        from aos.plugins.protocol.pages import required
        from aos.plugins.runtime.policy import read

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / ".aos/config/config.jsonc"
            target.parent.mkdir(parents=True)
            for raw in ("null", "[]", "true", "1"):
                target.write_text(raw)
                with self.assertRaisesRegex(Refused, "protocol.invalid_policy"):
                    required(root, "owner")
                with self.assertRaisesRegex(Refused, "runtime.invalid_policy"):
                    read(root / ".aos", "config.jsonc")

    def test_bootstrap(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {}, clear=True),
        ):
            root = Path(tmp)
            (root / ".env").mkdir()
            self.assertEqual(layout.directory(root), ".aos")
            marker = root / ".aos.env"
            marker.write_text("# test\nAOS_DIR = tools/aos\n")
            self.assertEqual(layout.directory(root), "tools/aos")
            for bad in (
                "",
                "/foo",
                "../foo",
                "a/.git",
                "foo//bar",
                "$HOME",
                "'abc'",
                "foo\nAOS_DIR=bar",
            ):
                marker.write_text("AOS_DIR=" + bad)
                with self.assertRaises(ValueError):
                    layout.directory(root)
            os.environ["AOS_DIR"] = "selected"
            self.assertEqual(layout.directory(root), "selected")
            (root / "selected").symlink_to(root)
            with self.assertRaises(ValueError):
                layout.directory(root)
            del os.environ["AOS_DIR"]
            marker.unlink()
            marker.symlink_to(root / ".env")
            with self.assertRaises(ValueError):
                layout.directory(root)
