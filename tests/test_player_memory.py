import json
import tempfile
import unittest
from datetime import timedelta

from spinback.ai.assistant import TicketAssistant, TicketHistory
from spinback.ai.player_memory import PlayerHistory, PlayerTicket, for_ai, when
from spinback.core.utils import utcnow
from spinback.tickets.cards import history_lines
from test_ai import make_db, open_ticket, settings


def old_ticket(database, ticket_id, *, days_ago, reason="", owner_id=7):
    open_ticket(database, ticket_id=ticket_id, owner_id=owner_id, claimed_by=42)
    opened = (utcnow() - timedelta(days=days_ago)).isoformat()
    database.update_ticket(ticket_id, status="closed", close_reason=reason)
    with database.connect() as db:
        db.execute("UPDATE tickets SET opened_at=? WHERE ticket_id=?", (opened, ticket_id))


class PlayerMemoryTests(unittest.TestCase):
    def test_history_lists_earlier_tickets_with_how_they_ended(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            old_ticket(database, "OLD00001", days_ago=60, reason="Answered wipe question")
            old_ticket(database, "OLD00002", days_ago=3, reason="Reimbursed AK and kit")
            database.audit(
                1, "OLD00002", 0, "ai_staff_summary", json.dumps({"summary": "Raid at G12, has clip"})
            )
            database.add_ticket_note("OLD00002", 1, 42, "Gave 1 AK, do not reimburse again this wipe")
            database.save_feedback("OLD00002", 1, 7, 5)
            old_ticket(database, "SOMEONE1", days_ago=1, owner_id=99)  # another player
            current = open_ticket(database, ticket_id="NOW00001")

            past = database.player_history(1, 7, exclude=current["ticket_id"])
            self.assertEqual((past.total, past.recent), (2, 1))
            self.assertEqual([t.ticket_id for t in past.tickets], ["OLD00002", "OLD00001"])
            latest = past.tickets[0]
            self.assertEqual(latest.ai_summary, "Raid at G12, has clip")
            self.assertEqual(latest.staff_note, "Gave 1 AK, do not reimburse again this wipe")
            self.assertEqual(latest.score, 5)

            ai_text = for_ai(past)
            self.assertIn("2 earlier tickets, 1 in the last 30 days.", ai_text)
            self.assertIn('closed: "Reimbursed AK and kit"', ai_text)
            self.assertIn("Raid at G12", ai_text)
            self.assertNotIn("do not reimburse", ai_text)  # staff notes stay private

            staff_text = history_lines(past)
            self.assertIn("do not reimburse again", staff_text)
            self.assertIn("<@42>", staff_text)
            self.assertIn("⭐⭐⭐⭐⭐", staff_text)

    def test_first_ticket(self):
        self.assertEqual(for_ai(PlayerHistory()), "")
        self.assertIn("first ticket", history_lines(PlayerHistory()))

    def test_when_reads_like_a_person(self):
        now = utcnow()
        self.assertEqual(when(now.isoformat(), now), "today")
        self.assertEqual(when((now - timedelta(days=1)).isoformat(), now), "yesterday")
        self.assertEqual(when((now - timedelta(days=5)).isoformat(), now), "5 days ago")
        self.assertEqual(when((now - timedelta(days=21)).isoformat(), now), "3 weeks ago")
        self.assertEqual(when((now - timedelta(days=120)).isoformat(), now), "4 months ago")
        self.assertEqual(when("garbage", now), "some time ago")

    def test_ai_prompt_includes_past_tickets(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings())
            history = TicketHistory(
                "Player: help",
                past=for_ai(
                    PlayerHistory([PlayerTicket("A", "base", "EU", "closed", utcnow().isoformat())], 1, 1)
                ),
            )
            prompt = assistant._prompt(None, row, history, "Reply.")
            self.assertIn("<past_tickets>\n1 earlier ticket, 1 in the last 30 days.", prompt)
            empty = assistant._prompt(None, row, TicketHistory("Player: help"), "Reply.")
            self.assertNotIn("<past_tickets>", empty)


if __name__ == "__main__":
    unittest.main()
