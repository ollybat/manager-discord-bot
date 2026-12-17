import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from spinback.tickets import feedback_alerts
from test_ai import make_db, open_ticket


def closed_ticket(database):
    row = open_ticket(database, claimed_by=50)
    database.update_ticket(row["ticket_id"], status="closed", closed_by=50, close_reason="Reimbursed the kit")
    return database.ticket(row["ticket_id"])


def fake_client(database):
    channel = mock.MagicMock(spec=feedback_alerts.discord.TextChannel)
    channel.send = mock.AsyncMock()
    guild = SimpleNamespace(id=1, get_channel=lambda _id: channel)
    database.config = lambda _gid: {"logs_channel": 5}
    return SimpleNamespace(get_guild=lambda _id: guild), channel


class FeedbackAlertTests(unittest.TestCase):
    def test_low_rating_alerts_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = closed_ticket(database)
            client, channel = fake_client(database)
            with mock.patch.dict(os.environ, {"FEEDBACK_ALERT_STARS": "2"}):
                self.assertFalse(asyncio.run(feedback_alerts.on_rating(client, database, row, 4)))
                self.assertTrue(asyncio.run(feedback_alerts.on_rating(client, database, row, 1)))
                self.assertFalse(asyncio.run(feedback_alerts.on_rating(client, database, row, 2)))  # once
            card = channel.send.await_args.kwargs["embed"]
            self.assertIn("Low rating", card.title)
            values = " ".join(field.value for field in card.fields)
            self.assertIn("<@50>", values)
            self.assertIn("Reimbursed the kit", values)

    def test_alerts_can_be_turned_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = closed_ticket(database)
            client, channel = fake_client(database)
            with mock.patch.dict(os.environ, {"FEEDBACK_ALERT_STARS": "0"}):
                self.assertFalse(asyncio.run(feedback_alerts.on_rating(client, database, row, 1)))
            channel.send.assert_not_awaited()

    def test_comments_are_saved_trimmed_and_shown(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = closed_ticket(database)
            with self.assertRaises(ValueError):
                feedback_alerts.save_comment(database, row, "   ")
            text = feedback_alerts.save_comment(database, row, "Great   help,\n thanks " + "x" * 600)
            self.assertTrue(text.startswith("Great help, thanks"))
            self.assertEqual(len(text), feedback_alerts.COMMENT_CHARS)
            self.assertEqual(feedback_alerts.get_comment(database, row["ticket_id"]), text)
            card = feedback_alerts.feedback_card(row, 5, text)
            self.assertIn("Player feedback", card.title)
            self.assertIn("Great help", card.fields[-1].value)

    def test_no_logs_channel_is_fine(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = closed_ticket(database)
            self.assertFalse(
                asyncio.run(feedback_alerts.post(None, database, row, feedback_alerts.feedback_card(row, 1)))
            )


if __name__ == "__main__":
    unittest.main()
