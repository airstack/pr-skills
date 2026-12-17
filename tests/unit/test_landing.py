"""Exercise approval, an uncertain result, and a second PR on the same issue."""

import unittest

from aos.core.api import Actor, Context, Refused
from aos.plugins.landing import inputs, rules, selection

HEAD = "a" * 40
MERGED = "b" * 40


class Landing(unittest.TestCase):
    def setUp(self):
        self.owner = Actor("o", "owner-exec", "owner")
        self.director = Actor("d", "dir-exec", "director")
        self.merger = Actor("m", "run", "merger")
        self.ctx = Context(self.owner, 100, lambda key: (0, None))
        for actor in (self.owner, self.director, self.merger):
            self.ctx.put(
                f"seat/{actor.seat}",
                {
                    "seat": actor.seat,
                    "role": actor.role,
                    "execution": actor.execution,
                    "parent": None if actor == self.director else "d",
                    "active": True,
                },
            )
        self.ctx.put("review/7", {"status": "approved", "owner": "o", "head": HEAD})
        rules.enqueue(self.ctx, inputs.Enqueue(7, HEAD, 42))
        self.ctx.actor = self.director
        rules.claim(self.ctx, inputs.Claim(7, HEAD, "m", "run"))

    def test_renewal_keeps_generation_and_original_commit_deadline(self):
        c = self.ctx
        c.actor = self.merger
        first = inputs.Renew(7, HEAD, 1, after_renewal=0)
        original = c.get(rules.LEASE)
        c.now_ms += 31_000
        c.valid_until_ms = None
        refreshed = rules.renew(c, first)
        self.assertEqual(c.valid_until_ms, original["expires_ms"])
        self.assertEqual(
            refreshed, {"generation": 1, "remaining_ms": 60_000, "renewals": 1}
        )
        current = c.get(rules.LEASE)
        c.now_ms += 35_000
        self.assertEqual(rules.renew(c, first)["remaining_ms"], 25_000)
        self.assertEqual(c.get(rules.LEASE), current)
        c.valid_until_ms = None
        self.assertEqual(
            rules.renew(c, inputs.Renew(7, HEAD, 1, after_renewal=1))["renewals"], 2
        )
        with self.assertRaisesRegex(Refused, "landing.stale_renewal"):
            rules.renew(c, first)
        c.now_ms += 60_000
        with self.assertRaisesRegex(Refused, "landing.expired"):
            rules.renew(c, inputs.Renew(7, HEAD, 1, after_renewal=2))
        selection.remind(c, inputs.Empty())
        c.now_ms -= 5_000
        with self.assertRaisesRegex(Refused, "landing.expired"):
            rules.renew(c, inputs.Renew(7, HEAD, 1, after_renewal=2))

    def test_renewal_rechecks_current_receiver_and_queue_position(self):
        c = self.ctx
        req = inputs.Renew(7, HEAD, 1, after_renewal=0)
        c.actor = Actor("m", "another", "merger")
        with self.assertRaisesRegex(Refused, "landing.wrong_receiver"):
            rules.renew(c, req)
        c.actor = self.merger
        c.put("review/6", c.get("review/7"))
        c.put("landing/pr/6", c.get("landing/pr/7"))
        c.put(selection.QUEUE, [6, 7])
        with self.assertRaisesRegex(Refused, "landing.not_next"):
            rules.renew(c, req)
        self.assertEqual(c.get(rules.LEASE)["renewals"], 0)

    def test_grant_rechecks_controls_review_and_expiry(self):
        self.ctx.actor = self.merger
        begin = inputs.Begin(7, HEAD, 1)
        self.ctx.put("control/pr/7", {"active": True})
        with self.assertRaisesRegex(Refused, "landing.held"):
            rules.begin(self.ctx, begin)
        self.ctx.delete("control/pr/7")
        review = self.ctx.get("review/7")
        self.ctx.put("review/7", {**review, "status": "blocked"})
        with self.assertRaisesRegex(Refused, "landing.review_required"):
            rules.begin(self.ctx, begin)
        self.ctx.put("review/7", review)
        self.ctx.now_ms += rules.DURATION_MS
        with self.assertRaisesRegex(Refused, "landing.expired"):
            rules.begin(self.ctx, begin)
        self.assertEqual(self.ctx.get(rules.LEASE)["phase"], "claimed")

    def test_uncertainty_prevents_regrant_until_verified_then_allows_follow_up(self):
        self.ctx.actor = self.merger
        rules.begin(self.ctx, inputs.Begin(7, HEAD, 1))
        self.ctx.actor = self.director
        self.ctx.now_ms += rules.DURATION_MS
        done = inputs.Reconcile(7, HEAD, 1, "merged", MERGED)
        with self.assertRaisesRegex(Refused, "landing.shutdown_required"):
            rules.reconcile(self.ctx, done)
        self.ctx.put("seat/m", {**self.ctx.get("seat/m"), "active": False})
        with self.assertRaisesRegex(Refused, "landing.evidence_required"):
            rules.reconcile(self.ctx, inputs.Reconcile(7, HEAD, 1, "unknown"))
        with self.assertRaisesRegex(Refused, "landing.busy"):
            rules.claim(self.ctx, inputs.Claim(8, HEAD, "m", "run"))
        rules.reconcile(self.ctx, done)
        self.ctx.actor = self.owner
        with self.assertRaisesRegex(Refused, "landing.already_landed"):
            rules.enqueue(self.ctx, inputs.Enqueue(7, HEAD, 42))
        self.ctx.put(
            "seat/c",
            {"seat": "c", "role": "coordinator", "parent": "d", "active": True},
        )
        self.ctx.put("seat/o", {**self.ctx.get("seat/o"), "parent": "c"})
        self.ctx.put("review/8", self.ctx.get("review/7"))
        rules.enqueue(self.ctx, inputs.Enqueue(8, HEAD, 42))
        self.ctx.put(
            "seat/next",
            {
                **self.ctx.get("seat/m"),
                "seat": "next",
                "active": True,
                "execution": "new",
            },
        )
        self.ctx.actor = self.director
        rules.claim(self.ctx, inputs.Claim(8, HEAD, "next", "new", 1))
        with self.assertRaisesRegex(Refused, "landing.stale_grant"):
            rules.reconcile(self.ctx, done)
        self.assertEqual(self.ctx.get(rules.LEASE)["generation"], 2)
        self.assertIn(("seat/next", "landing.granted", "pr/8"), self.ctx.wakes)


