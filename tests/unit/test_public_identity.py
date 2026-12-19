"""Shared identity and signature templates for AOS comments."""

import unittest
from unittest.mock import patch

from aos.core import catalog
from aos.plugins.scoped.signature import identity, publisher, signed


class PublicIdentity(unittest.TestCase):
    def test_labels(self):
        actor = {
            "skill": "pr-director",
            "agent": "director-1",
            "model": "opus",
            "effort": "high",
        }
        owner = {"skill": "pr-reviewer", "agent": "security-reader"}
        self.assertEqual(
            identity({}, actor)["signature"],
            "– From pr-director | opus on high | director-1",
        )
        self.assertEqual(
            identity({}, owner, reference=True)["signature"],
            "pr-reviewer | security-reader",
        )
        self.assertEqual(identity({}, {"effort": "low"})["signature"], "– From low")
        self.assertEqual(identity({}, {"agent": "unknown"})["signature"], "")
        self.assertEqual(
            identity({}, {"model": "a", "modelSource": "thread"})["signature"],
            "– From a (thread setting)",
        )

    def test_schema_and_privacy(self):
        actor = {
            "agent": "reader",
            "skill": "pr-reviewer",
            "model": "hidden",
            "effort": "high",
            "machine": "private",
            "modelSource": "thread",
            "runtime": "native",
            "harness": "codex",
        }
        settings = {"signatures": {"tagFields": ["effort"]}}
        self.assertEqual(
            identity(settings, actor),
            {
                "skill": "pr-reviewer",
                "agent": "reader",
                "model": None,
                "effort": "high",
                "machine": None,
                "modelSource": None,
                "runtime": None,
                "harness": None,
                "signature": "– From pr-reviewer | high | reader",
            },
        )
        self.assertIsNone(identity({}, actor)["machine"])
        self.assertEqual(
            identity({"signatures": {"tagFields": ["machine"]}}, actor)["machine"],
            "private",
        )
        self.assertEqual(identity(None, actor)["signature"], "")
        self.assertIsNone(identity(None, actor)["model"])
        self.assertIsNone(identity({}, {"agent": "<!--bad-->"})["agent"])

    def test_wrappers(self):
        config = {
            "signatures": {
                "footer": "By {LABEL}",
                "reference": "Owner {LABEL} ({AGENT_ID})",
            }
        }
        catalog.validate(config)
        self.assertEqual(identity(config, {"agent": "a"})["signature"], "By a")
        self.assertEqual(
            identity(config, {"agent": "a"}, True)["signature"], "Owner a (a)"
        )
        for key in ("footer", "reference"):
            with self.assertRaises(ValueError):
                catalog.validate({"signatures": {key: "{SECRET}"}})
            self.assertEqual(
                identity({"signatures": {key: ""}}, {"agent": "a"}, key == "reference")[
                    "signature"
                ],
                "",
            )
        self.assertEqual(signed("body", ""), "body")
        self.assertEqual(signed("body", "footer"), "body\n\nfooter")

    def test_publisher(self):
        with (
            patch("aos.plugins.scoped.context.actor", return_value={}),
            patch(
                "aos.native.t3.public_actor",
                side_effect=lambda person: dict(person, model="opus"),
            ) as hints,
        ):
            self.assertEqual(publisher(None, "board")["signature"], "")
            hints.assert_not_called()
            self.assertEqual(
                publisher({}, "board", "a")["signature"], "– From board | opus | a"
            )
