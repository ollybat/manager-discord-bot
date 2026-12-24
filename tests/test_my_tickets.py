"""Who wrote last in a ticket, and when whoever has it should be reminded (spinback/tickets/reply_tracker.py)."""

import os
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

from spinback.core.utils import utcnow
from spinback.tickets import reply_tracker
from test_ai import make_db, open_ticket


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


if __name__ == "__main__":
    unittest.main()
