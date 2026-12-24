"""The card for new members and the staff page about it (spinback/community/welcomer.py)."""

import unittest

import discord

import cards
from server import Channel
from spinback.brand import banners
from spinback.commands import setup as commands
from spinback.community import posted, welcomer
from test_community_start import CommandCase
from test_ticket_live import refuse


class WelcomeCase(CommandCase):
    modules = (commands,)

    def setUp(self):
        super().setUp()
        self.link = Channel(self.server, 211, "link-your-tag")
        self.server.channels.append(self.link)
        self.db.upsert_config(1, welcome_channel=self.news.id)

    def by_owner(self):
        return self.server.press(self.server.owner)


class CardTests(WelcomeCase):
    async def test_somebody_new_reads_what_to_do_first(self):
        self.db.upsert_config(1, link_channel=self.link.id)
        posted.save(self.db, 1, "rules", channel_id=200, message_id=5)
        self.server.member_count = 3175
        newcomer = self.server.join(8, "Wren")
        await welcomer.welcome(self.bot, newcomer)
        message = self.news.messages[0]
        said = cards.words(message.sent)
        self.assertIn("### Hey <@8>, welcome to SpinBack 6X!", said)
        self.assertIn("You're the **3,175th** member.", said)
        self.assertEqual(cards.labels(message.view), ["Rules", "Link", "Website", "Support"])
        links = [button.url for button in cards.items(message.view, discord.ui.Button)]
        self.assertEqual(links[0], "https://discord.com/channels/1/200/5")
        self.assertEqual(links[1], self.link.jump_url)
        self.assertEqual(links[3], self.server.support.jump_url)
        self.assertNotIn("Earn", said, "nothing in the bots pays Gems for playing")
        pings = message.sent["allowed_mentions"]
        self.assertEqual((pings.users, pings.roles, pings.everyone), ([newcomer], False, False))

    async def test_it_opens_with_the_moving_logo(self):
        self.addCleanup(banners.use, None)
        banners.use({"set": 1, "names": {"hub": "Hub", "join": "Welcome"}, "moving": "/spinback-1.gif"})
        await welcomer.welcome(self.bot, self.server.join(8, "Wren"))
        self.assertIn("SpinBack, over a lake", cards.words(self.news.messages[0].sent))

    async def test_what_is_not_set_up_is_left_out(self):
        self.db.upsert_config(1, panel_channel=None)
        await welcomer.welcome(self.bot, self.server.join(8, "Wren"))
        self.assertEqual(cards.labels(self.news.messages[0].view), ["Website"])

    async def test_nobody_is_welcomed_when_it_is_off_and_bots_never_are(self):
        robot = self.server.join(9, "Another bot")
        robot._user.bot = True
        await welcomer.welcome(self.bot, robot)
        self.db.upsert_config(1, welcome_channel=None)
        await welcomer.welcome(self.bot, self.server.join(8, "Wren"))
        self.assertEqual(self.news.messages, [])

    async def test_discord_says_no(self):
        self.news.refuse = refuse(403)
        with self.assertLogs(welcomer.log, "WARNING"):
            await welcomer.welcome(self.bot, self.server.join(8, "Wren"))

    def test_the_number_reads_like_somebody_says_it(self):
        self.assertEqual(
            [welcomer.ordinal(n) for n in (1, 2, 3, 4, 11, 12, 13, 21, 1112, 3175)],
            ["1st", "2nd", "3rd", "4th", "11th", "12th", "13th", "21st", "1,112th", "3,175th"],
        )


class StaffTests(WelcomeCase):
    async def test_switching_it_on_and_off(self):
        self.db.upsert_config(1, welcome_channel=None)
        press = await self.use(commands.setup_welcomer)
        self.assertIn("**Off.**", press.words())
        press = await cards.pick(press.card, [self.news], self.by_owner())
        self.assertIn("✅ **On**", press.words())
        self.assertIn("**On.** New members are welcomed in <#210>.", press.words())
        self.assertEqual(self.db.config(1)["welcome_channel"], 210)
        press = await cards.pick(press.card, [self.link], self.by_owner(), 1)
        self.assertEqual(self.db.config(1)["link_channel"], 211)
        press = await cards.pick(press.card, [], self.by_owner())
        self.assertIn("**Off.**", press.words())
        self.assertIsNone(self.db.config(1)["welcome_channel"])

    async def test_your_own_line(self):
        press = await self.use(commands.setup_welcomer)
        press = await cards.press(press.card, "Change", self.by_owner())
        press = await cards.submit(press.response.modal, {"Your line": "Wipe is on Friday."}, self.by_owner())
        self.assertIn("Wipe is on Friday.", press.words())
        await welcomer.welcome(self.bot, self.server.join(8, "Wren"))
        self.assertIn("Wipe is on Friday.", self.news.words())

    async def test_seeing_it_and_posting_a_test(self):
        press = await self.use(commands.welcomer_preview)
        self.assertIn("### Hey <@100>, welcome to SpinBack 6X!", press.words())
        self.assertTrue(press.answers[-1]["ephemeral"])
        self.assertEqual(self.news.messages, [])
        press = await self.use(commands.welcomer_test)
        self.assertIn("### ✅ Posted", press.words())
        message = self.news.messages[0]
        self.assertIn("Hey <@100>", cards.words(message.sent))
        self.assertFalse(message.sent["allowed_mentions"].users, "a test pings nobody")
        press = await self.use(commands.setup_welcomer)
        press = await cards.press(press.card, "Post a test", self.by_owner())
        self.assertIn("✅ **Posted**", press.words())
        self.assertEqual(len(self.news.messages), 2)

    async def test_a_test_without_a_channel(self):
        self.db.upsert_config(1, welcome_channel=None)
        press = await self.use(commands.welcomer_test)
        self.assertIn("No welcome channel yet", press.words())
        self.assertIn("`/setup welcomer`", press.words())


if __name__ == "__main__":
    unittest.main()
