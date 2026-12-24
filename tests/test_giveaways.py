"""Giveaways: starting one, entering, drawing the winners and the staff pages (spinback/community/giveaways.py)."""

import unittest
from datetime import timedelta
from unittest import mock

import discord

import cards
from server import Role
from spinback.commands import community as commands
from spinback.community import giveaways, start
from spinback.core import background
from spinback.core.db import giveaways as stored
from spinback.core.utils import utcnow
from test_community_start import CommandCase
from test_ticket_live import refuse

PRIZE, LASTS, WINNERS, CHANNEL, ROLE = (
    "What can they win?",
    "How long can people enter?",
    "How many winners?",
    "Channel",
    "Ping a role",
)


class GiveawayCase(CommandCase):
    def setUp(self):
        super().setUp()
        self.role = Role(77, "Giveaway pings", 1, mentionable=True)
        self.server.roles.append(self.role)

    async def begin(self, prize="VIP for a month", winners=1, hours=24, role=None):
        """A giveaway that is running in #news; gives back its row."""
        return await giveaways.publish(
            self.bot,
            self.server,
            self.server.owner,
            giveaways.Plan(prize, hours, winners, self.news.id, role),
        )

    def row(self, giveaway):
        return self.db.giveaway_for_guild(1, giveaway["giveaway_id"])

    async def enter(self, member, number=-1):
        message = self.news.messages[number]
        return await cards.press(message.view, "Enter", self.server.press(member, message=message))

    def by_owner(self):
        return self.server.press(self.server.owner)


class StartTests(GiveawayCase):
    async def fill_in(self, **answers):
        press = await self.use(commands.giveaway_start)
        given = {
            PRIZE: "VIP for a *month*",
            LASTS: "48",
            WINNERS: "2",
            CHANNEL: [self.news],
            ROLE: [self.role],
        }
        return await cards.submit(press.response.modal, {**given, **answers}, self.by_owner())

    async def test_the_form_then_a_last_look_then_it_starts(self):
        press = await self.fill_in()
        said = press.words()
        self.assertTrue(press.answers[-1]["ephemeral"])
        self.assertIn("## 🎁 Ready to start?", said)
        self.assertIn(r"**Prize:** VIP for a \*month\*", said)
        self.assertIn("**Winners:** 2", said)
        self.assertIn("**Runs for:** 2 days", said)
        self.assertIn("**Goes to:** <#210>", said)
        self.assertIn("**Pings:** <@&77>", said)
        self.assertEqual(self.news.messages, [])
        press = await cards.press(press.card, "Start it", self.by_owner())
        self.assertIn("✅ **It's running** in <#210>", press.words())
        message = self.news.messages[0]
        said = cards.words(message.sent)
        self.assertIn(r"## 🎁 VIP for a \*month\*", said)
        self.assertIn("**Winners:** 2", said)
        self.assertIn("**Entries:** none yet", said)
        self.assertIn("<@&77>", said)
        self.assertEqual(message.sent["allowed_mentions"].roles, [self.role])
        row = self.db.open_giveaways_all()[0]
        self.assertEqual((row["message_id"], row["winner_count"], row["creator_id"]), (message.id, 2, 100))
        self.assertAlmostEqual(
            giveaways.ends(row).timestamp(), (utcnow() + timedelta(hours=48)).timestamp(), delta=60
        )

    async def test_changing_it_before_it_starts_keeps_what_was_filled_in(self):
        press = await self.fill_in(**{ROLE: []})
        self.assertIn("**Pings:** nobody", press.words())
        press = await cards.press(press.card, "Change it", self.by_owner())
        form = press.response.modal
        boxes = cards.fields(form)
        self.assertEqual(boxes[PRIZE].default, "VIP for a *month*")
        self.assertEqual([option.value for option in boxes[LASTS].options if option.default], ["48"])
        self.assertEqual([default.id for default in boxes[CHANNEL].default_values], [210])
        press = await cards.submit(
            form,
            {PRIZE: "A kit", LASTS: "1", WINNERS: "1", CHANNEL: [self.server.support], ROLE: []},
            self.by_owner(),
        )
        self.assertIn("**Runs for:** 1 hour", press.words())
        self.assertIn("**Goes to:** <#200>", press.words())

    async def test_a_role_i_cannot_ping_and_a_channel_i_cannot_post_in(self):
        self.role.mentionable = False
        self.news.permissions = discord.Permissions(view_channel=True, send_messages=True, embed_links=True)
        press = await self.fill_in()
        press = await cards.press(press.card, "Start it", self.by_owner())
        self.assertIn("**I can't ping <@&77>**", press.words())
        self.news.permissions = discord.Permissions.all()
        self.news.refuse = refuse(403)
        press = await cards.press(press.card, "Start it", self.by_owner())
        self.assertIn("**I can't post in #news**", press.words())
        self.assertEqual(self.db.open_giveaways_all(), [], "nothing is left behind")


