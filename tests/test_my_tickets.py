import asyncio
import os
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

from spinback.core.utils import utcnow
from spinback.tickets import reply_tracker
from spinback.tickets.service import TicketService
from test_ai import FakeChannel, make_db, open_ticket


class ReplyTrackerTests(unittest.TestCase):
    def test_who_spoke_last(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            self.assertIsNone(reply_tracker.waiting_since(database, row["ticket_id"]))
            start = utcnow() - timedelta(minutes=30)
            reply_tracker.player_wrote(database, row, start)
            self.assertEqual(reply_tracker.waiting_since(database, row["ticket_id"]), start)
            reply_tracker.staff_wrote(database, row, start + timedelta(minutes=5))
            self.assertIsNone(reply_tracker.waiting_since(database, row["ticket_id"]))

    def test_nudge_once_per_player_message_and_only_when_claimed(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database, claimed_by=50)
            now = utcnow()
            reply_tracker.player_wrote(database, row, now - timedelta(minutes=90))
            with mock.patch.dict(os.environ, {"CLAIMED_NUDGE_MINUTES": "60"}):
                self.assertAlmostEqual(reply_tracker.due_for_nudge(database, row, now), 90, delta=1)
                reply_tracker.mark_nudged(database, row, now)
                self.assertIsNone(reply_tracker.due_for_nudge(database, row, now + timedelta(hours=1)))
                # the player writes again: a new nudge can come once it has waited long enough
                reply_tracker.player_wrote(database, row, now + timedelta(minutes=1))
                self.assertIsNone(reply_tracker.due_for_nudge(database, row, now + timedelta(minutes=30)))
                self.assertIsNotNone(reply_tracker.due_for_nudge(database, row, now + timedelta(minutes=70)))
            with mock.patch.dict(os.environ, {"CLAIMED_NUDGE_MINUTES": "0"}):
                self.assertIsNone(reply_tracker.due_for_nudge(database, row, now + timedelta(hours=5)))
            unclaimed = open_ticket(database, ticket_id="ZZ", owner_id=8)
            reply_tracker.player_wrote(database, unclaimed, now - timedelta(hours=3))
            self.assertIsNone(reply_tracker.due_for_nudge(database, unclaimed, now))

    def test_service_pings_only_the_claimer(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database, claimed_by=50)
            reply_tracker.player_wrote(database, row, utcnow() - timedelta(hours=2))
            channel = FakeChannel([])
            service = TicketService(database)
            self.assertTrue(asyncio.run(service.nudge_claimer(channel, database.ticket(row["ticket_id"]))))
            self.assertFalse(asyncio.run(service.nudge_claimer(channel, database.ticket(row["ticket_id"]))))
            text, kwargs = channel.sent[0]
            self.assertIn("<@50>", text)
            self.assertEqual([user.id for user in kwargs["allowed_mentions"].users], [50])

    def test_my_tickets_lists_waiting_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            now = utcnow()
            answered = open_ticket(database, ticket_id="A1", claimed_by=50, owner_id=1)
            short = open_ticket(database, ticket_id="B2", claimed_by=50, owner_id=2)
            long = open_ticket(database, ticket_id="C3", claimed_by=50, owner_id=3)
            reply_tracker.player_wrote(database, answered, now - timedelta(hours=1))
            reply_tracker.staff_wrote(database, answered, now - timedelta(minutes=50))
            reply_tracker.player_wrote(database, short, now - timedelta(minutes=10))
            reply_tracker.player_wrote(database, long, now - timedelta(minutes=80))
            rows = [database.ticket(t) for t in ("A1", "B2", "C3")]
            lines = reply_tracker.my_tickets_lines(database, rows, now)
            self.assertEqual([line.split("`")[1] for line in lines], ["C3", "B2", "A1"])
            self.assertTrue(lines[0].startswith("💬") and lines[2].startswith("✅"))


if __name__ == "__main__":
    unittest.main()
