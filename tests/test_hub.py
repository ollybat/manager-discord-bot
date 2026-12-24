"""The player hub behind /hub, /mytickets and /status (spinback/community/hub.py)."""

import asyncio
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace

import cards
from spinback.brand import banners
from spinback.commands import access, player_hub
from spinback.community import hub
from spinback.core.rce import GameServer
from test_account import profile
from test_community_start import CommandCase

FRIDAY = datetime(2026, 12, 25, 20, tzinfo=UTC)
UP = GameServer(up=True, players=37, slots=100, queued=0, name="SpinBack 6X", next_wipe=FRIDAY)


class HubCase(CommandCase):
    modules = (player_hub, access)

    def setUp(self):
        super().setUp()
        self.knows(profile(), UP)

    def knows(self, player, server, configured=True):
        """What the game bot answers."""

        async def about_player(_guild_id, _user_id):
            return player

        async def about_server(_guild_id):
            return server

        self.bot.rce = SimpleNamespace(configured=configured, player=about_player, server=about_server)

    async def open(self, page="home"):
        opened = hub.PlayerHub(self.bot, self.server, self.server.player)
        press = self.server.press()
        await opened.show(press, getattr(opened, page))
        return press


class OrderTests(HubCase):
    def test_open_tickets_first_then_the_newest_closed_ones(self):
        for ticket_id, owner, status, opened, closed in (
            ("A", 5, "closed", "2026-12-01", "2026-12-10"),
            ("B", 5, "open", "2026-12-01", None),
            ("C", 6, "open", "2026-12-02", None),
            ("D", 5, "closed", "2026-12-02", "2026-12-12"),
        ):
            with self.db.connect() as db:
                db.execute(
                    "INSERT INTO tickets(ticket_id, guild_id, channel_id, owner_id, issue, region, status, "
                    "opened_at, last_activity_at, closed_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (ticket_id, 1, ord(ticket_id), owner, "general", "eu", status, opened, opened, closed),
                )
        self.assertEqual([row["ticket_id"] for row in self.db.owner_tickets(1, 5)], ["B", "D", "A"])


class HomeTests(HubCase):
    async def test_everything_of_theirs_at_a_glance(self):
        self.server.ticket(issue="billing")
        press = await self.open()
        said = press.words()
        self.assertTrue(press.answers[-1]["ephemeral"])
        self.assertIn("## Kestrel", said)
        self.assertRegex(said, r"\*\*🎫 Tickets\*\*\n1 open")
        self.assertIn("**🎮 Account**\nKestrel Raider (Xbox), Leader of Alpha", said)
        self.assertIn("**🖥️ Game server**\n🟢 37 of 100 players on", said)
        self.assertIn("**📜 Rules**\nDiscord, Game and Store", said)
        self.assertEqual(cards.labels(press.card)[:4], ["Open", "Open", "Open", "Read"])

    async def test_it_opens_with_the_moving_logo(self):
        self.addCleanup(banners.use, None)
        banners.use({"set": 1, "names": {"hub": "Hub", "join": "Welcome"}, "moving": "/spinback-1.gif"})
        self.assertIn("SpinBack, over a lake", (await self.open()).words())

    async def test_every_row_opens_its_page_and_back_again(self):
        card = (await self.open()).card
        for number, (label, words) in enumerate(
            (
                ("Open", "## 🎫 Your tickets"),
                ("Open", "**Gems:** 1,200"),
                ("Open", "## 🖥️ SpinBack 6X"),
                ("Read", "## 💬 Discord rules"),
            )
        ):
            press = await cards.press(
                card, label, self.server.press(), min(number, 2) if label == "Open" else 0
            )
            self.assertIn(words, press.words())
            back = await cards.press(press.card, "Back", self.server.press())
            self.assertIn("## Kestrel", back.words())

    async def test_without_the_game_bot(self):
        self.knows(None, None, configured=False)
        said = (await self.open()).words()
        self.assertNotIn("Account", said)
        self.assertNotIn("Game server", said)
        self.assertIn("**📜 Rules**", said)

    async def test_the_game_bot_is_slow(self):
        async def never(*_ids):
            await asyncio.sleep(5)

        self.bot.rce = SimpleNamespace(configured=True, player=never, server=never)
        with unittest.mock.patch.object(hub.rce, "PATIENCE", 0.01):
            said = (await self.open()).words()
        self.assertIn("**🎮 Account**\nYour gamer tag, clan, Gems, VIP and orders", said)
        self.assertIn("**🖥️ Game server**\nIs it up, and how many are on", said)

    async def test_no_gamer_tag_yet_and_the_server_is_down(self):
        self.knows(profile(linked=False), GameServer(up=False))
        said = (await self.open()).words()
        self.assertIn("**🎮 Account**\nNo gamer tag linked yet", said)
        self.assertIn("**🖥️ Game server**\n🔴 It doesn't answer right now", said)


