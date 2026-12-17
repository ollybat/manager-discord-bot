import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from spinback.staff.hub import ago, collect, hub_embed
from spinback.tickets.service import TicketService
from test_ai import make_db, open_ticket


class StaffHubTests(unittest.TestCase):
    def test_hub_shows_queue_my_tickets_ai_and_ratings(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            waiting = open_ticket(database, ticket_id="WAIT0001")
            mine = open_ticket(database, ticket_id="MINE0001", claimed_by=42, owner_id=8)
            hot = open_ticket(database, ticket_id="HOT00001", claimed_by=99, owner_id=9)
            database.update_ticket(hot["ticket_id"], priority="urgent")
            database.mark_ticket_ai_handed_off(waiting["ticket_id"])
            now = datetime.now(UTC)
            database.audit(1, waiting["ticket_id"], 0, "ai_reply")
            database.audit(1, waiting["ticket_id"], 0, "ai_staff_summary")
            database.audit(1, mine["ticket_id"], 7, "ai_auto_closed")
            database.save_feedback("OLD00001", 1, 5, 4, created_at=now.isoformat())
            tickets = TicketService(database)
            data = collect(database, tickets, 1, 42, now)
            self.assertEqual(data.open_count, 3)
            self.assertEqual([row["ticket_id"] for _, row in data.waiting], ["WAIT0001"])
            self.assertEqual([row["ticket_id"] for row in data.mine], ["MINE0001"])
            self.assertEqual([row["ticket_id"] for row in data.hot], ["HOT00001"])
            self.assertEqual((data.ai_replies, data.ai_closed, data.ai_handovers), (1, 1, 1))
            self.assertEqual((data.rating_average, data.rating_count), (4.0, 1))
            box = hub_embed(SimpleNamespace(name="SpinBack EU", icon=None), data, now)
            text = str(box.to_dict())
            self.assertIn("Waiting longest first", text)
            self.assertIn(f"<#{waiting['channel_id']}>", text)
            self.assertIn("Your tickets", text)
            self.assertIn("4.0/5", text)

    def test_empty_queue_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            now = datetime.now(UTC)
            data = collect(database, TicketService(database), 1, 42, now)
            self.assertIn("Nobody is waiting", str(hub_embed(None, data, now).to_dict()))

    def test_ago(self):
        now = datetime(2026, 12, 17, 12, tzinfo=UTC)
        self.assertEqual(ago(now - timedelta(minutes=5), now), "5m")
        self.assertEqual(ago(now - timedelta(minutes=135), now), "2h 15m")
        self.assertEqual(ago(now - timedelta(days=3), now), "3d")


if __name__ == "__main__":
    unittest.main()
