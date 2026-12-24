"""/info and /avatar: somebody's page, their picture, the server and the bot."""

import unittest
from types import SimpleNamespace

import cards
import spinback.bot as bot_module
from spinback.commands import access, info, owner
from spinback.core.utils import utcnow
from test_community_start import CommandCase


class PeopleCase(CommandCase):
    modules = (info, access, owner)

    def setUp(self):
        super().setUp()
        self.db.audit(1, None, 50, "warn", "member=7; Rude in chat")
        self.bot.tree = bot_module.bot.tree
        self.bot.latency, self.bot.started_at = 0.045, utcnow().timestamp() - 7200


class PeopleTests(PeopleCase):
    async def test_your_own_page(self):
        press = await self.use(info.info_user, self.server.player)
        self.assertIn("Kestrel", press.words())
        self.assertIn("**Joined:**", press.words())
        self.assertIn("**What staff noted about you:** 1 warning", press.words())

    async def test_players_do_not_read_what_staff_noted_about_others(self):
        wren = self.server.join(60, "Wren")
        press = await self.use(info.info_user, wren)
        press = await cards.pick(press.card, [self.server.player], self.server.press(wren))
        self.assertIn("Kestrel", press.words())
        self.assertNotIn("warning", press.words())
        self.assertNotIn("Moderation", cards.labels(press.card))

    async def test_staff_go_on_to_the_moderation_page(self):
        me = self.server.moderator
        press = await self.use(info.info_user, me)
        press = await cards.pick(press.card, [self.server.player], self.server.press(me))
        self.assertIn("**What staff noted:** 1 warning", press.words())
        press = await cards.press(press.card, "Moderation", self.server.press(me))
        self.assertIn("Rude in chat", press.words())

    async def test_the_picture(self):
        press = await self.use(info.avatar, self.server.player)
        self.assertIn(self.server.player.display_avatar.url, str(press.card.to_components()))
        press = await cards.press(press.card, "About them", self.server.press())
        self.assertIn("**Joined:**", press.words())

    async def test_the_server(self):
        press = await self.use(info.info_server, self.server.player)
        self.assertIn("SpinBack 6X", press.words())
        self.assertIn("**Members:** 4", press.words())
        self.assertIn("**Owner:** <@100>", press.words())

    async def test_the_bot(self):
        press = await self.use(info.info_bot, self.server.player)
        self.assertIn("**Answers in:** 45 ms", press.words())
        self.assertIn("**Commands:**", press.words())
        self.assertNotIn("Python", press.words())


class OwnerTests(PeopleCase):
    def setUp(self):
        super().setUp()
        self.bot.settings_owner_id = 100
        self.bot.offsite = SimpleNamespace(note=lambda: "Copies in the Railway bucket: **3**.")

        async def sync():
            return 60

        self.bot.sync_commands_on_request = sync

    async def test_only_the_owner_of_the_bot(self):
        for command in (owner.ping, owner.sync, owner.backup):
            press = await self.use(command, self.server.moderator)
            self.assertIn("Only for the owner of the bot", press.words())
        self.bot.settings_owner_id = None
        press = await self.use(owner.ping, self.server.owner)
        self.assertIn("`OWNER_ID`", press.words())

    async def test_its_health(self):
        press = await self.use(owner.ping, self.server.owner)
        self.assertIn("**Answers in:** 45 ms", press.words())
        self.assertIn("**Saved data:** 🟢 healthy", press.words())
        self.assertIn("Railway bucket: **3**", press.words())

    async def test_sending_the_commands_again(self):
        press = await self.use(owner.sync, self.server.owner)
        self.assertIn("**Discord has all 60 commands**", press.words())

    async def test_a_copy_of_the_data(self):
        press = await self.use(owner.backup, self.server.owner)
        self.assertIn("every ticket, note and setting", press.words())
        self.assertIn(".sqlite3.gz", str(press.card.to_components()))
        press = await cards.press(press.card, "Back", self.server.press(self.server.owner))
        self.assertIn("**Answers in:**", press.words())


if __name__ == "__main__":
    unittest.main()
