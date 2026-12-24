"""Staff-only channels, the role list and link protection."""

import json
import unittest
from types import SimpleNamespace

import discord

import cards
from server import Role
from spinback.commands import moderation
from spinback.commands import setup as commands
from spinback.community import role_list, start
from spinback.core import background
from spinback.staff import channels, link_guard
from spinback.ui.kit import Refused
from test_community_start import CommandCase


class ChannelTests(CommandCase):
    def test_nobody_but_staff_and_the_bot(self):
        sees = channels.staff_only(self.server, self.db)
        self.assertFalse(sees[self.server.default_role].view_channel)
        self.assertTrue(sees[self.server.me].send_messages)
        for role in self.server.roles_by_key.values():
            self.assertTrue(sees[role].view_channel)

    async def test_a_new_one_is_private(self):
        made = await channels.make(self.server, self.db, "reports", "What players report")
        self.assertFalse(made.overwrites_given[self.server.default_role].view_channel)
        self.server.refuse = discord.Forbidden(SimpleNamespace(status=403, reason="no"), "no")
        with self.assertRaises(Refused) as no:
            await channels.make(self.server, self.db, "reports", "")
        self.assertIn("Manage Channels", no.exception.more)

    def test_a_channel_everybody_can_read_is_refused(self):
        channels.must_be_private(self.server, self.news)
        self.news.can[1] = True
        with self.assertRaises(Refused) as no:
            channels.must_be_private(self.server, self.news)
        self.assertEqual(no.exception.title, "Everybody can read #news")


class RoleListTests(CommandCase):
    modules = (commands,)

    def setUp(self):
        super().setUp()
        robot = Role(80, "Another bot", 9)
        robot.managed = True
        self.server.roles += [robot, Role(81, "VIP", 3)]

    async def test_picking_a_channel_posts_the_list(self):
        press = await self.use(commands.roles_setchannel)
        await cards.pick(press.card, [self.news], self.server.press(self.server.owner))
        said = self.news.words()
        self.assertIn("**<@&15>:** 1 member", said)
        self.assertLess(said.index("<@&15>"), said.index("<@&11>"), "the highest role first")
        self.assertNotIn("<@&80>", said, "a bot's own role isn't for people")
        self.assertNotIn("<@&1>", said)

    async def test_it_follows_the_server_and_what_staff_leave_out(self):
        press = await self.use(commands.roles_setchannel)
        press = await cards.pick(press.card, [self.news], self.server.press(self.server.owner))
        await cards.pick(press.card, [self.server.get_role(81)], self.server.press(self.server.owner), 1)
        await background.settled()
        self.assertNotIn("<@&81>", self.news.words())
        self.server.join(8, "Wren", "moderator")
        await start.refresh(self.bot)
        self.assertIn("**<@&11>:** 2 members", self.news.words())

    def test_a_long_list_still_fits(self):
        self.server.roles += [Role(10**17 + n, f"Role {n}", 1) for n in range(240)]
        said = cards.words(role_list.card(self.bot, self.server))
        self.assertLessEqual(len(said), 4000)
        self.assertRegex(said, r"And \d+ more\.")


class LinkGuardTests(CommandCase):
    modules = (moderation,)

    def owner(self):
        return self.server.press(self.server.owner)

    def config(self, name):
        return self.db.config(1)["anti_links_" + name]

    async def test_switching_it_on_and_what_happens(self):
        press = await self.use(moderation.anti_links)
        self.assertIn("## 🔗 Link protection", press.words())
        press = await cards.press(press.card, "Off", self.owner())
        self.assertEqual(self.config("enabled"), 1)
        self.assertIn("On", cards.labels(press.card))
        press = await cards.pick(press.card, ["delete_warn"], self.owner(), 0)
        self.assertEqual(self.config("action"), "delete_warn")
        press = await cards.pick(press.card, ["60"], self.owner(), 1)
        self.assertEqual(self.config("timeout_minutes"), 60)
        self.assertIn("1 hour", press.words())

    async def test_a_log_needs_a_channel_only_staff_can_read(self):
        press = await self.use(moderation.anti_links)
        press = await cards.pick(press.card, ["delete_log"], self.owner(), 0)
        self.assertIn("Pick a log channel", press.words())
        self.news.can[1] = True
        press = await cards.pick(press.card, [self.news], self.owner(), 2)
        self.assertIn("Everybody can read #news", press.words())
        self.assertIsNone(self.config("log_channel"))
        press = await cards.pick(press.card, [self.server.logs], self.owner(), 2)
        self.assertEqual(self.config("log_channel"), 201)

    async def test_websites_that_are_fine(self):
        press = await self.use(moderation.anti_links)
        press = await cards.press(press.card, "Websites and roles", self.owner())
        form = (await cards.press(press.card, "Change the websites", self.owner())).response.modal
        press = await cards.submit(
            form, {"Websites": "https://www.youtube.com/x\nnonsense here"}, self.owner()
        )
        self.assertIn("nonsense here", press.words())
        self.assertIn(self.config("whitelist_domains"), (None, "[]"), "nothing is saved halfway")
        form = (await cards.press(press.card, "Change the websites", self.owner())).response.modal
        press = await cards.submit(form, {"Websites": "https://www.youtube.com/x\ntwitch.tv"}, self.owner())
        self.assertEqual(json.loads(self.config("whitelist_domains")), ["twitch.tv", "youtube.com"])
        press = await cards.pick(press.card, [self.server.get_role(11)], self.owner())
        self.assertEqual(json.loads(self.config("bypass_roles")), [11])

    async def test_a_missing_permission_is_named(self):
        self.db.upsert_config(1, anti_links_enabled=1, anti_links_timeout_minutes=15)
        press = await self.use(moderation.anti_links)
        self.assertIn("**Manage Messages** and **Time Out Members**", press.words())
        self.server.me.may_everything = True
        press = await self.use(moderation.anti_links)
        self.assertNotIn("Time Out Members", press.words())

    def test_every_time_out_is_one_the_bot_takes(self):
        self.assertTrue(all(0 <= minutes <= 1440 for minutes in link_guard.TIME_OUTS))


if __name__ == "__main__":
    unittest.main()
