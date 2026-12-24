import asyncio
import unittest
from unittest import mock

import discord

import cards
import spinback.bot as botmod
from spinback.core.utils import anti_link_config_updates, anti_link_strike


def fake_channel():
    """A text channel that records what is sent, without a gateway."""
    channel = mock.MagicMock(spec=discord.TextChannel)
    channel.id, channel.name, channel.mention, channel.sent = 20, "general", "<#20>", []

    async def send(*args, **kwargs):
        channel.sent.append((args, kwargs))

    channel.send = send
    return channel


def fake_member(admin=False):
    member = mock.MagicMock(spec=discord.Member)
    member.id, member.bot, member.roles, member.mention = 30, False, [], "<@30>"
    member.guild_permissions = discord.Permissions(administrator=admin)
    return member


class FakeMessage:
    def __init__(self, member, channel, content):
        self.id = 99
        self.author = member
        self.channel = channel
        self.content = content
        self.guild = mock.Mock(id=1, owner_id=2)
        self.deleted = False

    async def delete(self):  # the real Message.delete() takes no reason
        self.deleted = True


CONFIG = {
    "anti_links_enabled": 1,
    "anti_links_action": "delete_warn",
    "anti_links_log_channel": None,
    "anti_links_whitelist_domains": "[]",
    "anti_links_bypass_roles": "[]",
    "anti_links_allowed_roles": "[]",
}


class AntiLinkScanTests(unittest.TestCase):
    def setUp(self):
        botmod._anti_link_strikes.clear()
        self.database = mock.Mock()

    def run_scan(self, message, config=CONFIG):
        self.database.config = mock.Mock(return_value=config)
        botmod._anti_link_warning_cooldown.clear()
        with (
            mock.patch.object(botmod.bot, "database", self.database),
            mock.patch.object(botmod, "settings", mock.Mock(owner_id=0)),
        ):
            asyncio.run(botmod._scan_link_message(message))

    def test_deletes_an_outside_link_and_warns(self):
        channel = fake_channel()
        message = FakeMessage(fake_member(), channel, "join https://evil.example/now")
        self.run_scan(message)
        self.assertTrue(message.deleted)
        self.assertIn("links to other places aren't allowed", cards.words(channel.sent[0][1]["view"]))

    def test_staff_can_post_links(self):
        message = FakeMessage(fake_member(admin=True), fake_channel(), "https://evil.example")
        self.run_scan(message)
        self.assertFalse(message.deleted)

    def test_off_means_off(self):
        message = FakeMessage(fake_member(), fake_channel(), "https://evil.example")
        self.run_scan(message, {**CONFIG, "anti_links_enabled": 0})
        self.assertFalse(message.deleted)

    def test_repeat_links_time_the_member_out(self):
        member = fake_member()
        member.top_role = 1
        member.timeout = mock.AsyncMock()
        config = {**CONFIG, "anti_links_timeout_minutes": 15}
        for n in range(3):
            message = FakeMessage(member, fake_channel(), f"https://evil.example/{n}")
            message.guild.me = mock.Mock(
                top_role=5, guild_permissions=discord.Permissions(moderate_members=True)
            )
            self.run_scan(message, config)
            self.assertTrue(message.deleted)
        member.timeout.assert_awaited_once()
        self.assertEqual(member.timeout.await_args.args[0].total_seconds(), 15 * 60)
        self.database.audit.assert_called_once()

    def test_no_timeout_when_it_is_off(self):
        member = fake_member()
        member.timeout = mock.AsyncMock()
        for n in range(4):
            self.run_scan(FakeMessage(member, fake_channel(), f"https://evil.example/{n}"))
        member.timeout.assert_not_awaited()


class StrikeTests(unittest.TestCase):
    def test_strikes_count_inside_the_window_only(self):
        strikes = {}
        self.assertEqual(anti_link_strike(strikes, "a", 0.0, window=60), 1)
        self.assertEqual(anti_link_strike(strikes, "a", 30.0, window=60), 2)
        self.assertEqual(anti_link_strike(strikes, "a", 70.0, window=60), 2)
        anti_link_strike(strikes, "b", 500.0, window=60)
        self.assertNotIn("a", strikes)

    def test_bad_timeout_is_refused(self):
        with self.assertRaises(ValueError):
            anti_link_config_updates(timeout_minutes=5000)
        self.assertEqual(anti_link_config_updates(timeout_minutes=0), {"anti_links_timeout_minutes": 0})


if __name__ == "__main__":
    unittest.main()
