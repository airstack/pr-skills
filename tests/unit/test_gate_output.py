from unittest import TestCase

from aos.plugins.landing.gates import green


class GateOutput(TestCase):
    def test_runner_final_record(self):
        for line in ("OK", "PASS", "OK — 3 checks passed", "PASS — verified"):
            self.assertTrue(green(f"log\nRESULT: {line}\n".encode()))
        for line in (
            "OKAY",
            "OK — ",
            "FAILED",
            "LOCAL-PASS",
            "INSTRUMENT",
            "OK\nfailed",
        ):
            self.assertFalse(green(f"RESULT: {line}".encode()))
