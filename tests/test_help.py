"""/help: only what somebody may use, in groups, with names that can be pressed, and a search."""

import unittest
from types import SimpleNamespace
from unittest import mock

import discord

import cards
import spinback.bot as bot_module
from spinback.commands import access, guides, help, prefix
from test_community_start import CommandCase

TREE = bot_module.bot.tree


class HelpCase(CommandCase):
    modules = (access, help)

    def setUp(self):
        super().setUp()
        self.bot.tree = TREE
        self.addCleanup(guides.ids.clear)

    async def open(self, who):
        return await self.use(help.help_command, who)


class HelpTests(HelpCase):
    async def test_players_see_theirs_at_once_and_nothing_of_staff(self):
        press = await self.open(self.server.player)
        said = press.words()
        for name in ("/hub", "/reimburse", "/status", "/ticket requestclose"):
            self.assertIn(name, said)
        for name in ("/ban", "/dashboard", "/ticket claim", "/sync"):
            self.assertNotIn(name, said)
        self.assertIn("Report message", said)
        self.assertEqual(cards.items(press.card, discord.ui.Select), [])

    async def test_staff_pick_an_area(self):
        press = await self.open(self.server.moderator)
        areas = [option.label for option in cards.menu(press.card).options]
        self.assertIn("Tickets", areas)
        self.assertNotIn("Set-up", areas)
        press = await cards.pick(press.card, ["moderation"], self.server.press(self.server.moderator))
        self.assertIn("/ban", press.words())
        self.assertNotIn("/anti-links", press.words())
        press = await cards.press(press.card, "Back", self.server.press(self.server.moderator))
        self.assertIn("Tickets", press.words())
        owner = await self.open(self.server.owner)
        self.assertIn("Set-up", [option.label for option in cards.menu(owner.card).options])

    async def test_search(self):
        press = await self.open(self.server.moderator)
        me = self.server.moderator
        form = (await cards.press(press.card, "Search", self.server.press(me))).response.modal
        found = await cards.submit(form, {"What are you looking for?": "/time"}, self.server.press(me))
        self.assertIn("/timeout", found.words())
        self.assertNotIn("/ban", found.words())
        nothing = await cards.submit(form, {"What are you looking for?": "zebra"}, self.server.press(me))
        self.assertIn("Nothing found", nothing.words())
        hidden = await cards.submit(form, {"What are you looking for?": "sync"}, self.server.press(me))
        self.assertIn("Nothing found", hidden.words())

    async def test_names_can_be_pressed_once_discord_gave_their_ids(self):
        guides.learn(
            [
                SimpleNamespace(name="ticket", id=77, type=discord.AppCommandType.chat_input),
                SimpleNamespace(name="Look up", id=78, type=discord.AppCommandType.user),
            ]
        )
        self.assertEqual(guides.mention("ticket claim"), "</ticket claim:77>")
        self.assertEqual(guides.mention("ban"), "`/ban`")
        press = await self.open(self.server.player)
        self.assertIn("</ticket requestclose:77>", press.words())

    async def test_the_typed_commands(self):
        press = await self.open(self.server.moderator)
        press = await cards.press(press.card, "Typed commands", self.server.press(self.server.moderator))
        self.assertIn("!clear [count] [reason]", press.words())
        player = await self.open(self.server.player)
        player = await cards.press(player.card, "Typed commands", self.server.press())
        self.assertIn("!help", player.words())
        self.assertNotIn("!clear", player.words())

    async def test_help_in_the_chat_opens_everyone_their_own(self):
        sent = []

        async def send(view=None, **_more):
            sent.append(view)

        with mock.patch.object(prefix, "bot", self.bot):
            await prefix.prefix_help.callback(SimpleNamespace(send=send))
        press = await cards.press(sent[0], "Show my commands", self.server.press())
        self.assertIn("/hub", press.words())
        self.assertNotIn("/ban", press.words())


class CatalogTests(unittest.TestCase):
    def test_every_command_stands_in_one_section(self):
        listed = [path for section in guides.SECTIONS for path in section.paths]
        self.assertEqual(sorted(listed), sorted(set(listed)))
        entries = guides.catalog(TREE)
        self.assertEqual(set(listed), {entry.path for entry in entries})
        self.assertEqual(set(guides.COMMAND_ACCESS), set(listed))
        for section in guides.SECTIONS:
            for path in section.paths:
                self.assertTrue(section.about or guides.COMMAND_ACCESS[path] in guides.PLAYERS, path)

    def test_no_command_asks_for_options(self):
        for entry in guides.catalog(TREE):
            command = TREE.get_command(entry.path.split()[0])
            if entry.menu or command is None:
                continue
            for part in entry.path.split()[1:]:
                command = command.get_command(part)
            self.assertEqual(command.parameters, [], entry.path)

    def test_every_typed_command_is_listed(self):
        known = {command.name for command in bot_module.bot.commands}
        self.assertEqual({command.name for command in guides.TYPED}, known)
        for command in guides.TYPED:
            self.assertTrue(command.usage.startswith(f"!{command.name}"))
            self.assertIn(command.access, (guides.EVERYONE, guides.STAFF))

    def test_a_section_fits_on_one_card(self):
        guides.learn(
            [
                SimpleNamespace(name=c.name, id=10**18, type=discord.AppCommandType.chat_input)
                for c in TREE.get_commands()
            ]
        )
        self.addCleanup(guides.ids.clear)
        entries = guides.catalog(TREE)
        for section in guides.SECTIONS:
            self.assertLess(len("\n".join(map(guides.line, section.of(entries)))), 3500, section.name)


if __name__ == "__main__":
    unittest.main()
