import asyncio
import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

import discord

from spinback.ai.assistant import AssistantReply, TicketAssistant
from test_ai import make_db, open_ticket, settings

NOW = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)


class StrikeStorageTests(unittest.TestCase):
    def test_strikes_count_up_and_reset(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            self.assertEqual(database.ai_strikes(1, 7), 0)
            self.assertEqual(database.add_ai_strike(1, 7, now=NOW), 1)
            self.assertEqual(database.add_ai_strike(1, 7, now=NOW), 2)
            self.assertEqual(database.add_ai_strike(1, 7, now=NOW), 3)
            self.assertEqual(database.add_ai_strike(2, 7, now=NOW), 1)  # another server
            database.reset_ai_strikes(1, 7)
            self.assertEqual(database.ai_strikes(1, 7), 0)

    def test_strike_expires(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            database.add_ai_strike(1, 7, now=NOW)
            database.add_ai_strike(1, 7, now=NOW)
            later = NOW + timedelta(hours=25)
            self.assertEqual(database.add_ai_strike(1, 7, hours=24, now=later), 1)

    def test_log_channel_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            self.assertIsNone(database.ai_settings(1)["log_channel"])
            database.set_ai_settings(1, log_channel=555)
            self.assertEqual(database.ai_settings(1)["log_channel"], 555)
            database.set_ai_settings(1, enabled=False)
            self.assertEqual(database.ai_settings(1)["log_channel"], 555)
            self.assertFalse(database.ai_settings(1)["enabled"])


class FakeMember(SimpleNamespace):
    pass


def player(member_id=7, top=1):
    timeouts = []

    async def timeout(delta, reason=None):
        timeouts.append(delta)

    member = mock.MagicMock(spec=discord.Member)
    member.id = member_id
    member.bot = False
    member.display_name = "Raider"
    member.mention = f"<@{member_id}>"
    member.roles = []
    member.guild = SimpleNamespace(id=1, owner_id=1234)
    member.top_role = top
    member.guild_permissions = SimpleNamespace(administrator=False)
    member.timeout = timeout
    member.timeouts = timeouts
    return member


def channel_for(can_timeout=True, bot_top=10):
    me = SimpleNamespace(
        id=99, top_role=bot_top, guild_permissions=SimpleNamespace(moderate_members=can_timeout)
    )
    guild = SimpleNamespace(id=1, name="SpinBack", owner_id=1234, me=me, get_channel=lambda _id: None)
    return SimpleNamespace(id=55, guild=guild, mention="<#55>")


class StrikeLadderTests(unittest.TestCase):
    def ladder(self, mocks, env=None, member=None, can_timeout=True):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings())
            member = member or player()
            channel = channel_for(can_timeout=can_timeout)
            logged = []

            async def post(guild, db, kind, **card):
                logged.append(kind)
                return True

            notes = []
            with mock.patch.dict(os.environ, env or {}), mock.patch("spinback.ai.ai_log.post", post):
                for _ in range(mocks):
                    notes.append(asyncio.run(assistant.handle_mocker(channel, member, row)))
            return notes, member, logged, database.ai_strikes(1, member.id)

    def test_three_warnings_then_timeout(self):
        notes, member, logged, left = self.ladder(4)
        self.assertIn("⚠️ **Warning 1 of 3:** Please don't make fun of the helper.", notes[0])
        self.assertIn("Warning 2 of 3", notes[1])
        self.assertIn("After 3 warnings you get a timeout of 10 minutes.", notes[2])
        self.assertIn("⏳ **Raider** got a timeout of 10 minutes", notes[3])
        self.assertEqual(member.timeouts, [timedelta(minutes=10)])
        self.assertEqual(left, 0)
        self.assertEqual(logged, ["ai_warning", "ai_warning", "ai_warning", "ai_timeout"])

    def test_staff_are_never_warned(self):
        member = player()
        member.guild_permissions = SimpleNamespace(administrator=True)
        notes, member, logged, left = self.ladder(5, member=member)
        self.assertEqual(notes, [""] * 5)
        self.assertEqual(left, 0)
        self.assertEqual(logged, [])

    def test_timeout_without_permission_keeps_strikes(self):
        notes, member, logged, left = self.ladder(4, can_timeout=False)
        self.assertEqual(member.timeouts, [])
        self.assertEqual(left, 4)
        self.assertEqual(logged[-1], "ai_timeout_failed")
        self.assertIn("Warning 3 of 3", notes[2])

    def test_no_warnings_times_out_at_once(self):
        notes, member, logged, left = self.ladder(1, env={"AI_MOCK_WARNINGS": "0"})
        self.assertEqual(member.timeouts, [timedelta(minutes=10)])
        self.assertEqual(logged, ["ai_timeout"])

    def test_reply_gets_the_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings())

            async def post(*args, **kwargs):
                return True

            answer = AssistantReply(reply="Let's keep it friendly.", mocking_bot=True)
            with mock.patch("spinback.ai.ai_log.post", post):
                out = asyncio.run(assistant._handle_mocking(channel_for(), player(), row, answer))
            self.assertTrue(out.reply.startswith("Let's keep it friendly."))
            self.assertIn("Warning 1 of 3", out.reply)


if __name__ == "__main__":
    unittest.main()
