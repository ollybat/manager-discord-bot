"""Moderation: one page per member, bans, clearing a channel, slowmode, what staff did, and reports."""

import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import discord

import cards
from spinback.commands import access, prefix
from spinback.commands import moderation as commands
from spinback.community import posted
from spinback.community.hub import PlayerHub
from spinback.core import background
from spinback.core.utils import utcnow
from spinback.staff import channel_tools, records, reports
from spinback.staff.members import MemberPages
from spinback.ui.kit import Refused
from test_community_start import CommandCase

WHY = "What did they do?"


class ModerationCase(CommandCase):
    modules = (commands, access)

    def setUp(self):
        super().setUp()
        self.server.me.may_everything = True
        reports.ensure_table(self.db)

    def by(self, member=None, **more):
        return self.server.press(member or self.server.moderator, **more)

    async def page(self, command, who=None, by=None):
        """The command, and then this member picked on it."""
        press = await self.use(command, by or self.server.moderator)
        return await cards.pick(press.card, [who or self.server.player], self.by(by))

    async def act(self, press, label, by=None, **answers):
        form = (await cards.press(press.card, label, self.by(by))).response.modal
        given = {WHY: answers.pop("why", "Spamming in chat")}
        for name, answer in answers.items():
            given[next(n for n in cards.fields(form) if name.lower() in n.lower())] = answer
        press = await cards.submit(form, given, self.by(by))
        await background.settled()
        return press

    def kept(self):
        return [(row["action"], row["metadata"]) for row in self.db.member_history(1, self.server.player.id)]


