"""The verification panel: getting the role, and the staff page (spinback/community/verification.py)."""

import unittest
from datetime import timedelta

from discord.ui.select import BaseSelect

import cards
from server import Role
from spinback.commands import setup as commands
from spinback.community import posted, start
from spinback.core.utils import utcnow
from test_community_start import CommandCase
from test_ticket_live import refuse


class VerifyCase(CommandCase):
    modules = (commands,)

    def setUp(self):
        super().setUp()
        self.role = Role(77, "Verified", 1)
        self.server.roles.append(self.role)
        self.db.upsert_config(1, verify_role=77)
        self.made_days_ago(400)

    def made_days_ago(self, days):
        self.server.player._user.created_at = utcnow() - timedelta(days=days)

    async def put_up(self):
        press = await self.use(commands.verifypanel)
        await cards.pick(press.card, [self.news], self.server.press(self.server.owner), 1)
        return self.news.messages[0].view

    async def verify(self):
        return await cards.press(await self.put_up(), "Verify me", self.server.press())


class PlayerTests(VerifyCase):
    async def test_yes_to_the_rules_and_you_are_in(self):
        press = await self.verify()
        said = press.words()
        self.assertIn("### ✅ Two things first", said)
        self.assertIn("- I've read the rules and I'll stick to them.", said)
        self.assertTrue(press.answers[-1]["ephemeral"])
        self.assertNotIn(self.role, self.server.player.roles)
        press = await cards.press(press.card, "I agree", self.server.press())
        self.assertIn("### 🎉 You're in", press.words())
        self.assertIn(self.role, self.server.player.roles)

    async def test_a_second_time(self):
        await self.server.player.add_roles(self.role)
        self.assertIn("You're verified already", (await self.verify()).words())

    async def test_a_new_account_goes_to_staff(self):
        self.made_days_ago(3)
        press = await self.verify()
        self.assertIn("Your Discord account is too new", press.words())
        self.assertIn("It's 3 days old. Here it has to be at least 7.", press.words())
        self.assertEqual(cards.labels(press.card), ["Open a ticket"])
        posted.save(self.db, 1, "verify", settings={"days": 1})
        press = await cards.press(self.news.messages[0].view, "Verify me", self.server.press())
        self.assertIn("Two things first", press.words())

    async def test_a_role_the_bot_cannot_give(self):
        self.role.position = 30
        self.assertIn("I can't give you the role right now", (await self.verify()).words())
        self.role.position = 1
        press = await cards.press(self.news.messages[0].view, "Verify me", self.server.press())

        async def no(*_roles, **_more):
            raise refuse(403)

        self.server.player.add_roles = no
        press = await cards.press(press.card, "I agree", self.server.press())
        self.assertIn("I can't give you the role right now", press.words())

    async def test_nothing_is_set_up(self):
        view = await self.put_up()
        self.db.upsert_config(1, verify_role=None)
        press = await cards.press(view, "Verify me", self.server.press())
        self.assertIn("Verification isn't set up yet", press.words())


class StaffTests(VerifyCase):
    async def test_the_role_first_then_the_channel(self):
        self.db.upsert_config(1, verify_role=None)
        press = await self.use(commands.verifypanel)
        self.assertIn("Pick the role people get first", press.words())
        self.assertEqual(len(cards.items(press.card, BaseSelect)), 1)
        press = await cards.pick(press.card, [self.role], self.server.press(self.server.owner))
        self.assertEqual(self.db.config(1)["verify_role"], 77)
        press = await cards.pick(press.card, [self.news], self.server.press(self.server.owner), 1)
        self.assertIn("✅ **Posted** in <#210>", press.words())
        self.assertIn("Verify me", cards.labels(self.news.messages[0].view))

    async def test_roles_that_cannot_be_given_are_refused(self):
        high, robot = Role(78, "Boss", 40), Role(79, "Some bot", 1)
        robot.managed = True
        press = await self.use(commands.verifypanel)
        for role, why in (
            (high, "is above my own role"),
            (robot, "belongs to a bot"),
            (self.server.default_role, "Everyone has that one"),
        ):
            press = await cards.pick(press.card, [role], self.server.press(self.server.owner))
            self.assertIn(why, press.words())
        self.assertEqual(self.db.config(1)["verify_role"], 77)

    async def test_how_old_an_account_must_be(self):
        await self.put_up()
        press = await self.use(commands.verifypanel)
        press = await cards.pick(press.card, ["0"], self.server.press(self.server.owner), 2)
        self.assertIn("**How old an account must be:** any age", press.words())
        self.assertNotIn("younger than", self.news.words())


class AfterARestartTests(VerifyCase):
    async def test_the_panel_from_before_gets_the_new_look(self):
        old = await self.news.send("the old panel")
        self.db.upsert_config(1, verify_panel_channel=self.news.id, verify_panel_message=old.id)
        start.listen(self.bot)
        await start.refresh(self.bot)
        self.assertEqual(cards.labels(self.news.messages[0].view), ["Verify me"])
        ids = {getattr(item, "custom_id", None) for view in self.bot.views for item in view.walk_children()}
        self.assertIn("spinback:verify:start", ids)


if __name__ == "__main__":
    unittest.main()
