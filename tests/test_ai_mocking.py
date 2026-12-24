import asyncio
import json
import os
import tempfile
import unittest
from unittest import mock

import discord

import cards
from spinback.ai.assistant import SYSTEM_PROMPT, TicketAssistant, parse_reply
from test_ai import FakeChannel, make_db, msg, open_ticket, settings


def fake_member(*, member_id=7, admin=False, top=1):
    member = mock.MagicMock(spec=discord.Member)
    member.id = member_id
    member.bot = False
    member.display_name = "Player7"
    member.mention = f"<@{member_id}>"
    member.guild_permissions = mock.Mock(administrator=admin, moderate_members=False)
    member.top_role = top
    member.roles = []
    member.timeout = mock.AsyncMock()
    return member


def fake_guild(player, *, can_time_out=True):
    me = mock.Mock(guild_permissions=mock.Mock(moderate_members=can_time_out), top_role=10)
    guild = mock.Mock(id=1, owner_id=999, me=me)
    guild.get_member = mock.Mock(return_value=player)
    guild.get_channel = mock.Mock(return_value=None)
    player.guild = guild
    return guild


def mocking_answer(*args):
    return parse_reply(
        json.dumps(
            {
                "reply": "I'm here to help when you're ready.",
                "needs_staff": False,
                "staff_summary": "",
                "suggested_priority": "normal",
                "mocking_bot": True,
            }
        )
    )


class MockingTests(unittest.TestCase):
    def run_respond(self, player, *, can_time_out=True, env=None):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings())

            async def reply(guild, ticket_row, history):
                return mocking_answer()

            assistant.reply_for = reply
            channel = FakeChannel([msg(7, "lol this AI is trash")], row["channel_id"])
            channel.guild = fake_guild(player, can_time_out=can_time_out)
            channel.mention = "#ticket"
            with mock.patch.dict(os.environ, env or {}):
                self.assertTrue(asyncio.run(assistant.respond(channel, row)))
            return cards.words(channel.sent[0][1])

    def test_prompt_keeps_the_ai_on_rust(self):
        self.assertIn("Only talk about Rust", SYSTEM_PROMPT)
        self.assertIn("mocking_bot", SYSTEM_PROMPT)

    def test_reply_reads_the_mocking_flag(self):
        self.assertTrue(mocking_answer().mocking_bot)
        self.assertFalse(parse_reply('{"reply": "hi", "mocking_bot": "yes"}').mocking_bot)
        self.assertFalse(parse_reply("plain text").mocking_bot)

    def test_first_mock_is_a_warning(self):
        player = fake_member()
        text = self.run_respond(player)
        player.timeout.assert_not_awaited()
        self.assertIn("Warning 1 of 3", text)

    def test_player_who_mocks_the_ai_is_timed_out(self):
        player = fake_member()
        text = self.run_respond(player, env={"AI_MOCK_WARNINGS": "0"})
        player.timeout.assert_awaited_once()
        self.assertEqual(player.timeout.await_args.args[0].total_seconds(), 600)
        self.assertIn("got a timeout of 10 minutes", text)

    def test_timeout_length_comes_from_railway_variable(self):
        player = fake_member()
        self.run_respond(player, env={"AI_MOCK_TIMEOUT_MINUTES": "30", "AI_MOCK_WARNINGS": "0"})
        self.assertEqual(player.timeout.await_args.args[0].total_seconds(), 1800)

    def test_zero_turns_timeouts_off(self):
        player = fake_member()
        text = self.run_respond(player, env={"AI_MOCK_TIMEOUT_MINUTES": "0", "AI_MOCK_WARNINGS": "0"})
        player.timeout.assert_not_awaited()
        self.assertNotIn("timeout", text)

    def test_admins_and_higher_roles_are_never_timed_out(self):
        for player in (fake_member(admin=True), fake_member(top=50)):
            text = self.run_respond(player, env={"AI_MOCK_WARNINGS": "0"})
            player.timeout.assert_not_awaited()
            self.assertNotIn("timeout", text)

    def test_no_timeout_without_the_permission(self):
        player = fake_member()
        self.run_respond(player, can_time_out=False, env={"AI_MOCK_WARNINGS": "0"})
        player.timeout.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