class MemberTests(ModerationCase):
    async def test_the_page_says_who_they_are(self):
        self.db.audit(1, None, 50, "warn", "member=7; Rude in chat")
        self.server.ticket()
        said = (await self.page(commands.modlog)).words()
        self.assertIn("Kestrel", said)
        self.assertIn("**Records:** 1 warning", said)
        self.assertIn("**Open ticket:**", said)
        self.assertIn("Rude in chat", said)

    async def test_a_warning_reaches_them(self):
        press = await self.act(await self.page(commands.moderation_warn), "Warn")
        self.assertIn("✅ **Warned**", press.words())
        self.assertEqual(self.kept(), [("warn", "member=7; Spamming in chat")])
        said = self.server.player.words()
        self.assertIn("You got a warning", said)
        self.assertIn("> Spamming in chat", said)

    async def test_a_warning_without_telling_them(self):
        press = await self.act(await self.page(commands.moderation_warn), "Warn", tell=["no"])
        self.assertEqual(self.server.player.dms, [])
        self.assertIn("weren't told", press.words())
        self.server.player.dms_closed = True
        press = await self.act(press, "Warn")
        self.assertIn("doesn't take private messages", press.words())

    async def test_a_time_out_and_its_end(self):
        press = await self.act(await self.page(commands.moderation_timeout), "Time out", long=["60"])
        self.assertGreater(self.server.player.timed_out_until, utcnow() + timedelta(minutes=59))
        self.assertEqual(self.kept()[0], ("timeout", "member=7; minutes=60; Spamming in chat"))
        self.assertIn("**Timed out** until", press.words())
        self.assertIn("1 hour", self.server.player.words())
        listed = await self.use(commands.moderation_untimeout, self.server.moderator)
        press = await cards.pick(listed.card, ["7"], self.by())
        press = await self.act(press, "End the time-out", why="Mistake")
        self.assertIsNone(self.server.player.timed_out_until)
        self.assertEqual(self.kept()[0], ("untimeout", "member=7; Mistake"))
        none = await self.use(commands.moderation_untimeout, self.server.moderator)
        self.assertIn("Nobody is timed out", none.words())

    async def test_a_kick_tells_them_first(self):
        press = await self.act(await self.page(commands.moderation_kick), "Kick")
        self.assertIn("You were kicked", self.server.player.words())
        self.assertIsNone(self.server.get_member(7))
        self.assertIn("Not on this server", press.words())
        self.assertEqual(self.server.log[-1], ("kick", 7, "Spamming in chat (by fennick)"))

    async def test_a_ban_and_lifting_it(self):
        press = await self.page(commands.moderation_ban)
        press = await self.act(press, "Ban", messages=["86400"])
        self.assertEqual(self.server.log[-1], ("ban", 7, "Spamming in chat (by fennick)", 86400))
        self.assertIn("🔨 **Banned**", press.words())
        press = await self.act(press, "Lift the ban", why="Said sorry")
        self.assertEqual(self.server.banned, {})
        self.assertEqual([name for name, _ in self.kept()], ["unban", "ban"])

    async def test_nobody_is_told_about_something_that_did_not_happen(self):
        press = await self.page(commands.moderation_kick)
        form = (await cards.press(press.card, "Kick", self.by())).response.modal
        self.server.refuse = discord.Forbidden(SimpleNamespace(status=403, reason="no"), "no")
        press = await cards.submit(form, {WHY: "Spam"}, self.by())
        self.assertIn("⚠️", press.words())
        self.assertTrue(self.server.player.dms[0].deleted)
        self.assertEqual(self.kept(), [])

    async def test_who_nobody_may_touch(self):
        for who, why in (
            (self.server.moderator, "That's you"),
            (self.server.owner, "They own this server"),
            (self.server.me, "That's me"),
            (self.server.join(60, "Wren", "admin"), "as high as yours"),
        ):
            press = await self.page(commands.moderation_ban, who)
            self.assertTrue(cards.button(press.card, "Ban").disabled, why)
            self.assertIn(why, press.words())
        top = self.server.join(61, "Fern", self.server.me.top_role)
        press = await self.page(commands.moderation_ban, top, self.server.owner)
        self.assertIn("above theirs", press.words())
        self.server.me.may_everything = False
        press = await self.page(commands.moderation_ban)
        self.assertIn("Ban Members", press.words())

    async def test_the_role_is_checked_again_when_the_form_comes_in(self):
        press = await self.page(commands.moderation_kick)
        form = (await cards.press(press.card, "Kick", self.by())).response.modal
        await self.server.player.add_roles(self.server.roles_by_key["admin"])
        press = await cards.submit(form, {WHY: "Spam"}, self.by())
        self.assertIn("as high as yours", press.words())
        self.assertIsNotNone(self.server.get_member(7))

    async def test_a_channel_with_everything_staff_do(self):
        posted.save(self.db, 1, "moderation", settings={"log_channel": 201})
        await self.act(await self.page(commands.moderation_warn), "Warn")
        said = self.server.logs.words()
        self.assertIn("**Warning** for <@7>", said)
        self.assertIn("By <@50>", said)

    async def test_the_whole_history(self):
        for number in range(12):
            self.db.audit(1, None, 50, "warn", f"member=7; number {number}")
        self.db.audit(1, None, 50, "warn", "member=77; somebody else")
        press = await self.page(commands.modlog)
        press = await cards.press(press.card, "All 12 records", self.by())
        self.assertIn("number 11", press.words())
        self.assertNotIn("somebody else", press.words())
        press = await cards.press(press.card, "Next", self.by())
        self.assertIn("number 0", press.words())


class BanTests(ModerationCase):
    async def test_finding_somebody_in_the_list(self):
        for number in range(30):
            await self.server.ban(SimpleNamespace(id=1000 + number, name=f"raider{number}"), reason="Raid")
        press = await self.use(commands.moderation_unban, self.server.moderator)
        self.assertIn("30 people are banned", press.words())
        form = (await cards.press(press.card, "Search", self.by())).response.modal
        press = await cards.submit(form, {"Name or user ID": "raider29"}, self.by())
        self.assertEqual([line.value for line in cards.menu(press.card).options], ["1029"])
        press = await cards.pick(press.card, ["1029"], self.by())
        await self.act(press, "Lift the ban", why="Appeal")
        self.assertNotIn(1029, self.server.banned)

    async def test_no_bans_and_no_permission(self):
        press = await self.use(commands.moderation_unban, self.server.moderator)
        self.assertIn("Nobody is banned", press.words())
        self.server.refuse = discord.Forbidden(SimpleNamespace(status=403, reason="no"), "no")
        press = await self.use(commands.moderation_unban, self.server.moderator)
        self.assertIn("**Ban Members**", press.words())


