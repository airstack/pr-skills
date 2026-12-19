"""Config layers, migration views and scoped CLI diagnostics."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from aos.core import catalog, jsonc
from aos.distribution.defaults import seed
from aos.installed import scoped_request
from aos.native import accounts
from aos.plugins.scoped import config, policy
from aos.plugins.scoped.runtime import compose


class Catalog(unittest.TestCase):
    def test_starter(self):
        starter = catalog.starter()
        catalog.validate(jsonc.loads(starter))
        self.assertTrue(set(catalog.OVERRIDES) <= set(starter.split()))
        self.assertNotIn("managed", starter)
        self.assertEqual(len(catalog.FIELDS), len(catalog.NAMES))

    def test_provider_accounts(self):
        mapping = {"default": "owner", "roles": {"pr-reviewer": "reviewer"}}
        for shape in [mapping, {"github": mapping}]:
            shared = {"forge": {"accounts": shape}}
            self.assertEqual(
                catalog.effective(shared, {}, {})["forge"], shared["forge"]
            )
            with self.assertRaises(ValueError):
                catalog.validate(shared, local=True)
        for bad in [
            {"github": mapping, "roles": {}},
            {"github": {}, "default": "owner"},
            {"github": {"default": "bad login"}},
            {"github": {"roles": {"pr-reviewer": None}}},
            {"github": {"roles": {"pr-reviewer": "bad/login"}}},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                catalog.validate({"forge": {"accounts": bad}})

    def test_doctor_checks_trusted_logins_only(self):
        mapping = {
            "default": "secret-owner",
            "roles": {
                "pr-reviewer": "secret-reader",
                "pr-security-reviewer": "secret-reader",
            },
        }
        for shape in [mapping, {"github": mapping}]:
            shared = {"forge": {"accounts": shape}}
            with (
                patch.object(policy, "trusted", return_value=(".aos", shared)),
                patch.object(
                    accounts,
                    "resolve",
                    side_effect=[
                        {"GH_TOKEN": "secret-token"},
                        accounts.AccountError("secret-reader"),
                    ],
                ) as resolve,
            ):
                warning = policy.trusted_warning(".", ".aos")
                self.assertIn("gh auth status", warning)
                self.assertIn("logins in forge.accounts: 1", warning)
                self.assertNotIn("secret-", warning)
                self.assertEqual(
                    [
                        c.args[0]["forge"]["accounts"]["default"]
                        for c in resolve.call_args_list
                    ],
                    ["secret-owner", "secret-reader"],
                )
                resolve.side_effect = None
                self.assertIsNone(policy.trusted_warning(".", ".aos"))
        with (
            patch.object(policy, "trusted", return_value=(".aos", {})),
            patch.object(accounts, "resolve") as resolve,
        ):
            self.assertIsNone(policy.trusted_warning(".", ".aos"))
            resolve.assert_not_called()

    def test_layer_order(self):
        data = catalog.effective(
            {
                "catalog": {"a": {"aliases": ["m"], "tier": "low"}},
                "telemetry": {"eventTag": "one", "logLevel": "off"},
            },
            {
                "catalog": {"a": {"aliases": []}},
                "telemetry": {"eventTag": "two", "logLevel": "debug"},
            },
            {
                "AOS_TELEMETRY_EVENT_TAG": "three",
                "AOS_SIGNATURE": "ignore",
                "AOS_TEST_BROKER_ENABLED": "true",
            },
        )
        self.assertEqual(data["catalog"]["a"], {"aliases": [], "tier": "low"})
        self.assertEqual(data["telemetry"]["eventTag"], "three")
        self.assertEqual(data["telemetry"]["logLevel"], "debug")
        self.assertFalse(data["testBroker"]["enabled"])
        self.assertNotEqual(data["signatures"]["footer"], "ignore")

    def test_legacy_view_preserves_suppression(self):
        data = catalog.effective(
            {"signatures": {"footer": "", "tagFields": [], "contributors": False}},
            {"telemetry": {"components": {"forge": "trace"}}},
            {},
        )
        values = catalog.settings(data)
        self.assertEqual(values["AOS_SIGNATURE"], "")
        self.assertEqual(values["AOS_TAG_MODEL_FIELDS"], "")
        self.assertEqual(values["AOS_TAG_CONTRIBUTORS"], "no")
        self.assertEqual(values["AOS_LOG_FORGE"], "trace")
        self.assertNotIn("AOS_MERGE_ASIS_CI", values)

    def test_invalid(self):
        for bad in [
            {"schema": True},
            {"schema": 2},
            {"unrecognized": {}},
            {"telemetry": {"components": {"forge": "verbose"}}},
            {"telemetry": {"eventTag": "!"}},
            {"telemetry": {"logLevl": "info"}},
            {"testBroker": {"enabled": 1}},
            {"telemetry.eventTag": "a"},
            {"signatures": {"tagFields": ["password"]}},
            {"managed": {"environment": {"AOS_SIGNATURE": "ignored"}}},
            {"managed": {"environment": {"AOS_UNKNOWN": "abc"}}},
            {"extensions": {"plugins": ["../escape"]}},
            {"watch": {"batch": {"normal": -1}}},
            {"watch": {"timeout": None}},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                catalog.validate(bad)
        with self.assertRaisesRegex(ValueError, "AOS_TELEMETRY_EVENT_TAG"):
            catalog.effective({}, {}, {"AOS_TELEMETRY_EVENT_TAG": ""})

    def test_required_reads_cannot_be_replaced(self):
        data = catalog.effective(
            {"roles": {"merger": {"requiredReads": ["a", "b"]}}},
            {"roles": {"merger": {"requiredReads": ["b", "c"]}}},
            {},
        )
        self.assertEqual(data["roles"]["merger"]["requiredReads"], ["a", "b", "c"])
        with self.assertRaises(ValueError):
            catalog.validate({"roles": {"merger": {"models": ["alias"]}}}, local=True)

    def test_models_and_footer(self):
        catalog.validate(
            {"roles": {"review-reader": {"models": ["@top", "opus"], "effort": "high"}}}
        )
        for bad in [
            {"signatures": {"footer": "{BAD}"}},
            {"signatures": {"footer": "<!--"}},
            {"roles": {"merger": {"effort": "turbo"}}},
            {"roles": {"merger": {"models": []}}},
            {"catalog": {"a": {"aliases": ["b"]}, "b": {}}},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                catalog.validate(bad)

    def test_no_local_policy(self):
        for bad in [
            {"signatures": {"contributors": True}},
            {"forge": {"accounts": {"default": "account"}}},
            {"review": {"require": {}}},
            {"managed": {"environment": {"AOS_MERGE_ASIS_CI": "no"}}},
            {"extensions": {"plugins": []}},
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                catalog.validate(bad, local=True)


class ConfigCLI(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.command = compose(self.root, config.ACTIONS, loader=lambda *_: None)
        seed(self.root)
        self.directory = self.root / ".aos/config"
        self.shared = self.directory / "config.jsonc"
        self.local = self.directory / "config.local.jsonc"
        self.policy = {
            "telemetry": {"eventTag": "deployed"},
            "forge": {"accounts": {"default": "secret-login"}},
        }
        self.trusted = self.enterContext(
            patch.object(accounts, "trusted", return_value=(".aos", self.policy))
        )

    def command_data(self, *args, success=True):
        result = CliRunner().invoke(self.command, ["config", *args, "--json"])
        self.assertEqual(
            result.exit_code == 0, success, (result.output, result.exception)
        )
        return json.loads(result.output)["data"]

    def test_route(self):
        self.assertTrue(scoped_request(["--json", "config", "defaults"]))
        data = self.command_data("defaults")
        self.assertEqual(data["fields"]["telemetry.eventTag"]["default"], "default")

    def test_candidate_and_trusted(self):
        self.shared.write_text(
            '{"telemetry":{"eventTag":"proposed"},"testBroker":{"enabled":true}}'
        )
        self.assertEqual(self.command_data("validate")["candidate"], "valid")
        self.trusted.assert_not_called()
        self.assertEqual(self.command_data("get", "testBroker.enabled")["value"], False)
        self.local.write_text('{"telemetry":{"eventTag":"local"}}')
        os.environ["AOS_TELEMETRY_EVENT_TAG"] = "override"
        info = self.command_data("explain", "telemetry.eventTag")
        self.assertEqual(info["source"], "AOS_TELEMETRY_EVENT_TAG")
        self.assertEqual(
            info["layers"],
            [
                "default",
                "config.jsonc",
                "config.local.jsonc",
                "AOS_TELEMETRY_EVENT_TAG",
            ],
        )
        self.assertEqual(info["value"], "override")

    def test_bad_candidate(self):
        self.shared.write_text('{"review":{"requireSignoff":true}}')
        self.assertEqual(self.command_data("validate")["candidate"], "valid")
        self.local.write_text('{"review":{"requireSignoff":false}}')
        self.command_data("validate", success=False)
        self.local.unlink()
        self.shared.write_text('{"review":{"requireSignoff":"true"}}')
        self.command_data("validate", success=False)
        self.shared.write_text('{\n"schema": invalid}')
        self.assertIn("line 2", self.command_data("validate", success=False)["message"])
        self.shared.write_text('{"review":{"hook_timeout":99}}')
        self.assertIn(
            "hook_timeout", self.command_data("validate", success=False)["message"]
        )
        self.assertTrue(self.command_data("defaults"))

    def test_redaction(self):
        self.local.write_text(
            '{"machine":{"alias":"secret-id","fleetId":"secret-fleet"},'
            '"repository":"secret-repo","instances":{"secret-box":{}}}'
        )
        os.environ["AOS_SIGNATURE"] = "secret-setting"
        for args in [
            ("show",),
            ("explain", "machine.alias"),
            ("explain", "machine.fleetId"),
            ("get", "repository"),
            ("get", "forge.accounts.default"),
        ]:
            for options in [[], ["--json"]]:
                result = CliRunner().invoke(self.command, ["config", *args, *options])
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertNotIn("secret-", result.output)
                self.assertIn("redacted", result.output)
        self.assertIn("AOS_SIGNATURE", self.command_data("show")["ignored_environment"])

    def test_github_redaction(self):
        self.policy["forge"]["accounts"] = {
            "github": {
                "default": "secret-login",
                "roles": {"pr-reviewer": "secret-reader"},
            }
        }
        for args in [
            ("show",),
            ("get", "forge.accounts.github.default"),
            ("explain", "forge.accounts.github.roles"),
        ]:
            output = json.dumps(self.command_data(*args))
            self.assertNotIn("secret-", output)
            self.assertIn("redacted", output)

    def test_no_trust(self):
        self.trusted.return_value = None
        self.assertIn(
            "unavailable", self.command_data("show", success=False)["message"]
        )
        self.assertEqual(self.command_data("validate")["candidate"], "valid")
