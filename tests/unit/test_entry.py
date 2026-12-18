import os
import unittest
from unittest.mock import patch

from aos.entry import installed_args, native_request


class Entry(unittest.TestCase):
    def test_opaque_boundary(self):
        payload = ["--help", "--as=x", "--repo-root", "--dry-run", "--", "gh"]
        for tool in ("git", "gh"):
            self.assertEqual(
                native_request([tool, *payload]),
                (tool, payload, {"current": False, "dry_run": False, "trace": False}),
            )
            self.assertEqual(
                native_request(["--trace", "--account", "current", "--dry-run", tool]),
                (tool, [], {"current": True, "dry_run": True, "trace": True}),
            )
        for prefix in (["--"], ["--account"], ["--repo-root"], ["pr", "diff"]):
            self.assertIsNone(native_request([*prefix, "git", "status"]))

    @patch.dict(os.environ, {"AOS_SEAT": "seat", "AOS_EXECUTION": ""})
    def test_seat_validation_only_for_managed_calls(self):
        self.assertEqual(native_request(["gh", "status"])[0], "gh")
        with self.assertRaisesRegex(ValueError, "together"):
            installed_args("/checkout", ["fleet", "status"])