class EnterTests(GiveawayCase):
    async def test_one_press_and_you_are_in(self):
        await self.begin()
        press = await self.enter(self.server.player)
        public, private = press.answers
        self.assertIn("**Entries:** 1", cards.words(public))
        self.assertIn("### 🎟️ You're in", cards.words(private))
        self.assertTrue(private["ephemeral"])
        press = await self.enter(self.server.moderator)
        self.assertIn("**Entries:** 2", cards.words(press.answers[0]))

    async def test_pressing_again_lets_you_leave(self):
        giveaway = await self.begin()
        await self.enter(self.server.player)
        press = await self.enter(self.server.player)
        self.assertIn("### 🎟️ You're in already", press.words())
        self.assertEqual(self.db.giveaway_entry_count(giveaway["giveaway_id"]), 1)
        press = await cards.press(press.card, "Leave", self.server.press())
        self.assertIn("You're out", press.words())
        await background.settled()
        self.assertIn("**Entries:** none yet", self.news.words())
        self.assertEqual(self.db.giveaway_entry_count(giveaway["giveaway_id"]), 0)

    async def test_too_late(self):
        giveaway = await self.begin()
        self.db.change_giveaway(
            giveaway["giveaway_id"], ends_at=(utcnow() - timedelta(seconds=5)).isoformat()
        )
        press = await self.enter(self.server.player)
        self.assertIn("This giveaway is over", press.words())
        self.assertEqual(self.db.giveaway_entry_count(giveaway["giveaway_id"]), 0)


