"""Pure domain rules, no database or file I/O."""

import unittest

import msgspec

from aos.plugins import Attestation, Directive, decode


class Routing(unittest.TestCase):
    def test_order_identity_survives_lane_edit(self):
        order = Directive(1, 2, "a" * 16)
        edited = msgspec.structs.replace(order, lane="b" * 16)
        self.assertEqual(order.key(), edited.key())
        self.assertNotEqual(order.scope(), edited.scope())

    def test_review_identity_includes_reader_and_plan(self):
        vote = Attestation(7, "a" * 40, "b" * 16, "c" * 16, "LGTM")
        self.assertEqual(decode(msgspec.json.encode(vote)), vote)
        for field in ("reviewer", "plan"):
            other = msgspec.structs.replace(vote, **{field: "d" * 16})
            self.assertNotEqual(vote.key(), other.key())
            self.assertEqual(vote.scope(), other.scope())

    def test_invalid_target_cannot_be_routed(self):
        with self.assertRaises(msgspec.ValidationError):
            decode(
                b'{"type":"board.directive","board":0,"comment":1,"lane":"aaaaaaaaaaaaaaaa"}'
            )
