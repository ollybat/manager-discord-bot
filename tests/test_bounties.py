"""The bounty board and the staff panel behind /bounty (spinback/community/bounties.py)."""

import unittest
from types import SimpleNamespace

from discord.ui.select import BaseSelect

import cards
from server import Channel, Role
from spinback.community import bounties, posted
from spinback.core import background
from spinback.ui import kit
from test_ticket_live import TicketCase, refuse


class BountyCase(TicketCase):
    def setUp(self):
        super().setUp()
        posted.ensure_table(self.db)
        bounties.ensure_table(self.db)
        self.bot = SimpleNamespace(database=self.db, tickets=self.service)
        self.news = Channel(self.server, 210, "news")
        self.server.channels.append(self.news)

    def add(self, tag="KOS", name="King of Swords", reward=20, **more):
        return bounties.add(self.db, 1, tag=tag, name=name, reward=reward, **more)[0]

    def three(self):
        self.add(grid="w12")
        self.add("SEA", "Seaklan", 30, grid="W25")
        self.add("ZED", "Zed", 10, wipes=1)

    def active(self):
        return [row["clan_tag"] for row in bounties.active(self.db, 1)]


class KeptTests(BountyCase):
    def test_the_biggest_reward_comes_first(self):
        self.three()
        self.assertEqual(self.active(), ["SEA", "KOS", "ZED"])
        self.assertEqual(bounties.active(self.db, 2), [])

    def test_a_clan_has_one_bounty(self):
        self.add("[kos]", role_id=55)
        row, new = bounties.add(self.db, 1, tag=" KOS ", name="KOS", reward=25, grid="w1")
        self.assertFalse(new)
        self.assertEqual((row["reward"], row["grid"], row["role_id"]), (25, "W1", 55))
        self.assertEqual(self.active(), ["KOS"])

    def test_the_board_holds_as_many_clans_as_its_menu(self):
        for number in range(bounties.MOST):
            self.add(f"C{number}", f"Clan {number}")
        with self.assertRaises(kit.Refused) as no:
            self.add("MORE", "One more")
        self.assertIn("The board is full", no.exception.title)
        self.add("C1", "Clan 1", 99)  # changing one still works
        self.assertEqual(self.active()[0], "C1")

    def test_a_wipe_counts_and_the_last_one_ends_it(self):
        self.three()
        over = bounties.count_wipe(self.db, bounties.active(self.db, 1))
        self.assertEqual([row["clan_tag"] for row in over], ["ZED"])
        self.assertEqual(self.active(), ["SEA", "KOS"])
        self.assertEqual({row["wipes_done"] for row in bounties.active(self.db, 1)}, {1})


