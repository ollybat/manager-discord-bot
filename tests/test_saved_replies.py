import asyncio
import os
import tempfile
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

from spinback.core.utils import utcnow
from spinback.tickets import saved_replies
from spinback.tickets.service import TicketService
from test_ai import make_db, open_ticket


class SavedReplyTests(unittest.TestCase):
    def test_starters_then_add_replace_and_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            names = [name for name, _ in saved_replies.all_replies(database, 1)]
            self.assertEqual(names, ["All sorted", "Looking into it", "Need more details"])
            saved_replies.save_reply(database, 1, "  Wipe   times ", "Wipes are Thursday 7pm UK.", 9)
            saved_replies.save_reply(database, 1, "wipe times", "Wipes moved to Friday.", 9)  # same name
            self.assertEqual(saved_replies.get_reply(database, 1, "WIPE TIMES"), "Wipes moved to Friday.")
            self.assertTrue(saved_replies.delete_reply(database, 1, "All sorted"))
            # starters are added once: deleting one does not bring it back
            self.assertNotIn("All sorted", [n for n, _ in saved_replies.all_replies(database, 1)])
            self.assertEqual(len(saved_replies.all_replies(database, 2)), 3)  # each server has its own

    def test_limits_and_empty_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            with self.assertRaises(ValueError):
                saved_replies.save_reply(database, 1, "", "text", 9)
            for n in range(saved_replies.MAX_REPLIES - 3):
                saved_replies.save_reply(database, 1, f"Reply {n}", "text", 9)
            with self.assertRaises(ValueError):
                saved_replies.save_reply(database, 1, "One too many", "text", 9)

    def test_fill_puts_in_the_player_and_staff(self):
        self.assertEqual(saved_replies.fill("Hi {player}, {staff} here.", 7, "Max"), "Hi <@7>, Max here.")


class UnclaimedReminderTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"UNCLAIMED_REMINDER_MINUTES": "30"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def run_reminder(self, database, row, *, ai_helping=False, minutes_later=45):
        service = TicketService(database)
        if ai_helping is not None:
            service.assistant = SimpleNamespace(enabled_for=lambda g: True, can_reply=lambda r: ai_helping)
        pings = []

        async def notify(_guild, _channel, _ticket_id, title, more="", **_more):
            pings.append(f"{title}. {more}")
            return True

        service.notify_staff = notify
        now = utcnow() + timedelta(minutes=minutes_later)
        result = asyncio.run(service.remind_unclaimed(SimpleNamespace(id=1), None, row, now=now))
        return result, pings

    def test_one_reminder_when_nobody_takes_a_ticket(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            sent, pings = self.run_reminder(database, row)
            self.assertTrue(sent)
            self.assertIn("It has waited 4", pings[0])
            self.assertEqual(self.run_reminder(database, row)[1], [])  # only once per ticket

    def test_no_reminder_while_ai_helps_claimed_or_early(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            self.assertEqual(
                self.run_reminder(database, open_ticket(database, "A1", owner_id=11), ai_helping=True)[1], []
            )
            self.assertEqual(
                self.run_reminder(database, open_ticket(database, "A2", owner_id=12), minutes_later=10)[1], []
            )
            claimed = open_ticket(database, "A3", claimed_by=42, owner_id=13)
            self.assertEqual(self.run_reminder(database, claimed)[1], [])

    def test_switched_off(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            mock.patch.dict(os.environ, {"UNCLAIMED_REMINDER_MINUTES": "0"}),
        ):
            database = make_db(tmp)
            self.assertEqual(self.run_reminder(database, open_ticket(database))[1], [])


if __name__ == "__main__":
    unittest.main()
