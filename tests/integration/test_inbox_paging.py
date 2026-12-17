"""Exercise printed inbox commands and watch previews on disposable fleets."""

import unittest
from unittest.mock import patch

from aos.core.api import encode
from aos.plugins.inbox import watch_page
from aos.plugins.inbox.paging import PAGE_BYTES
from tests.integration import test_domain_commands, test_seats_mail


class PrintedCommands(unittest.TestCase):
    setUp = test_domain_commands.DomainCommands.setUp
    execute = test_domain_commands.DomainCommands.execute

    def follow(self, command):
        self.assertTrue(command.startswith("aos inbox "))
        # Offline fixtures supply the identity installed launchers infer.
        return self.execute("--as d d1 " + command.removeprefix("aos "))

    def test_follow_overlay_then_originals(self):
        self.execute("seat bind d --execution d1 --role director --identity lead")
        inbox = "--as d d1 inbox "
        for name in ("z", "x", "a"):
            self.execute(inbox + f"send {name} --target d --subject plan")
        first = self.execute(inbox + "list --limit 1 --chronological")
        self.assertEqual(first["items"][0]["message"], "z")
        self.execute(inbox + "send alert --target d --subject stop --priority urgent")
        self.execute(inbox + "send late --target d --subject progress")
        page = first
        for name in ("alert", "x", "a"):
            page = self.follow(page["next_command"])
            self.assertEqual([i["message"] for i in page["items"]], [name])
        self.assertIsNone(page["next_command"])
        read = self.follow(page["items"][0]["read_command"])
        self.assertEqual(self.follow(read["ack_command"])["messages"], ["a"])


class InboxPages(unittest.TestCase):
    setUp = test_seats_mail.Seats.setUp
    bind = test_seats_mail.Seats.bind
    ok = test_seats_mail.Seats.ok
    session = test_seats_mail.Seats.session

    def send(self, message, priority="normal"):
        self.ok(
            self.lead,
            "inbox.send",
            {
                "target": "ops",
                "message": message,
                "subject": "p" * 64,
                "body": "private",
                "priority": priority,
            },
        )

    def page(self, **kwargs):
        return self.ok(self.lane, "inbox.list", kwargs)

    def test_bounds_and_binding(self):
        for i in range(35):
            self.send(f"m{i:063}")
        page = self.page(limit=50, priority="normal")
        self.assertEqual(page["total"], 35)
        self.assertGreater(page["omitted"], 0)
        self.assertLessEqual(len(encode(page)), PAGE_BYTES)
        self.assertEqual(page["end"], "END INBOX")
        self.assertNotIn(b"private", encode(page))
        cursor = page["after"]
        params = {"after": cursor, "limit": 50, "priority": "normal"}
        for actor, change in [
            (self.other, {}),
            (self.lane, {"order": "chronological"}),
            (self.lane, {"priority": "urgent"}),
            (self.lane, {"after": "!"}),
        ]:
            result = actor.call("inbox.list", params | change)
            self.assertEqual(result.code, "inbox.invalid_cursor")
            self.assertNotIn("--after", result.data["next"]["cmd"])
        self.assertEqual(
            self.page(**params)["items"][0]["sequence"], len(page["items"]) + 1
        )

    def test_cursor_rejected_on_successor_execution(self):
        self.send("one")
        self.send("two")
        after = self.page(limit=1)["after"]
        test_seats_mail.Seats.begin(self)
        self.ok(self.lead, "handoff.disable", test_seats_mail.Seats.disable(self))
        successor = test_seats_mail.Seats.successor(self, "new")
        refused = successor.call("inbox.list", {"limit": 1, "after": after})
        self.assertEqual(refused.code, "inbox.invalid_cursor")
        self.assertTrue(refused.data["next"]["cmd"].startswith("aos inbox list "))

    def test_shared_preview_and_frozen_age(self):
        with patch("aos.core.engine.time_ns", return_value=1_000_000):
            self.send("l", "low")
            self.send("n")
            self.send("u", "urgent")
            first = self.page(limit=1)
            self.assertEqual(first["items"][0]["message"], "u")
        second = self.page(limit=1, after=first["after"])
        self.assertEqual(second["items"][0]["message"], "n")
        page = self.page(pending_only=True)
        self.assertEqual([i["message"] for i in page["items"]], ["u", "l", "n"])
        self.assertEqual(page["items"][1]["priority"], "low")
        self.assertEqual(watch_page(self.lane.state.db, self.lane.caller), page)
        self.ok(self.lane, "inbox.read", {"message": "u"})
        self.assertEqual(watch_page(self.lane.state.db, self.lane.caller)["urgent"], 0)