class DrawTests(GiveawayCase):
    async def test_the_winners_hear_about_it(self):
        giveaway = await self.begin(winners=2)
        await self.enter(self.server.player)
        await self.enter(self.server.moderator)
        winners = await giveaways.finish(self.bot, self.server, giveaway["giveaway_id"], by=100)
        self.assertEqual(sorted(winners), [7, 50])
        first, news = self.news.messages
        said = cards.words(first.view)
        self.assertRegex(said, r"🎉 \*\*Winners:\*\* <@(7|50)> and <@(7|50)>")
        self.assertRegex(said, r"\*\*Ended:\*\* <t:\d+:R>, 2 entries")
        self.assertEqual(cards.labels(first.view), [])
        self.assertRegex(cards.words(news.view), r"### 🎉 <@(7|50)> and <@(7|50)> won")
        self.assertEqual({one.id for one in news.sent["allowed_mentions"].users}, {7, 50})
        await background.settled()
        said = self.server.player.words()
        self.assertIn("### 🎉 You won: VIP for a month", said)
        self.assertIn("Open a ticket to get your prize.", said)
        self.assertIn("Open a ticket", cards.labels(self.server.player.dms[0].view))
        again = await giveaways.finish(self.bot, self.server, giveaway["giveaway_id"], by=100)
        self.assertIsNone(again, "winners are drawn once")
        self.assertEqual(len(self.news.messages), 2)

    async def test_nobody_entered(self):
        giveaway = await self.begin()
        self.assertEqual(await giveaways.finish(self.bot, self.server, giveaway["giveaway_id"], by=100), [])
        self.assertEqual(len(self.news.messages), 1)
        self.assertIn("Nobody entered this one.", self.news.words())

    async def test_the_clock_ends_only_the_ones_that_are_due(self):
        due, running = await self.begin("A kit"), await self.begin("A pack")
        past = (utcnow() - timedelta(minutes=1)).isoformat()
        self.db.change_giveaway(due["giveaway_id"], ends_at=past)
        gone = await self.begin("On a server the bot left")
        with self.db.connect() as db:
            db.execute(
                "UPDATE giveaways SET guild_id=5, ends_at=? WHERE giveaway_id=?", (past, gone["giveaway_id"])
            )
        await giveaways.finish_due(self.bot)
        self.assertEqual((self.row(due)["status"], self.row(running)["status"]), ("ended", "open"))

    async def test_one_that_goes_wrong_does_not_stop_the_others(self):
        past = (utcnow() - timedelta(minutes=1)).isoformat()
        rows = [await self.begin(prize) for prize in ("One", "Two")]
        for row in rows:
            self.db.change_giveaway(row["giveaway_id"], ends_at=past)
        real = giveaways.finish

        async def sometimes(bot, guild, giveaway_id, **more):
            if giveaway_id == rows[0]["giveaway_id"]:
                raise RuntimeError("no")
            return await real(bot, guild, giveaway_id, **more)

        with mock.patch.object(giveaways, "finish", sometimes), self.assertLogs(giveaways.log, "ERROR"):
            await giveaways.finish_due(self.bot)
        self.assertEqual([self.row(row)["status"] for row in rows], ["open", "ended"])