class Queue(unittest.TestCase):
    def setUp(self):
        self.d = Actor("d", "dir", "director")
        self.q = Actor("q", "queue", "queue")
        self.ctx = Context(self.d, 100, lambda key: (0, None))
        for root in (self.d, self.q):
            for name, role, parent, execution in (
                (root.seat, root.role, None, root.execution),
                ("o" + root.seat, "owner", root.seat, "owner-" + root.seat),
                ("m" + root.seat, "merger", root.seat, "merger-" + root.seat),
            ):
                self.ctx.put(
                    "seat/" + name,
                    {
                        "seat": name,
                        "role": role,
                        "execution": execution,
                        "parent": parent,
                        "active": True,
                    },
                )

    def add(self, pr, root="d", *, after=()):
        self.ctx.actor = Actor("o" + root, "owner-" + root, "owner")
        self.ctx.put(
            f"review/{pr}", {"status": "approved", "owner": "o" + root, "head": HEAD}
        )
        rules.enqueue(self.ctx, inputs.Enqueue(pr, HEAD, 100 + pr, after=after))

    def test_fifo_batches_end_at_next_root_and_expired_offer_rotates_only_once(self):
        self.add(4)
        self.add(1)
        self.add(3, "q")
        self.add(2)
        self.add(4)
        c = self.ctx
        c.actor = self.d
        request = inputs.Select(4)
        with self.assertRaisesRegex(Refused, "landing.not_next"):
            rules.claim(c, inputs.Claim(1, HEAD, "md", "merger-d"))
        result = selection.select(c, request)
        self.assertEqual([r["pr"] for r in result["batch"]], [4, 1])
        self.assertEqual(result, selection.select(c, request))
        with self.assertRaisesRegex(Refused, "landing.stale_offer"):
            rules.claim(c, inputs.Claim(4, HEAD, "md", "merger-d"))
        c.now_ms += selection.OFFER_MS
        self.assertEqual(selection.remind(c, inputs.Empty()), {"reminded": True})
        self.assertIn(("seat/q", "landing.reselect", "landing/offer"), c.wakes)
        self.assertEqual(selection.remind(c, inputs.Empty()), {"reminded": False})
        self.assertEqual(selection.ready(c, request)["phase"], "reselect")
        self.assertEqual(selection.select(c, request)["phase"], "other")
        c.actor = self.q
        offer = selection.select(c, request)
        self.assertEqual([r["pr"] for r in offer["batch"]], [3])
        self.assertNotEqual(result["ticket"], offer["ticket"])
        rules.claim(c, inputs.Claim(3, HEAD, "mq", "merger-q", ticket=offer["ticket"]))
        c.now_ms += rules.DURATION_MS
        self.assertEqual(selection.remind(c, inputs.Empty()), {"reminded": True})
        self.assertIn(("seat/q", "landing.expired", rules.LEASE), c.wakes)
        self.assertEqual(selection.select(c, request)["phase"], "expired")
        with self.assertRaisesRegex(Refused, "landing.shutdown_required"):
            rules.release(c, inputs.Release(3, HEAD, 1))
        c.put("seat/mq", {**c.get("seat/mq"), "active": False})
        rules.release(c, inputs.Release(3, HEAD, 1))
        self.assertEqual(selection.ready(c, request)["phase"], "ready")
        self.assertEqual(c.get(rules.LEASE), {"phase": "idle", "generation": 1})

    def test_dependencies_holds_and_main_incident_recheck_before_begin(self):
        self.add(4, after=(1,))
        with self.assertRaisesRegex(Refused, "landing.dependency_cycle"):
            self.add(1, after=(4,))
        self.add(1)
        self.add(2)
        c = self.ctx
        c.actor = self.d
        request = inputs.Select(4)
        self.assertEqual(
            [r["pr"] for r in selection.ready(c, request)["batch"]], [1, 2]
        )
        c.put("control/pr/1", {"active": True})
        self.assertEqual([r["pr"] for r in selection.ready(c, request)["batch"]], [2])
        c.delete("control/pr/1")
        rules.claim(c, inputs.Claim(1, HEAD, "md", "merger-d"))
        selection.incident(c, inputs.Incident(102, 0, True))
        c.actor = Actor("md", "merger-d", "merger")
        with self.assertRaisesRegex(Refused, "landing.main_red"):
            rules.begin(c, inputs.Begin(1, HEAD, 1))
        c.actor = self.d
        with self.assertRaisesRegex(Refused, "landing.stale_incident"):
            selection.incident(c, inputs.Incident(102, 0, False))
        selection.incident(c, inputs.Incident(102, 1, False))
        c.actor = Actor("md", "merger-d", "merger")
        rules.begin(c, inputs.Begin(1, HEAD, 1))
        c.actor = self.d
        c.put("seat/md", {**c.get("seat/md"), "active": False})
        with self.assertRaisesRegex(Refused, "landing.reconcile_required"):
            rules.release(c, inputs.Release(1, HEAD, 1))
        rules.reconcile(c, inputs.Reconcile(1, HEAD, 1, "merged", MERGED))
        c.delete("landing/pr/1")
        self.assertEqual(
            [r["pr"] for r in selection.ready(c, request)["batch"]], [4, 2]
        )
