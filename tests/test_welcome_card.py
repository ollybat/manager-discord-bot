import asyncio
import unittest
from types import SimpleNamespace
from unittest import mock

import discord

from spinback.community import welcomer


class WelcomeCardTests(unittest.TestCase):
    def test_card_reads_like_the_design(self):
        text = welcomer.welcome_text("<@1>", 3175, {"rules_channel": 9}, website="https://site.example")
        self.assertIn("Hey <@1>, you are the **3175th** member to join our server!", text)
        self.assertIn("📋 **Read the Rules**", text)
        self.assertIn("<#9>", text)
        self.assertIn("[Visit the SpinBack website](https://site.example)", text)
        self.assertIn("[Gem Shop](https://site.example/store)", text)
        self.assertNotIn("Link Your Account", text)

    def test_optional_channels_add_lines(self):
        text = welcomer.welcome_text("<@1>", 2, {"link_channel": 4, "panel_channel": 5})
        self.assertIn("2nd", text)
        self.assertIn("<#4>", text)
        self.assertIn("<#5>", text)
        self.assertIn("server rules to get started", text)  # no rules channel: no dead link

    def test_only_the_welcome_channel_is_needed(self):
        channel = mock.MagicMock(spec=discord.TextChannel)
        guild = SimpleNamespace(get_channel=lambda channel_id: channel if channel_id == 1 else None)
        self.assertEqual(welcomer.missing(guild, {"welcome_channel": 1}), [])
        self.assertTrue(welcomer.missing(guild, {"welcome_channel": None}))
        self.assertTrue(welcomer.missing(guild, {"welcome_channel": 2}))
        self.assertTrue(welcomer.missing(guild, None))

    def test_send_pings_only_the_new_member(self):
        sent = []
        channel = mock.MagicMock(spec=discord.TextChannel)
        channel.name = "welcome"

        async def send(**kwargs):
            sent.append(kwargs)

        channel.send = send
        member = SimpleNamespace(id=1, mention="<@1>")
        guild = SimpleNamespace(id=8, member_count=10, get_channel=lambda channel_id: channel)
        member.guild = guild
        database = SimpleNamespace(config=lambda guild_id: {"welcome_channel": 3})
        with (
            mock.patch.object(welcomer.logo, "attach_logo", lambda *a, **k: None),
            mock.patch.object(welcomer.logo, "logo_file", lambda *a, **k: None),
        ):
            asyncio.run(welcomer.send_welcome(SimpleNamespace(user=None, database=None), database, member))
        self.assertEqual(sent[0]["content"], "<@1>")
        self.assertEqual(sent[0]["embed"].title, "Welcome to SpinBack!")
        self.assertFalse(sent[0]["allowed_mentions"].everyone)


if __name__ == "__main__":
    unittest.main()
