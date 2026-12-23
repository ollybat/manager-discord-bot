"""Translating between a player and staff, and the place in line."""

import asyncio
import os
import tempfile
import unittest
from datetime import timedelta
from unittest import mock

from spinback.ai.assistant import REPLY_TRANSLATE_PROMPT, TRANSLATE_PROMPT, TicketAssistant
from spinback.core.utils import utcnow
from spinback.tickets.service import TicketService
from test_ai import FakeChannel, make_db, open_ticket


class TranslateTests(unittest.TestCase):
    def test_assistant_uses_the_right_prompts(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database)
            assistant._ask = mock.AsyncMock(return_value="  Hola  ")
            channel = FakeChannel([])
            self.assertEqual(asyncio.run(assistant.translate(channel, row)), "Hola")
            self.assertIs(assistant._ask.call_args.args[0], TRANSLATE_PROMPT)
            asyncio.run(assistant.translate_reply(channel, row, "Thanks, checking now"))
            system, prompt = assistant._ask.call_args.args[:2]
            self.assertIs(system, REPLY_TRANSLATE_PROMPT)
            self.assertIn("<staff_message>\nThanks, checking now\n</staff_message>", prompt)


class QueueTests(unittest.TestCase):
    def test_place_in_line_counts_only_tickets_waiting_for_a_person(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            open_ticket(database, ticket_id="Q1", owner_id=1)
            open_ticket(database, ticket_id="Q2", owner_id=2, claimed_by=50)  # someone is on it
            open_ticket(database, ticket_id="Q3", owner_id=3)
            with database.connect() as db:
                older = (utcnow() - timedelta(minutes=20)).isoformat()
                db.execute("UPDATE tickets SET opened_at=? WHERE ticket_id='Q1'", (older,))
            service = TicketService(database)  # no AI: every unclaimed ticket waits for staff
            self.assertEqual(service.queue_position(database.ticket("Q3")), (2, 2))
            self.assertEqual(service.queue_position(database.ticket("Q1")), (1, 2))
            self.assertIsNone(service.queue_position(database.ticket("Q2")))

    def test_posting_can_be_turned_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            service = TicketService(database)
            channel = FakeChannel([])
            with mock.patch.dict(os.environ, {"QUEUE_POSITION": "0"}):
                self.assertFalse(asyncio.run(service.post_queue_position(channel, row)))
            self.assertEqual(channel.sent, [])
            with mock.patch.dict(os.environ, {"QUEUE_POSITION": "1"}):
                self.assertTrue(asyncio.run(service.post_queue_position(channel, row)))
            self.assertEqual(len(channel.sent), 1)


if __name__ == "__main__":
    unittest.main()