class BoardTests(BountyCase):
    def board(self, **more):
        return bounties.board(bounties.active(self.db, 1), **more)

    def test_the_most_wanted_clan_stands_on_top(self):
        self.three()
        said = cards.words(self.board(note="Record your raid"))
        self.assertIn("## 🎯 Wanted", said)
        self.assertIn("### Most wanted: [SEA] Seaklan\n**£30**, base at **W25**, 3 wipes left", said)
        self.assertIn("**[KOS] King of Swords**: £20, base at W12, 3 wipes left", said)
        self.assertIn("**[ZED] Zed**: £10, last wipe", said)
        self.assertIn("3 clans, **£60** in all", said)
        self.assertIn("> Record your raid", said)
        self.assertLess(said.index("SEA"), said.index("KOS"))

    def test_other_money(self):
        self.add(reward=1200)
        self.assertIn("**€1,200**", cards.words(self.board(currency="EUR")))
        self.assertIn("**£1,200**", cards.words(self.board(currency="old")))

    def test_the_role_of_a_clan_stands_in_for_its_name(self):
        self.add(role_id=55)
        self.assertIn("[KOS] <@&55>", cards.words(self.board()))

    def test_a_name_cannot_change_how_the_board_looks(self):
        self.add(name="**loud**")
        self.assertIn(r"\*\*loud\*\*", cards.words(self.board()))

    def test_an_empty_board(self):
        card = self.board()
        self.assertIn("Nobody is wanted right now", cards.words(card))
        self.assertEqual(cards.items(card, BaseSelect), [])

    def test_a_full_board_fits(self):
        for number in range(bounties.MOST):
            self.add(f"CLANTAG{number:02d}", "x" * 60, 100_000 - number, grid="AA12")
        card = self.board(note="y" * 200)
        self.assertLessEqual(sum(1 for _ in card.walk_children()), 40)
        self.assertIn("CLANTAG24", cards.words(card))

    async def test_whoever_raided_one_picks_it_and_gets_the_form(self):
        self.three()
        card = bounties.card(self.bot, self.server)
        press = self.server.press(message=cards.posted(card))
        await cards.pick(card, [str(bounties.find(self.db, 1, "KOS")["bounty_id"])], press)
        form = press.response.modal
        self.assertEqual(form.title, "Open a ticket: Bounty claim")
        asked = cards.fields(form)["Which clan did you raid, and when?"]
        self.assertEqual(asked.default, "[KOS] King of Swords, ")
        await background.settled()
        self.assertEqual(len(press.message.edits), 1)  # so the same clan can be picked again

    async def test_a_bounty_that_is_gone(self):
        self.add()
        card = bounties.card(self.bot, self.server)
        bounties.close(self.db, bounties.find(self.db, 1, "KOS")["bounty_id"], "removed")
        press = self.server.press(message=cards.posted(card))
        await cards.pick(card, ["1"], press)
        self.assertIn("That bounty is over", press.words())
        await background.settled()
        self.assertNotIn("KOS", cards.words(press.message.edits[0]))