class StaffTests(GiveawayCase):
    async def test_the_list(self):
        press = await self.use(commands.giveaway_list)
        self.assertIn("No giveaway is running", press.words())
        self.assertEqual(cards.labels(press.card), ["Start one", "Settings"])
        await self.begin(winners=2)
        await self.enter(self.server.player)
        press = await self.use(commands.giveaway_list)
        self.assertRegex(
            press.words(), r"\*\*VIP for a month\*\*\n1 entry, 2 winners, ends <t:\d+:R> in <#210>"
        )

    async def test_drawing_now(self):
        await self.begin()
        await self.enter(self.server.player)
        press = await self.use(commands.giveaway_end)
        self.assertIn("## 🎁 VIP for a month", press.words(), "only one is running, so its page opens")
        press = await cards.press(press.card, "Draw now", self.by_owner())
        self.assertIn("Draw the winners now?", press.words())
        press = await cards.press(press.card, "Draw now", self.by_owner())
        self.assertIn("✅ **It's over** <@7> won.", press.words())
        self.assertIn("**Winner:** <@7>", press.words())

    async def test_which_one_when_there_are_several(self):
        await self.begin("A kit")
        second = await self.begin("A pack")
        press = await self.use(commands.giveaway_end)
        self.assertIn("## 🎁 Which one ends now?", press.words())
        press = await cards.pick(press.card, [second["giveaway_id"]], self.by_owner())
        self.assertIn("## 🎁 A pack", press.words())

    async def test_changing_one_that_runs(self):
        giveaway = await self.begin()
        press = await cards.press((await self.use(commands.giveaway_list)).card, "Open", self.by_owner())
        press = await cards.press(press.card, "Change", self.by_owner())
        form = press.response.modal
        press = await cards.submit(
            form, {PRIZE: "VIP for a year", WINNERS: "3", LASTS: "stay"}, self.by_owner()
        )
        self.assertIn("✅ **Changed**", press.words())
        await background.settled()
        self.assertIn("## 🎁 VIP for a year", self.news.words())
        self.assertIn("**Winners:** 3", self.news.words())
        self.assertEqual(self.row(giveaway)["ends_at"], giveaway["ends_at"])
        press = await cards.press(press.card, "Change", self.by_owner())
        await cards.submit(press.response.modal, {PRIZE: "VIP", WINNERS: "3", LASTS: "1"}, self.by_owner())
        self.assertLess(self.row(giveaway)["ends_at"], giveaway["ends_at"])

    async def test_calling_one_off(self):
        giveaway = await self.begin()
        await self.enter(self.server.player)
        press = await cards.press((await self.use(commands.giveaway_list)).card, "Open", self.by_owner())
        press = await cards.press(press.card, "Call it off", self.by_owner())
        press = await cards.press(press.card, "Call it off", self.by_owner())
        self.assertIn("✅ **Called off**. Nobody won.", press.words())
        self.assertEqual(self.row(giveaway)["status"], "cancelled")
        self.assertIn("This giveaway was called off.", self.news.words())
        self.assertEqual(cards.labels(self.news.messages[0].view), [])
        self.assertEqual(self.server.player.dms, [])

    async def test_another_winner_when_one_does_not_turn_up(self):
        giveaway = await self.begin()
        for member in (self.server.player, self.server.moderator):
            await self.enter(member)
        with mock.patch.object(stored, "chance") as chance:
            chance.sample.side_effect = lambda people, count: sorted(people)[:count]
            await giveaways.finish(self.bot, self.server, giveaway["giveaway_id"], by=100)
        pages = giveaways.Giveaways(self.bot, self.server)
        press = self.by_owner()
        await pages.show(press)
        press = await cards.press(press.card, "Ended", self.by_owner())
        press = await cards.press(press.card, "Open", self.by_owner())
        self.assertIn("**Winner:** <@7>", press.words())
        press = await cards.pick(press.card, ["7"], self.by_owner())
        self.assertIn("✅ **Drawn again** <@50> takes the place of <@7>.", press.words())
        self.assertIn("**Winner:** <@50>", cards.words(self.news.messages[0].view))
        await background.settled()
        self.assertIn("### 🎉 You won: VIP for a month", self.server.moderator.words())
        self.assertIn("### 🎉 <@50> won", cards.words(self.news.messages[-1].view))
        press = await cards.pick(press.card, ["50"], self.by_owner())
        self.assertIn(
            "**Nobody is left to draw**", press.words(), "somebody who didn't turn up isn't drawn again"
        )

    async def test_what_winners_are_told(self):
        press = await self.use(commands.giveaway_config)
        self.assertIn("Open a ticket to get your prize.", press.words())
        press = await cards.press(press.card, "Change", self.by_owner())
        press = await cards.submit(
            press.response.modal, {"What winners read": "Ask Bramble in game."}, self.by_owner()
        )
        self.assertIn("Ask Bramble in game.", press.words())
        giveaway = await self.begin()
        await self.enter(self.server.player)
        await giveaways.finish(self.bot, self.server, giveaway["giveaway_id"], by=100)
        await background.settled()
        self.assertIn("Ask Bramble in game.", self.server.player.words())


class AfterARestartTests(GiveawayCase):
    async def test_running_ones_get_the_new_look_and_their_button_works(self):
        old = await self.news.send("the old card")
        self.db.create_giveaway(
            giveaway_id="OLD0000001",
            guild_id=1,
            channel_id=210,
            creator_id=100,
            reward_type="VIP",
            ping_role_id=None,
            winner_count=1,
            created_at=utcnow().isoformat(),
            ends_at=(utcnow() + timedelta(hours=1)).isoformat(),
        )
        self.db.change_giveaway("OLD0000001", message_id=old.id)
        start.listen(self.bot)
        ids = {getattr(item, "custom_id", None) for view in self.bot.views for item in view.walk_children()}
        self.assertIn("spinback:giveaway:OLD0000001:enter", ids)
        await start.refresh(self.bot)
        self.assertIn("## 🎁 VIP", self.news.words())
        self.assertNotIn("the old card", self.news.words())
        edits = len(self.news.messages[0].edits)
        await start.refresh(self.bot)
        self.assertEqual(len(self.news.messages[0].edits), edits)


if __name__ == "__main__":
    unittest.main()
