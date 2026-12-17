import unittest

from aos.plugins.capture.reader import records
from aos.plugins.capture.report import summarize
from tests.fixtures import SAMPLE


class Capture(unittest.TestCase):
    def test_original_incidents(self):
        result = summarize(records(SAMPLE))
        self.assertEqual(result["directive_candidates"], 2)
        self.assertEqual(result["distinct_lane_targets"], 2)
        self.assertEqual(result["new_attestation_candidates"], 1)
        self.assertEqual(result["diagnostics"]["review_retries"], 1)

    def test_partial_and_repeated_capture(self):
        rows = list(records(SAMPLE))
        result = summarize([None, *reversed(rows), *rows[:-1]])
        self.assertEqual(result["directive_candidates"], 2)
        self.assertEqual(result["new_attestation_candidates"], 1)
        self.assertEqual(result["diagnostics"]["unreadable_or_unsupported"], 1)
        self.assertEqual(summarize(rows[:-1])["calls_without_known_exit"], 1)