class TicketTests(HubCase):
    async def test_an_open_ticket_and_who_has_it(self):
        channel = self.server.ticket(issue="billing", claimed_by=50)
        press = await self.open("tickets")
        said = press.words()
        self.assertIn("**🛒 Billing**\n<@50> is helping you", said)
        self.assertIn(channel.jump_url, [item.url for item in cards.items(press.card)])
        self.assertNotIn("What's it about?", said)
        self.assertEqual(cards.items(press.card, cards.BaseSelect), [], "one ticket at a time")

    async def test_waiting_for_staff_and_the_place_in_line(self):
        self.server.ticket(issue="billing", opened=30)
        self.assertRegex((await self.open("tickets")).words(), r"Waiting for staff since <t:\d+:R>")
        for number in (31, 32):
            self.server.join(number, f"Player {number}")
            self.server.ticket_of(number, f"Player {number}", f"T{number}", opened=60)
        self.assertIn("You're number 3 in line", (await self.open("tickets")).words())

    async def test_a_ticket_whose_channel_is_gone_does_not_show(self):
        channel = self.server.ticket(issue="billing")
        self.server.channels.remove(channel)
        self.assertIn("Nothing is open", (await self.open("tickets")).words())

    async def test_closed_ones_can_still_be_rated(self):
        self.server.ticket(
            issue="billing", status="closed", closed_at="2026-12-20T10:00:00+00:00", close_reason="*Fixed*"
        )
        press = await self.open("tickets")
        self.assertIn(r"**🛒 Billing**, closed <t:", press.words())
        self.assertIn(r"\*Fixed\*", press.words())
        press = await cards.press(press.card, "Rate it", self.server.press())
        self.assertIn("How did we do?", press.words())
        self.assertEqual(cards.labels(press.card), ["1", "2", "3", "4", "5", "Back"])
        rated = await cards.press(press.card, "5", self.server.press())
        self.assertIn("Thank you!", rated.words())
        press = await cards.press(press.card, "Back", self.server.press())
        self.assertNotIn("Rate it", cards.labels(press.card))
        self.assertIn("⭐⭐⭐⭐⭐", press.words())

    async def test_opening_one_from_here(self):
        press = await self.open("tickets")
        self.assertIn("Nothing is open", press.words())
        press = await cards.pick(press.card, ["billing"], self.server.press())
        self.assertEqual(press.response.modal.title, "Open a ticket: Billing")


class StatusTests(HubCase):
    async def test_up(self):
        said = (await self.open("status")).words()
        self.assertIn("## 🖥️ SpinBack 6X", said)
        self.assertIn("🟢 **Online:** 37 of 100 players", said)
        self.assertNotIn("Queue", said)
        self.assertIn("**Next wipe:** <t:1798228800:F>, <t:1798228800:R>", said)
        self.assertIn("```\nSpinBack 6X\n```", said)

    async def test_full(self):
        self.knows(profile(), GameServer(up=True, players=100, slots=100, queued=1, name="SpinBack 6X"))
        said = (await self.open("status")).words()
        self.assertIn("**Queue:** 1 player", said)
        self.assertNotIn("Next wipe", said)

    async def test_down(self):
        self.knows(profile(), GameServer(up=False, name="SpinBack 6X", next_wipe=FRIDAY))
        said = (await self.open("status")).words()
        self.assertIn("🔴 **No answer.** It may be restarting or wiping", said)
        self.assertIn("**Next wipe:**", said)

    async def test_an_older_game_bot_says_less(self):
        self.knows(profile(), GameServer(up=True, players=1))
        said = (await self.open("status")).words()
        self.assertIn("## 🖥️ The game server", said)
        self.assertIn("🟢 **Online:** 1 player", said)
        self.assertNotIn("How to join", said)

    async def test_nobody_knows(self):
        self.knows(profile(), None)
        press = await self.open("status")
        self.assertIn("The game bot doesn't answer", press.words())
        self.assertEqual(cards.labels(press.card), ["Back"])


class CommandTests(HubCase):
    async def test_each_opens_its_page_in_private(self):
        for command, words in (
            (player_hub.hub, "## Kestrel"),
            (player_hub.mytickets, "## 🎫 Your tickets"),
            (player_hub.status, "## 🖥️ SpinBack 6X"),
        ):
            press = await self.use(command, by=self.server.player)
            self.assertIn(words, press.words())
            self.assertTrue(press.answers[-1]["ephemeral"])
            self.assertEqual(command.parameters, [])


if __name__ == "__main__":
    unittest.main()
