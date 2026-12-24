import asyncio
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

import cards
from spinback.staff import weekly_report
from test_ai import make_db, open_ticket

MONDAY = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def week_of_tickets(database):
    day = MONDAY - timedelta(days=2)
    for n, issue in enumerate(["base", "base", "store"]):
        ticket_id = f"T{n}"
        open_ticket(database, ticket_id=ticket_id, owner_id=100 + n)
        with database.connect() as db:
            db.execute(
                "UPDATE tickets SET issue=?, opened_at=? WHERE ticket_id=?",
                (issue, day.isoformat(), ticket_id),
            )
    database.update_ticket(
        "T0",
        status="closed",
        closed_at=(day + timedelta(hours=2)).isoformat(),
        close_reason="Base raided offline",
    )
    with database.connect() as db:
        db.execute(
            "INSERT INTO audit_log(guild_id, ticket_id, actor_id, action, metadata, created_at) VALUES (?,?,?,?,?,?)",
            (
                1,
                "T0",
                55,
                "ticket_claimed",
                json.dumps({"new_assignee": 55}),
                (day + timedelta(minutes=30)).isoformat(),
            ),
        )
        db.execute(
            "INSERT INTO audit_log(guild_id, ticket_id, actor_id, action, metadata, created_at) VALUES (?,?,?,?,?,?)",
            (1, "T2", 102, "ai_solved", "{}", (day + timedelta(minutes=5)).isoformat()),
        )
        for action in ("ai_closed", "ai_unlinked"):
            db.execute(
                "INSERT INTO audit_log(guild_id, ticket_id, actor_id, action, metadata, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (1, "T1", 101, action, "{}", (day + timedelta(minutes=6)).isoformat()),
            )
        db.execute(
            "INSERT INTO audit_log(guild_id, ticket_id, actor_id, action, metadata, created_at) VALUES (?,?,?,?,?,?)",
            (
                1,
                "T1",
                0,
                "ai_staff_summary",
                json.dumps({"summary": "Lost a TC to a door bug"}),
                day.isoformat(),
            ),
        )
    database.save_feedback("T0", 1, 100, 4, created_at=(day + timedelta(hours=3)).isoformat())


class WeeklyReportTests(unittest.TestCase):
    def test_week_numbers(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            week_of_tickets(database)
            summary = weekly_report.summarise_week(database, 1, MONDAY)
            self.assertEqual((summary.opened, summary.closed, summary.still_open), (3, 1, 2))
            self.assertEqual((summary.ai_solved, summary.ai_unlinks), (2, 1))
            self.assertEqual(summary.top_staff, [(55, 1)])
            self.assertAlmostEqual(summary.claim_minutes, 30)
            self.assertAlmostEqual(summary.close_minutes, 120)
            self.assertEqual(summary.rating_count, 1)
            self.assertTrue(any("Base raided offline" in topic for topic in summary.topics))
            self.assertTrue(any("door bug" in topic for topic in summary.topics))
            # another server sees nothing
            self.assertTrue(weekly_report.summarise_week(database, 2, MONDAY).empty)

    def test_the_card_with_and_without_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            week_of_tickets(database)
            summary = weekly_report.summarise_week(database, 1, MONDAY)
            said = cards.words(weekly_report.card(summary))
            self.assertNotIn("What players needed", said)
            self.assertIn("**Opened:** 3", said)
            self.assertIn("**Until someone takes it:** 30 minutes", said)
            self.assertIn("🥇 <@55>: 1 ticket", said)
            self.assertIn("**Rating:** 4.0 out of 5, from 1 player", said)
            card = weekly_report.card(summary, "**Top issues**\n- Raids (2)")
            self.assertIn("### 🧠 What players needed\n**Top issues**\n- Raids (2)", cards.words(card))

    def test_a_quiet_week(self):
        summary = weekly_report.WeekSummary(start=MONDAY - timedelta(days=7), end=MONDAY)
        said = cards.words(weekly_report.card(summary))
        self.assertIn("A quiet week", said)
        self.assertNotIn("**Opened:**", said)

    def test_digest_uses_ai_and_survives_failure(self):
        summary = weekly_report.WeekSummary(start=MONDAY, end=MONDAY, topics=["Base", "Store"])
        assistant = SimpleNamespace(available=True, _ask=mock.AsyncMock(return_value="x" * 2000))
        text = asyncio.run(weekly_report.ai_digest(assistant, summary))
        self.assertLessEqual(len(text), weekly_report.DIGEST_CHARS)
        assistant._ask.side_effect = RuntimeError("down")
        self.assertEqual(asyncio.run(weekly_report.ai_digest(assistant, summary)), "")
        self.assertEqual(asyncio.run(weekly_report.ai_digest(None, summary)), "")

    def test_due_only_on_monday_and_once_a_week(self):
        self.assertTrue(weekly_report.is_due(MONDAY))
        self.assertFalse(weekly_report.is_due(MONDAY.replace(hour=3)))
        self.assertFalse(weekly_report.is_due(MONDAY + timedelta(days=1)))
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            week_of_tickets(database)
            channel = mock.MagicMock(spec=weekly_report.discord.TextChannel)
            channel.send = mock.AsyncMock()
            guild = SimpleNamespace(id=1, name="Spin", get_channel=lambda _id: channel)
            database.config = lambda _gid: {"logs_channel": 5}
            bot = SimpleNamespace(guilds=[guild], database=database, assistant=None)
            with mock.patch.dict(os.environ, {"WEEKLY_REPORT": "1"}):
                self.assertEqual(asyncio.run(weekly_report.post_due(bot, MONDAY)), 1)
                self.assertEqual(asyncio.run(weekly_report.post_due(bot, MONDAY + timedelta(hours=1))), 0)
            channel.send.assert_awaited_once()
            self.assertIn("**Opened:** 3", cards.words(channel.send.await_args.kwargs["view"]))
            with mock.patch.dict(os.environ, {"WEEKLY_REPORT": "0"}):
                self.assertFalse(weekly_report.enabled())


if __name__ == "__main__":
    unittest.main()
