import asyncio
import unittest
from unittest import mock

import discord

import spinback.bot as botmod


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
    def run_scan(self, message, config=CONFIG):
        botmod._anti_link_warning_cooldown.clear()
        with (
            mock.patch.object(botmod.bot, "database", mock.Mock(config=mock.Mock(return_value=config))),
            mock.patch.object(botmod, "settings", mock.Mock(owner_id=0)),
        ):
            asyncio.run(botmod._scan_link_message(message))

    def test_deletes_an_outside_link_and_warns(self):
        channel = fake_channel()
        message = FakeMessage(fake_member(), channel, "join https://evil.example/now")
        self.run_scan(message)
        self.assertTrue(message.deleted)
        self.assertIn("external links are not allowed", channel.sent[0][0][0])

    def test_staff_can_post_links(self):
        message = FakeMessage(fake_member(admin=True), fake_channel(), "https://evil.example")
        self.run_scan(message)
        self.assertFalse(message.deleted)

    def test_off_means_off(self):
        message = FakeMessage(fake_member(), fake_channel(), "https://evil.example")
        self.run_scan(message, {**CONFIG, "anti_links_enabled": 0})
        self.assertFalse(message.deleted)


if __name__ == "__main__":
    unittest.main()
