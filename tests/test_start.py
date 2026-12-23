"""What the bot does when it comes online: its icons, the banners, and old buttons (spinback/bot.py, client.py)."""

import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import discord

import cards
from server import Server
from spinback import bot as bot_module
from spinback import client
from spinback.community.boards import ClanOffers
from spinback.core.utils import feedback_custom_id, inactivity_custom_id, legacy_custom_id
from test_ai import make_db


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


class AfterARestartTests(unittest.IsolatedAsyncioTestCase):
    """Buttons on messages from before the restart have to work."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = make_db(folder.name)
        self.server = Server(self.db)
        with mock.patch.object(client, "Database", lambda _path: self.db):
            self.bot = client.SpinBackBot()
        self.bot.community_offers = ClanOffers(self.bot)

    def listen(self):
        self.bot.listen()
        self.bot.community_task.cancel()  # it would wait for Discord

    def ids(self):
        return {
            item.custom_id
            for view in self.bot.persistent_views
            for item in view.walk_children()
            if getattr(item, "custom_id", None)
        }

    async def test_every_button_is_listened_to(self):
        self.server.ticket("OPEN0001")
        self.server.ticket("RATE0001", status="closed", closed_at="2026-12-20T10:00:00+00:00")
        with mock.patch.object(self.db, "feedback_pending", return_value=["RATE0001"]):
            self.listen()
        ids = self.ids()
        names = ["ticket:type", "ticket:keep_open", "verify:start", "ai:solved", "ai:staff", "ai:teach"]
        names += [f"ticket:{name}" for name in ("claim", "tools", "get-staff", "close-any", "not-yet")]
        names += [
            f"ticket:{name}" for name in ("urgent", "keep-open", "request-staff", "request-close", "close")
        ]
        for name in names:
            self.assertIn(f"spinback:{name}", ids)
        for name in ("keep", "staff", "close"):
            self.assertIn(inactivity_custom_id(name, "OPEN0001"), ids)
        for stars in range(1, 6):
            self.assertIn(feedback_custom_id(stars, "RATE0001"), ids)

    async def test_buttons_from_before_the_new_name_work_too(self):
        self.listen()
        self.assertIn(legacy_custom_id("spinback:ticket:claim"), self.ids())

    async def test_the_ai_helper_works_with_the_ticket_buttons(self):
        row = self.bot.assistant.buttons("check_in")
        self.assertEqual([button.label for button in row.children], ["Yes, close it", "Not yet"])
        self.assertFalse(self.bot.assistant.is_closing(1))

    async def test_a_panel_that_cannot_be_drawn_is_named_once(self):
        self.db.upsert_config(1, panel_channel=self.server.support.id, panel_message=5)
        self.server.support.refuse = discord.Forbidden(SimpleNamespace(status=403, reason="no"), "no")
        self.bot._connection._guilds = {1: self.server}
        with self.assertLogs("spinback-manager", "WARNING") as logs:
            await self.bot.refresh_panels.coro(self.bot)
            await self.bot.refresh_panels.coro(self.bot)
        self.assertEqual(len(logs.output), 1)
        self.assertIn("I can't post in #support", logs.output[0])


if __name__ == "__main__":
    unittest.main()
