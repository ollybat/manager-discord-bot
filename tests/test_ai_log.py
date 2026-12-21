import asyncio
import tempfile
import unittest
from types import SimpleNamespace

import discord

from spinback.ai import ai_log
from test_ai import make_db


class FakeTextChannel:
    def __init__(self, channel_id, name="x", fail=False):
        self.id = channel_id
        self.name = name
        self.mention = f"<#{channel_id}>"
        self.category = None
        self.sent = []
        self.fail = fail

    async def send(self, **kwargs):
        if self.fail:
            raise discord.HTTPException(SimpleNamespace(status=403, reason="no"), "Missing Access")
        self.sent.append(kwargs)


class FakeGuild:
    def __init__(self, can_create=True):
        self.id = 1
        self.channels = {}
        self.text_channels = []
        self.created = []
        self.default_role = "everyone"
        self.me = "bot"
        self.roles = {501: "staff-role"}
        self.can_create = can_create

    def get_channel(self, channel_id):
        return self.channels.get(channel_id)

    def get_role(self, role_id):
        return self.roles.get(role_id)

    def add(self, channel):
        self.channels[channel.id] = channel
        self.text_channels.append(channel)
        return channel

    async def create_text_channel(self, name, **kwargs):
        if not self.can_create:
            raise discord.Forbidden(SimpleNamespace(status=403, reason="no"), "Missing Permissions")
        self.created.append((name, kwargs))
        return self.add(FakeTextChannel(900 + len(self.created), name))


class AiLogTests(unittest.TestCase):
    def test_ensure_channel_creates_once_and_reuses(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            guild = FakeGuild()
            first = asyncio.run(ai_log.ensure_channel(guild, database))
            second = asyncio.run(ai_log.ensure_channel(guild, database))
            self.assertIs(first, second)
            self.assertEqual(len(guild.created), 1)
            self.assertEqual(guild.created[0][0], "spinback-ai-logs")
            self.assertEqual(database.ai_settings(1)["log_channel"], first.id)

    def test_channel_is_private(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            database.configured_permission_role_ids = lambda guild_id: [501]
            guild = FakeGuild()
            asyncio.run(ai_log.ensure_channel(guild, database))
            overwrites = guild.created[0][1]["overwrites"]
            self.assertFalse(overwrites["everyone"].view_channel)
            self.assertTrue(overwrites["bot"].view_channel)
            self.assertTrue(overwrites["staff-role"].view_channel)

    def test_reuses_a_channel_with_the_same_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            guild = FakeGuild()
            existing = guild.add(FakeTextChannel(77, "spinback-ai-logs"))
            self.assertIs(asyncio.run(ai_log.ensure_channel(guild, database)), existing)
            self.assertEqual(guild.created, [])

    def test_no_permission_to_create_gives_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            self.assertIsNone(asyncio.run(ai_log.ensure_channel(FakeGuild(can_create=False), database)))

    def test_log_falls_back_when_channel_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            guild = FakeGuild()
            logs = guild.add(FakeTextChannel(42))
            database.set_ai_settings(1, log_channel=12345)  # deleted by hand
            with database.connect() as db:
                db.execute("INSERT OR IGNORE INTO guild_config(guild_id) VALUES (1)")
                db.execute("UPDATE guild_config SET logs_channel=42 WHERE guild_id=1")
            self.assertTrue(asyncio.run(ai_log.post(guild, database, "ai_warning", title="Warning 1/3")))
            self.assertEqual(len(logs.sent), 1)
            card = logs.sent[0]["embed"]
            self.assertIn("Warning 1/3", card.title)
            self.assertIn("AI-", card.footer.text)

    def test_post_swallows_discord_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            guild = FakeGuild()
            guild.add(FakeTextChannel(5, fail=True))
            database.set_ai_settings(1, log_channel=5)
            self.assertFalse(asyncio.run(ai_log.post(guild, database, "ai_reply", title="Reply")))

    def test_card_lists_player_and_ticket(self):
        member = SimpleNamespace(id=7, mention="<@7>")
        channel = SimpleNamespace(mention="<#55>")
        card = ai_log.log_card(
            "ai_timeout",
            title="Timed out",
            lines=["**Why:** mocking"],
            ticket_id="AB12",
            member=member,
            channel=channel,
        )
        self.assertIn("<@7>", card.description)
        self.assertIn("`AB12`", card.description)
        self.assertIn("ai_timeout", card.footer.text)


if __name__ == "__main__":
    unittest.main()