class ChannelToolTests(ModerationCase):
    async def test_clearing_asks_first(self):
        for number in range(12):
            self.news.said(self.server.player, f"line {number}")
        press = await self.use(commands.moderation_purge, self.server.moderator)
        press = await cards.pick(press.card, ["10"], self.by(channel=self.news), 1)
        self.assertEqual(len(self.news.messages), 12)
        press = await cards.press(press.card, "Delete them", self.by(channel=self.news))
        self.assertEqual(len(self.news.messages), 2)
        self.assertIn("**10 messages deleted**", press.words())

    async def test_only_from_one_person(self):
        for number in range(3):
            self.news.said(self.server.player, f"spam {number}")
            self.news.said(self.server.owner, f"fine {number}")
        press = await self.use(commands.moderation_purge, self.server.moderator)
        press = await cards.pick(press.card, [self.server.player], self.by(channel=self.news), 0)
        press = await cards.pick(press.card, ["100"], self.by(channel=self.news), 1)
        await cards.press(press.card, "Delete them", self.by(channel=self.news))
        self.assertNotIn("spam", self.news.words())
        self.assertIn("fine 2", self.news.words())

    async def test_a_long_clear_goes_in_steps_and_stops_in_time(self):
        for number in range(250):
            self.news.said(self.server.player, f"line {number}")
        self.assertEqual(await channel_tools.clear(self.news, count=150, reason="test"), (150, False))
        self.assertEqual(
            await channel_tools.clear(self.news, count=None, reason="test", seconds=0), (100, True)
        )
        self.assertEqual(len(self.news.messages), 0)

    async def text_command(self, command, *given, **named):
        sent = []

        async def send(*_words, view=None, **_more):
            sent.append(view)
            return view

        ctx = SimpleNamespace(
            guild=self.server, channel=self.news, author=self.server.moderator, send=send, sent=sent
        )
        with mock.patch.object(prefix, "bot", self.bot):
            await command.callback(ctx, *given, **named)
        return ctx

    async def test_clear_in_the_chat(self):
        for number in range(12):
            self.news.said(self.server.player, f"line {number}")
        ctx = await self.text_command(prefix.prefix_clear, 5, reason="raid")
        self.assertIn("**5 messages deleted**", cards.words(ctx.sent[0]))
        self.assertEqual(len(self.news.messages), 7)
        with mock.patch.object(prefix, "bot", self.bot):
            ctx = await self.text_command(prefix.prefix_clear)
            self.assertEqual(ctx.sent[0].only, self.server.moderator.id)
            press = await cards.press(ctx.sent[0], "Cancel", self.by(channel=self.news))
            self.assertIn("Nothing was changed", press.words())
            self.assertEqual(len(self.news.messages), 7)
            await cards.press(ctx.sent[0], "Delete everything", self.by(channel=self.news))
        self.assertNotIn("line", self.news.words())
        self.assertIn("**7 messages deleted**", self.news.words())
        with self.assertRaises(Refused):
            await self.text_command(prefix.prefix_clear, 0)

    async def test_slowmode(self):
        press = await self.use(commands.slowmode, self.server.moderator)
        self.assertIn("**Now:** off", press.words())
        press = await cards.pick(press.card, ["30"], self.by(channel=self.news), 1)
        self.assertEqual(self.news.slowmode_delay, 30)
        self.assertIn("**Now:** one message every 30 seconds", press.words())

    async def test_what_staff_did(self):
        self.db.audit(1, None, 50, "kick", "member=7; spam")
        self.db.audit(1, None, 50, "timeout", "member=7; minutes=90; spam")
        press = await self.use(commands.modstats, self.server.moderator)
        self.assertIn("<@50>: 2", press.words())
        self.assertIn("**Time-out of 1 h 30 min**", press.words())
        press = await cards.press(press.card, "30 days", self.by())
        self.assertIn("2 things", press.words())


