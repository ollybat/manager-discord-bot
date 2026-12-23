"""What the bot does when it comes online: its icons, the banners, and old buttons (spinback/bot.py, client.py)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import discord

import cards
from spinback import bot as bot_module
from spinback import client


class StartTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_icons_are_there_before_the_rules_panel_is_drawn_again(self):
        order = []

        def note(name):
            async def done(*_args):
                order.append(name)

            return done

        guild = SimpleNamespace(id=1)
        rules = SimpleNamespace(
            apply_updates=lambda _id: order.append("new rules"), refresh_panel=note("panel")
        )
        fake = SimpleNamespace(clear_stale_guild_command_copies=note("commands"), guilds=[guild], rules=rules)
        with (
            mock.patch.object(bot_module, "bot", fake),
            mock.patch.object(bot_module, "_ready_once", set()),
            mock.patch.object(bot_module.icons, "ensure", note("icons")),
            mock.patch.object(bot_module.emblem, "ensure", note("emblem")),
        ):
            await bot_module.on_ready()
            await bot_module.on_ready()  # Discord says "ready" again after every reconnect
        self.assertEqual(order, ["commands", "emblem", "icons", "new rules", "panel", "commands"])

    async def test_the_website_is_asked_for_its_banners_every_hour(self):
        loop = client.SpinBackBot.banner_loop
        self.assertEqual(loop.hours, 1)
        with mock.patch.object(client.banners, "refresh", mock.AsyncMock()) as refresh:
            await loop.coro(client.bot)
            refresh.side_effect = RuntimeError("no")
            with self.assertLogs("spinback-manager", "ERROR"):
                await loop.coro(client.bot)
        self.assertEqual(refresh.await_count, 2)

    async def test_an_old_button_gets_an_answer(self):
        press = cards.Press(type=discord.InteractionType.component, data={"custom_id": "long-gone"})
        press.client = SimpleNamespace(persistent_views=[])
        await bot_module.on_interaction(press)
        self.assertIn("This button no longer works", press.words())

    async def test_a_button_that_is_always_there_is_left_to_its_own_code(self):
        press = cards.Press(
            type=discord.InteractionType.component, data={"custom_id": "spinback:verify:start"}
        )
        view = discord.ui.View(timeout=None)
        view.add_item(discord.ui.Button(label="x", custom_id="spinback:verify:start"))
        press.client = SimpleNamespace(persistent_views=[view])
        await bot_module.on_interaction(press)
        self.assertEqual(press.answers, [])


if __name__ == "__main__":
    unittest.main()
