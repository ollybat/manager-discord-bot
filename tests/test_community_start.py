"""The community panels keep themselves up to date (spinback/community/start.py), and the commands that open their staff
pages (spinback/commands/community.py)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import discord

import cards
from server import Channel
from spinback.commands import access
from spinback.commands import community as commands
from spinback.community import bounties, clan_offers, posted, start
from spinback.community.rules import RulesService
from spinback.core import background
from spinback.ui import kit
from test_ticket_live import TicketCase, refuse

COMMAND = discord.InteractionType.application_command


class CommunityCase(TicketCase):
    def setUp(self):
        super().setUp()
        for table in (posted.ensure_table, bounties.ensure_table, clan_offers.ensure_table):
            table(self.db)
        self.bot = SimpleNamespace(
            database=self.db,
            tickets=self.service,
            rules=RulesService(self.db),
            rce=SimpleNamespace(configured=False),
            user=self.server.me,
            views=[],
            guilds=[self.server],
            get_guild=lambda guild_id: self.server if guild_id == 1 else None,
        )
        self.bot.add_view = self.bot.views.append
        self.news = Channel(self.server, 210, "news")
        self.server.channels.append(self.news)


class StartTests(CommunityCase):
    async def test_the_buttons_of_every_panel_are_listened_to(self):
        start.listen(self.bot)
        ids = {getattr(item, "custom_id", None) for view in self.bot.views for item in view.walk_children()}
        for name in ("bounty:raided", "clanoffers:request", "clanoffers:list", "account:show"):
            self.assertIn(f"spinback:{name}", ids)
        self.assertTrue(all(view.timeout is None for view in self.bot.views))

    async def test_a_panel_from_before_gets_the_new_look_by_itself(self):
        for name in posted.NAMES:
            old = await self.news.send("the old panel", embed=discord.Embed(title="Old"))
            posted.save(self.db, 1, name, channel_id=210, message_id=old.id)
        await start.refresh(self.bot)
        said = self.news.words()
        for heading in (
            "🔗 Our links",
            "💎 Gems",
            "🛒 Store",
            "🎯 Wanted",
            "🛡️ Clan offers",
            "📜 SpinBack rules",
            "💡 Suggestions",
            "✅ Verification",
            "🏷️ Our roles",
        ):
            self.assertIn(f"## {heading}", said)
        self.assertNotIn("the old panel", said)
        edits = [len(message.edits) for message in self.news.messages]
        await start.refresh(self.bot)
        self.assertEqual([len(message.edits) for message in self.news.messages], edits, "nothing changed")

    async def test_one_panel_that_goes_wrong_does_not_stop_the_others(self):
        old = await self.news.send("old")
        posted.save(self.db, 1, "links", channel_id=210, message_id=old.id)
        posted.save(self.db, 5, "gems", channel_id=1, message_id=1)  # a server the bot left
        with (
            mock.patch.dict(start.DRAWN, {"links": mock.Mock(side_effect=RuntimeError("no"))}),
            self.assertLogs(start.log, "ERROR"),
        ):
            await start.refresh(self.bot)
        self.news.refuse = refuse(403)
        await start.refresh(self.bot)


class CommandCase(CommunityCase):
    """For tests that use a command the way Discord does."""

    modules = (commands, access)

    def setUp(self):
        super().setUp()
        for module in self.modules:
            patched = mock.patch.object(module, "bot", self.bot)
            patched.start()
            self.addCleanup(patched.stop)

    async def use(self, command, by=None):
        press = self.server.press(by or self.server.owner, self.news, type=COMMAND)
        try:
            await command.callback(press)
        except kit.Refused as no:
            await kit.answer(press, no.card())
        await background.settled()
        return press


class CommandTests(CommandCase):
    async def test_every_command_opens_its_page(self):
        for command, words in (
            (commands.panel_links, "## 🔗 The links panel"),
            (commands.panel_gems, "## 💎 The Gems panel"),
            (commands.panel_store, "## 🛒 The store panel"),
            (commands.bounty_list, "No clan has a bounty yet"),
            (commands.bounty_wipe, "## ⌛ A wipe is over"),
            (commands.bounty_claim, "## 🏆 Which clan was raided?"),
            (commands.bounty_remove, "## 🗑️ Which bounty comes off?"),
            (commands.bounty_board, "## 📌 The board"),
            (commands.offers_post, "## 📌 The clan offers panel"),
            (commands.offers_schedule, "## 🕒 Opening times"),
            (commands.offers_requests, "No clan asked"),
        ):
            press = await self.use(command)
            self.assertIn(words, press.words(), command.name)
            self.assertTrue(press.answers[-1]["ephemeral"], command.name)
            self.assertEqual(command.parameters, [], command.name)

    async def test_two_commands_open_a_form(self):
        press = await self.use(commands.bounty_add)
        self.assertEqual(press.response.modal.title, "Put a bounty on a clan")
        given = {"Clan tag": "KOS", "Clan name": "King of Swords", "Reward in £": "20"}
        press = await cards.submit(
            press.response.modal, given, self.server.press(self.server.owner, self.news)
        )
        self.assertIn("✅ **Added** [KOS] King of Swords for £20", press.words())
        self.assertTrue(press.answers[-1]["ephemeral"])
        press = await self.use(commands.offers_list)
        self.assertEqual(press.response.modal.title, "The offer list")

    async def test_moderators_do_not_get_the_settings(self):
        press = await self.use(commands.bounty_list, by=self.server.moderator)
        self.assertNotIn("The board", cards.labels(press.answers[-1]["view"]))
        press = await self.use(commands.offers_requests, by=self.server.moderator)
        self.assertEqual(cards.labels(press.answers[-1]["view"]), ["Last week"])

    async def test_the_account(self):
        press = await self.use(commands.account_command, by=self.server.player)
        self.assertIn("This server isn't connected to the game bot.", press.words())


if __name__ == "__main__":
    unittest.main()