class ReportTests(ModerationCase):
    def setUp(self):
        super().setUp()
        self.db.upsert_config(1, report_channel=201)
        self.wren = self.server.join(60, "Wren")

    async def report(self, **answers):
        press = await self.use(commands.report, self.wren)
        given = {"Who is it about?": [self.server.player], "What happened?": "Threats in voice", **answers}
        press = await cards.submit(press.response.modal, given, self.by(self.wren))
        await background.settled()
        return press

    async def test_it_goes_to_staff_with_its_files(self):
        async def to_file(filename=None, spoiler=False):
            return discord.File(__file__, filename="proof.png")

        proof = SimpleNamespace(filename="proof.png", size=10, content_type="image/png", to_file=to_file)
        press = await self.report(
            **{"A link to proof": "https://example.com/clip", "Screenshots or clips": [proof]}
        )
        self.assertIn("Staff have it", press.words())
        said = self.server.logs.words()
        self.assertIn("**About:** <@7>", said)
        self.assertIn("Threats in voice", said)
        self.assertIn("https://example.com/clip", said)
        self.assertEqual(len(self.server.logs.messages), 2, "the files have a message of their own")

    async def test_staff_look_them_up_and_answer(self):
        await self.report()
        card = self.server.logs.messages[0].view
        press = await cards.press(card, "Look them up", self.by(channel=self.server.logs))
        self.assertIn("Kestrel", press.words())
        form = (await cards.press(card, "Handled", self.by())).response.modal
        await cards.submit(form, {"Tell Wren something": "They're banned."}, self.by())
        await background.settled()
        self.assertIn("✅ **Handled** by <@50>", self.server.logs.words())
        self.assertIn("They're banned.", self.wren.words())
        with self.assertRaises(Refused):
            await reports.settle(self.bot, self.server, self.server.moderator, 1, "")

    async def test_players_cannot_use_the_buttons(self):
        await self.report()
        press = await cards.press(self.server.logs.messages[0].view, "Handled", self.by(self.wren))
        self.assertIn("Only for staff", press.words())

    async def test_what_is_refused(self):
        press = await self.report(**{"A link to proof": "not a link"})
        self.assertIn("isn't a web address", press.words())
        press = await self.report(**{"Who is it about?": [self.wren]})
        self.assertIn("yourself", press.words())
        self.assertEqual(self.server.logs.messages, [])
        for _ in range(3):
            await self.report()
        self.assertIn("Give staff a moment", (await self.report()).words())
        self.server.logs.can[1] = True
        press = await self.use(commands.report, self.server.player)
        self.assertIn("Reports are off", press.words())

    async def test_a_message_can_be_reported_where_it_is(self):
        message = self.news.said(self.server.player, "you are all ****")
        message.jump_url = "https://discord.com/channels/1/210/5"
        press = self.by(self.wren)
        await commands.report_message.callback(press, message)
        form = press.response.modal
        self.assertNotIn("Who is it about?", cards.fields(form))
        await cards.submit(form, {"What happened?": "Insults"}, self.by(self.wren))
        await background.settled()
        self.assertIn("you are all", cards.words(self.server.logs.messages[0].view))
        self.assertIn(
            "https://discord.com/channels/1/210/5", str(self.server.logs.messages[0].view.to_components())
        )

    async def test_the_buttons_work_after_a_restart(self):
        await self.report()
        ids = {
            getattr(item, "custom_id", "") for c in reports.listeners(self.bot) for item in c.walk_children()
        }
        self.assertIn("spinback:report:done:1", ids)

    async def test_the_hub_has_it(self):
        press = self.by(self.wren)
        await PlayerHub(self.bot, self.server, self.wren).show(press)
        press = await cards.press(press.card, "Report", self.by(self.wren))
        self.assertIn("What happened?", cards.fields(press.response.modal))


class LookUpTests(ModerationCase):
    async def test_right_click_on_somebody(self):
        press = self.by()
        await commands.look_up.callback(press, self.server.player)
        self.assertIn("Kestrel", press.words())

    def test_a_record_in_words(self):
        row = {
            "actor_id": 50,
            "action": "timeout",
            "metadata": "member=7; minutes=1440; x",
            "created_at": utcnow().isoformat(),
        }
        self.assertIn("**Time-out of 1 day** for <@7>", records.line(row, named=True))
        self.assertIsNotNone(MemberPages)


if __name__ == "__main__":
    unittest.main()