class StaffTests(BountyCase):
    """The panel staff get with /bounty."""

    def panel(self, manages=True):
        return bounties.Bounties(self.bot, self.server, manages)

    async def open(self, page="home", manages=True):
        panel = self.panel(manages)
        press = self.there()
        await panel.show(press, getattr(panel, page))
        return press.answers[-1]["view"]

    def there(self):
        return self.server.press(self.server.moderator, self.news)

    def last(self, press):
        return press.answers[-1]["view"]

    async def go(self, card, label):
        return self.last(await cards.press(card, label, self.there()))

    async def test_the_list(self):
        self.three()
        card = await self.open()
        said = cards.words(card)
        self.assertIn("3 clans, **£60** in all", said)
        self.assertIn("**[KOS] King of Swords**: £20, base at W12, 3 wipes left", said)
        self.assertIn("The board isn't posted yet", said)
        self.assertEqual(cards.labels(card), ["Add a bounty", "A wipe is over", "Paid out", "The board"])
        self.assertNotIn("The board", cards.labels(await self.open(manages=False)))

    async def test_an_empty_list_says_what_to_do(self):
        card = await self.open()
        self.assertIn("No clan has a bounty yet", cards.words(card))
        self.assertEqual(cards.labels(card), ["Add a bounty", "Paid out", "The board"])

    async def test_adding_one(self):
        await posted.put(self.db, self.server, "bounty", bounties.card(self.bot, self.server), self.news)
        press = await cards.press(await self.open(), "Add a bounty", self.there())
        form = press.response.modal
        self.assertEqual(
            list(cards.fields(form)),
            ["Clan tag", "Clan name", "Reward in £", "Where their base is", "How many wipes it runs"],
        )
        given = {"Clan tag": "[kos]", "Clan name": "King of Swords", "Reward in £": "1,200"}
        press = await cards.submit(form, given, self.there())
        self.assertIn("✅ **Added** [KOS] King of Swords for £1,200", press.words())
        self.assertIn("## 🎯 [KOS] King of Swords", press.words())
        row = bounties.find(self.db, 1, "KOS")
        self.assertEqual((row["reward"], row["wipes_total"], row["grid"]), (1200, 3, ""))
        await background.settled()
        self.assertIn("### Most wanted: [KOS] King of Swords", self.news.words())

    async def test_a_reward_that_is_no_number(self):
        for typed, says in (("a lot", "whole number"), ("0", "between 1 and 100,000"), ("£20.50", "whole")):
            press = await cards.press(await self.open(), "Add a bounty", self.there())
            given = {"Clan tag": "KOS", "Clan name": "x", "Reward in £": typed}
            press = await cards.submit(press.response.modal, given, self.there())
            self.assertIn(says, press.words(), typed)
        self.assertEqual(self.active(), [])

    async def test_changing_one(self):
        self.three()
        card = self.last(await cards.pick(await self.open(), ["1"], self.there()))
        self.assertIn("## 🎯 [KOS] King of Swords", cards.words(card))
        self.assertIn("**Reward:** £20", cards.words(card))
        press = await cards.press(card, "Change", self.there())
        form = press.response.modal
        self.assertEqual(cards.fields(form)["Clan tag"].default, "KOS")
        press = await cards.submit(form, {"Reward in £": "45", "Clan tag": "KOS2"}, self.there())
        self.assertIn("✅ **Saved**", press.words())
        self.assertIn("**Reward:** £45", press.words())
        self.assertEqual(self.active(), ["KOS2", "SEA", "ZED"])

    async def test_a_tag_that_another_clan_has(self):
        self.three()
        card = self.last(await cards.pick(await self.open(), ["1"], self.there()))
        press = await cards.press(card, "Change", self.there())
        press = await cards.submit(press.response.modal, {"Clan tag": "SEA"}, self.there())
        self.assertIn("[SEA] has a bounty already", press.words())
        self.assertEqual(self.active(), ["SEA", "KOS", "ZED"])

    async def test_the_role_of_the_clan(self):
        self.add()
        role = Role(55, "KOS")
        self.server.roles.append(role)
        card = self.last(await cards.pick(await self.open(), ["1"], self.there()))
        card = self.last(await cards.pick(card, [role], self.there()))
        self.assertIn("**Role:** <@&55>", cards.words(card))
        card = self.last(await cards.pick(card, [], self.there()))
        self.assertIn("**Role:** none", cards.words(card))

    async def test_somebody_raided_them(self):
        self.three()
        card = self.last(await cards.pick(await self.open("raided"), ["1"], self.there()))
        self.assertIn("## 🏆 Who raided [KOS] King of Swords?", cards.words(card))
        raider = self.server.join(8, "Wren")
        card = self.last(await cards.pick(card, [raider], self.there()))
        self.assertIn("<@8> gets **£20**", cards.words(card))
        self.assertIn("<#210>", cards.words(card))
        self.assertEqual(self.active(), ["SEA", "KOS", "ZED"])
        press = await cards.press(card, "Announce it", self.there())
        self.assertIn("✅ **Announced** in <#210>", press.words())
        self.assertEqual(self.active(), ["SEA", "ZED"])
        self.assertIn(
            "### 🏆 Bounty claimed\n<@8> raided [KOS] King of Swords and gets **£20**.", self.news.words()
        )
        allowed = self.news.messages[-1].sent["allowed_mentions"]
        self.assertEqual([user.id for user in allowed.users], [8])
        paid = await self.open("paid")
        self.assertIn("**£20** to <@8> for [KOS] King of Swords", cards.words(paid))

    async def test_it_can_be_announced_in_another_channel(self):
        self.three()
        card = self.last(await cards.pick(await self.open("raided"), ["1"], self.there()))
        card = self.last(await cards.pick(card, [self.server.player], self.there()))
        card = self.last(await cards.pick(card, [self.server.support], self.there()))
        await cards.press(card, "Announce it", self.there())
        self.assertIn("Bounty claimed", self.server.support.words())
        self.assertEqual(self.news.messages, [])
        card = self.last(await cards.pick(await self.open("raided"), ["2"], self.there()))
        card = self.last(await cards.pick(card, [self.server.player], self.there()))
        self.assertIn(f"<#{self.server.support.id}>", cards.words(card))  # the same one next time

    async def test_nothing_changes_when_it_cannot_be_announced(self):
        self.add()
        card = self.last(await cards.pick(await self.open("raided"), ["1"], self.there()))
        card = self.last(await cards.pick(card, [self.server.player], self.there()))
        self.news.refuse = refuse(403)
        press = await cards.press(card, "Announce it", self.there())
        self.assertIn("I can't post in #news", press.words())
        self.assertEqual(self.active(), ["KOS"])

    async def test_after_a_wipe(self):
        self.three()
        card = await self.open("wipe")
        self.assertIn("## ⌛ A wipe is over", cards.words(card))
        self.assertIn("**[ZED] Zed**: this was the last one", cards.words(card))
        card = self.last(await cards.press(card, "They all survived", self.there()))
        self.assertIn(
            "✅ **Counted** for 3 clans. [ZED] Zed got through all of theirs and is off the board.",
            cards.words(card),
        )
        self.assertEqual(self.active(), ["SEA", "KOS"])

    async def test_only_some_survived(self):
        self.three()
        card = self.last(await cards.pick(await self.open("wipe"), ["1"], self.there()))
        self.assertIn("✅ **Counted** for [KOS] King of Swords", cards.words(card))
        self.assertEqual(
            [(row["clan_tag"], row["wipes_done"]) for row in bounties.active(self.db, 1)],
            [("SEA", 0), ("KOS", 1), ("ZED", 0)],
        )

    async def test_a_wipe_counted_by_mistake(self):
        self.add()
        card = self.last(await cards.pick(await self.open(), ["1"], self.there()))
        self.assertTrue(cards.button(card, "One wipe less").disabled)
        card = await self.go(card, "Survived a wipe")
        self.assertIn("**Wipes:** 1 of 3 survived, 2 left", cards.words(card))
        card = await self.go(card, "One wipe less")
        self.assertIn("**Wipes:** 0 of 3 survived, 3 left", cards.words(card))

    async def test_taking_one_off(self):
        self.three()
        card = self.last(await cards.pick(await self.open("off"), ["1"], self.there()))
        self.assertIn("Take [KOS] King of Swords off the board?", cards.words(card))
        card = await self.go(card, "Take it off")
        self.assertIn("✅ **Taken off** [KOS] King of Swords", cards.words(card))
        self.assertEqual(self.active(), ["SEA", "ZED"])

    async def test_the_board_and_its_settings(self):
        self.three()
        card = await self.open("where")
        self.assertIn("Not posted yet", cards.words(card))
        press = await cards.pick(card, [self.news], self.there())
        self.assertIn("✅ **Posted** in <#210>", press.words())
        self.assertIn("Most wanted", self.news.words())
        press = await cards.pick(self.last(press), ["EUR"], self.there(), 1)
        self.assertIn("✅ **Saved**", press.words())
        await background.settled()
        self.assertIn("**€30**", self.news.words())
        press = await cards.press(self.last(press), "Change", self.there())
        press = await cards.submit(press.response.modal, {"Your line": "Record your raid"}, self.there())
        await background.settled()
        self.assertIn("> Record your raid", self.news.words())
        card = self.last(await cards.press(self.last(press), "Take it down", self.there()))
        self.assertIn("### Take the bounty board down?", cards.words(card))
        self.assertIn("✅ **Taken down**", cards.words(await self.go(card, "Take it down")))
        self.assertEqual(self.news.messages, [])

    async def test_a_bounty_somebody_else_ended_meanwhile(self):
        self.add()
        card = self.last(await cards.pick(await self.open(), ["1"], self.there()))
        bounties.close(self.db, 1, "removed")
        press = await cards.press(card, "Survived a wipe", self.there())
        self.assertIn("That bounty is over", press.words())


if __name__ == "__main__":
    unittest.main()
