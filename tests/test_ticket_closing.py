"""Closing a ticket, what the player gets, and the rating (spinback/tickets/closing.py, player_updates.py, rating.py)."""

import asyncio
import gzip
import os
import unittest
from datetime import timedelta
from unittest import mock

import cards
from spinback.core import background
from spinback.core.utils import utcnow
from spinback.tickets import quiet, rating, tools
from spinback.tickets.closing import transcript_file
from spinback.tickets.player_updates import AWAY_SECONDS, REPLY_DM_GAP_SECONDS, PlayerUpdates
from spinback.ui import kit
from test_ticket_live import refuse
from test_ticket_tools import ToolsCase


class ClosingTests(ToolsCase):
    async def close(self, reason="Solved"):
        await self.service.close(self.channel, self.server.moderator, reason)
        await background.settled()

    async def test_the_chat_goes_to_the_log_and_to_the_player_and_the_channel_goes(self):
        self.db.set_claim("AB12CD34", 50)
        self.channel.said(self.server.player, "my Gems are missing")
        await self.close("Gems given back")

        (log,) = self.server.logs.messages
        words = cards.words(log.view)
        self.assertIn("## 🔒 Ticket closed: Billing", words)
        self.assertIn("**Why:** Gems given back", words)
        self.assertEqual([f.filename for f in log.attachments], ["eu-billing-kestrel-transcript.txt"])

        (dm,) = self.server.player.dms
        words = cards.words(dm.view)
        self.assertIn("**Why:** Gems given back", words)
        self.assertIn("**Server:** SpinBack 6X", words)
        self.assertEqual(len(dm.attachments), 1)
        self.assertEqual(cards.labels(dm.view), ["1", "2", "3", "4", "5"])

        row = self.db.ticket("AB12CD34")
        self.assertEqual(
            (row["status"], row["closed_by"], row["close_reason"]), ("closed", 50, "Gems given back")
        )
        self.assertTrue(self.channel.deleted)

    def test_a_long_chat_is_packed_when_discord_would_not_take_it(self):
        self.assertEqual(
            transcript_file("ticket-1", "hello", limit=1000), ("ticket-1-transcript.txt", b"hello")
        )
        words = "player: my base is gone\n" * 5000
        name, data = transcript_file("ticket-1", words, limit=10_000)
        self.assertEqual(name, "ticket-1-transcript.txt.gz")
        self.assertLess(len(data), 10_000)
        self.assertEqual(gzip.decompress(data).decode(), words)

    async def refused(self, words):
        with self.assertRaises(kit.Refused) as no:
            await self.close()
        self.assertIn(words, no.exception.title)
        self.assertEqual(self.row["status"], "open")
        self.assertFalse(self.channel.deleted)
        return no.exception

    async def test_without_a_log_channel_it_stays_open(self):
        self.db.upsert_config(1, logs_channel=None)
        self.assertIn("/setup tickets", (await self.refused("The ticket log channel is gone")).more)

    async def test_when_the_log_cannot_be_written_it_stays_open(self):
        self.server.logs.refuse = refuse(500)
        with self.assertLogs("spinback.tickets.closing", "ERROR"):
            await self.refused("The chat couldn't be saved")

    async def test_when_the_chat_cannot_be_read_it_stays_open(self):
        async def broken(*_a, **_k):
            raise refuse(500)

        self.service.transcript = broken
        with self.assertLogs("spinback.tickets.closing", "ERROR"):
            await self.refused("The chat couldn't be read")

    async def test_a_chat_too_long_for_discord_stays_open(self):
        self.server.filesize_limit = 10
        with self.assertLogs("spinback.tickets.closing", "ERROR"):
            await self.refused("The chat is too long to save")

    async def test_a_channel_that_will_not_go_is_said(self):
        async def stays(**_more):
            raise refuse(403)

        self.channel.delete = stays
        with self.assertRaises(kit.Refused) as no, self.assertLogs("spinback.tickets.closing", "WARNING"):
            await self.close()
        self.assertIn("The ticket is closed, but the channel is still here", no.exception.title)
        self.assertEqual(self.db.ticket("AB12CD34")["status"], "closed")

    async def test_someone_with_private_messages_off_changes_nothing(self):
        self.server.player.dms_closed = True
        await self.close()
        self.assertTrue(self.channel.deleted)

    async def test_with_private_messages_off_on_the_bot_only_the_rating_is_asked(self):
        with mock.patch.dict(os.environ, {"PLAYER_DMS": "0"}):
            await self.close()
        self.assertIn("### ⭐ How did we do?", self.server.player.words())
        self.assertNotIn("Your ticket is closed", self.server.player.words())

    async def test_typing_close_gives_ten_seconds_to_change_your_mind(self):
        self.service.close_grace = 5
        task = asyncio.ensure_future(self.service.close_on_request(self.channel))
        await asyncio.sleep(0.01)
        goodbye = self.channel.messages[-1]
        self.assertRegex(cards.words(goodbye.view), r"It closes <t:\d+:R>")
        press = self.server.press(self.server.moderator, self.channel)
        await cards.press(goodbye.view, "Keep it open", press)
        await task
        self.assertFalse(self.channel.deleted)
        self.assertIn("stays open", press.words())
        self.assertEqual(cards.items(goodbye.view), [], "the button is gone")
        self.assertIn("Closing your ticket", cards.words(goodbye.view), "and the words are still there")
        self.assertIn("👍 This ticket stays open.", self.channel.words())

    async def test_only_the_player_and_staff_keep_it_open(self):
        self.service.close_grace = 0.05
        task = asyncio.ensure_future(self.service.close_on_request(self.channel))
        await asyncio.sleep(0.01)
        friend = self.server.press(cards.SimpleNamespace(id=77), self.channel)
        await cards.press(self.channel.messages[-1].view, "Keep it open", friend)
        self.assertIn("Only for the player and staff", friend.words())
        await task
        self.assertTrue(self.channel.deleted)

    async def test_writing_dont_close_stops_it_too(self):
        self.service.close_grace = 5
        task = asyncio.ensure_future(self.service.close_on_request(self.channel))
        await asyncio.sleep(0.01)
        self.service.on_ticket_message(
            self.channel.said(self.server.player, "NO wait dont close it"), self.channel.row()
        )
        await task
        self.assertFalse(self.channel.deleted)
        self.assertTrue(self.db.has_audit("AB12CD34", "ai_close_cancelled"))

    async def test_asking_twice_closes_it_once(self):
        self.service.close_grace = 0.05
        await asyncio.gather(
            self.service.close_on_request(self.channel), self.service.close_on_request(self.channel)
        )
        self.assertEqual(self.channel.words().count("Closing your ticket"), 1)
        self.assertTrue(self.channel.deleted)

    async def test_keeping_it_open_is_too_late_once_it_closes(self):
        seen = []

        async def close(channel, _closer, _reason):
            try:
                self.service.keep_open(channel.id, self.server.player)
            except kit.Refused as no:
                seen.append(no.title)

        self.service.close = close
        await self.service.close_on_request(self.channel)
        self.assertEqual(seen, ["Too late"])

    async def test_after_a_restart_the_old_button_says_that_the_ticket_is_still_open(self):
        press = self.server.press(self.server.player, self.channel)
        await cards.press(tools.listeners(self.service), "Keep it open", press)
        self.assertIn("This ticket is still open", press.words())
        self.db.update_ticket("AB12CD34", status="closed")
        press = self.server.press(self.server.player, self.channel)
        await cards.press(tools.listeners(self.service), "Keep it open", press)
        self.assertIn("Too late", press.words())

    async def test_an_answer_the_ai_is_still_writing_never_comes_after_the_goodbye(self):
        stopped = []
        self.service.assistant = cards.SimpleNamespace(cancel_pending=stopped.append)
        await self.service.close_on_request(self.channel)
        self.assertEqual(stopped, [self.channel.id])

    async def test_what_happened_is_written_down_once(self):
        await self.service.close_on_request(self.channel, from_ai=True)  # the AI helper did that itself
        self.assertFalse(self.db.has_audit("AB12CD34", "ai_auto_closed"))
        self.assertEqual(self.channel.row()["close_reason"], "The player was done with it")

    async def test_when_closing_fails_staff_are_asked(self):
        self.db.upsert_config(1, logs_channel=None)
        await self.service.close_on_request(self.channel)
        self.assertIn("### 📣 This ticket has to be closed by hand\n<@&15>", self.channel.words())
        self.assertIn("The ticket log channel is gone", self.channel.words())


class PrivateMessageTests(ToolsCase):
    def setUp(self):
        super().setUp()
        self.updates = PlayerUpdates()
        self.player = self.server.player

    def answer(self, words="Hi! What is your gamer tag?"):
        return self.channel.said(self.server.moderator, words)

    async def test_who_has_the_ticket(self):
        self.assertTrue(await self.updates.claimed(self.player, self.server.moderator, self.channel))
        self.assertIn("### ✋ Fennick has your ticket", self.player.words())
        self.assertEqual(cards.items(self.player.dms[0].view)[0].url, self.channel.jump_url)
        self.assertFalse(await self.updates.claimed(self.player, self.player, self.channel), "nobody to tell")

    async def test_an_answer_is_told_only_to_who_is_away_and_not_too_often(self):
        self.updates.owner_wrote("AB12CD34", now=1000)
        away = 1000 + AWAY_SECONDS
        for moment, told in (
            (1060, False),
            (away, True),
            (away + 60, False),
            (away + REPLY_DM_GAP_SECONDS, True),
        ):
            sent = await self.updates.staff_replied(self.player, self.answer(), "AB12CD34", now=moment)
            self.assertEqual(sent, told, moment)
        self.assertIn(
            "### 💬 Fennick answered in your ticket\n> Hi! What is your gamer tag?", self.player.words()
        )

    async def test_long_answers_are_shortened_and_nobody_is_pinged(self):
        await self.updates.staff_replied(
            self.player, self.answer("@everyone\n" + "x" * 600), "AB12CD34", now=0
        )
        self.assertIn("…", self.player.words())
        self.assertNotIn("@everyone", self.player.words())
        await self.updates.staff_replied(self.player, self.answer(""), "OTHER", now=0)
        self.assertIn("They sent a picture or a file.", self.player.words())

    async def test_a_file_the_player_cannot_take_is_left_out(self):
        send, tries = self.player.send, []

        async def small(content=None, **more):
            tries.append("file" in more)
            if "file" in more:
                raise refuse(413)
            return await send(content, **more)

        self.player.send = small
        self.assertTrue(
            await self.updates.closed(self.player, self.channel, self.row, "Solved", "t.txt", b"chat")
        )
        self.assertEqual(tries, [True, False])
        self.assertNotIn("Here is your copy", self.player.words())

    async def test_it_can_be_switched_off(self):
        with mock.patch.dict(os.environ, {"PLAYER_DMS": "0"}):
            self.assertFalse(await self.updates.claimed(self.player, self.server.moderator, self.channel))
        self.assertFalse(await self.updates.claimed(None, self.server.moderator, self.channel))
        self.assertEqual(self.player.dms, [])


class RatingTests(ToolsCase):
    def setUp(self):
        super().setUp()
        self.db.update_ticket("AB12CD34", status="closed", claimed_by=50, closed_by=50, close_reason="Solved")
        self.card = kit.Card(kit.row(*rating.stars(self.db, "AB12CD34")), timeout=None)

    async def rate(self, stars, user=None):
        press = self.server.press(user or self.server.player)
        await cards.press(self.card, str(stars), press)
        await background.settled()
        return press

    async def test_a_star_is_saved_and_thanked_for(self):
        press = await self.rate(5)
        self.assertEqual(self.db.feedback_for("AB12CD34")["score"], 5)
        self.assertIn("### ⭐⭐⭐⭐⭐ Thank you!", press.words())
        self.assertEqual(self.server.logs.messages, [], "staff only hear about low ratings by themselves")
        await self.rate(3)
        self.assertEqual(self.db.feedback_for("AB12CD34")["score"], 3)

    async def test_only_the_player_rates(self):
        press = await self.rate(1, self.server.moderator)
        self.assertIn("Only for the player", press.words())
        self.assertIsNone(self.db.feedback_for("AB12CD34"))

    async def test_a_low_rating_is_told_to_staff_once(self):
        await self.rate(1)
        await self.rate(2)
        (alert,) = self.server.logs.messages
        words = cards.words(alert.view)
        self.assertIn("### ⚠️ A low rating\n⭐ 1 out of 5", words)
        self.assertIn("**Handled by:** <@50>", words)
        self.assertIn("**Closed with:** Solved", words)

    async def test_low_rating_alerts_can_be_off(self):
        with mock.patch.dict(os.environ, {"FEEDBACK_ALERT_STARS": "0"}):
            await self.rate(1)
        self.assertEqual(self.server.logs.messages, [])

    async def test_a_comment_goes_to_staff_with_the_rating(self):
        press = await self.rate(5)
        more = self.server.press()
        await cards.press(press.answers[-1]["view"], "Tell us more", more)
        sent = self.server.press()
        await cards.submit(more.response.modal, {"How did we do?": "Great   help,\nthanks"}, sent)
        await background.settled()
        self.assertIn("Staff will read it", sent.words())
        self.assertEqual(rating.comment(self.db, "AB12CD34"), "Great help, thanks")
        words = self.server.logs.words()
        self.assertIn("### 💬 A player said something\n⭐⭐⭐⭐⭐ 5 out of 5", words)
        self.assertIn("> Great help, thanks", words)

    def test_the_stars_work_after_a_restart(self):
        self.assertTrue(self.card.is_persistent())
        self.assertEqual(
            [b.custom_id for b in cards.items(self.card)],
            [f"spinback:feedback:AB12CD34:{n}" for n in range(1, 6)],
        )


class QuietTicketTests(ToolsCase):
    def silent(self, hours, **more):
        self.db.update_ticket(
            "AB12CD34", last_activity_at=(utcnow() - timedelta(hours=hours)).isoformat(), **more
        )

    async def check(self):
        await quiet.check(self.service, self.channel, self.row, hours=24)
        await background.settled()

    async def answer(self, label, user=None, card=None):
        press = self.server.press(user or self.server.player)
        await cards.press(card or self.server.player.dms[-1].view, label, press)
        await background.settled()
        return press

    async def test_the_player_is_asked_once_whether_they_still_need_help(self):
        self.silent(30)
        await self.check()
        self.assertEqual(self.server.player.dms, [], "not yet: that is after twice as long")
        self.silent(50)
        await self.check()
        await self.check()
        (dm,) = self.server.player.dms
        words = cards.words(dm.view)
        self.assertIn("### 🕒 Do you still need help?", words)
        self.assertRegex(words, r"It closes <t:\d+:R>")
        self.assertEqual(cards.labels(dm.view), ["Keep it open", "Get staff", "Close it", "Open your ticket"])
        self.assertIsNotNone(self.row["auto_close_at"])

    async def test_keeping_it_open_starts_the_clock_again(self):
        self.silent(50)
        await self.check()
        press = await self.answer("Keep it open")
        self.assertIn("Your ticket stays open", press.words())
        self.assertEqual(press.response.sent, [], "the question itself changes")
        self.assertIsNone(self.row["auto_close_at"])
        self.assertIn("### 📣 The player still needs help", self.channel.words())

    async def test_get_staff_and_close_it(self):
        self.silent(50, claimed_by=50)
        await self.check()
        await self.answer("Get staff")
        self.assertIsNone(self.row["claimed_by"], "somebody else may take it")
        self.assertIn("### 📣 The player asks for a person", self.channel.words())
        await self.answer("Close it")
        self.assertTrue(self.channel.deleted)

    async def test_nobody_else_and_not_after_it_closed(self):
        self.silent(50)
        await self.check()
        self.assertIn("no longer", (await self.answer("Keep it open", self.server.moderator)).words())
        self.db.update_ticket("AB12CD34", status="closed")
        self.assertIn("no longer", (await self.answer("Keep it open")).words())

    async def test_someone_with_private_messages_off_is_asked_in_the_ticket(self):
        self.server.player.dms_closed = True
        self.silent(50)
        await self.check()
        (question,) = self.channel.messages
        self.assertIn("<@7>", cards.words(question.view))
        self.assertEqual([u.id for u in question.sent["allowed_mentions"].users], [7])
        self.assertIsNotNone(self.row["auto_close_at"])
        await self.answer("Keep it open", card=question.view)
        self.assertIsNone(self.row["auto_close_at"])

    async def test_after_a_day_without_an_answer_it_closes(self):
        self.silent(50)
        await self.check()
        self.db.update_ticket("AB12CD34", auto_close_at=(utcnow() - timedelta(minutes=1)).isoformat())
        await self.check()
        self.assertTrue(self.channel.deleted)
        self.assertIn("nobody wrote", self.db.ticket("AB12CD34")["close_reason"])

    async def test_when_the_player_left_the_server_nobody_is_asked(self):
        self.silent(1, owner_left=1)
        await self.check()
        self.assertEqual(self.server.player.dms, [])
        self.assertIsNotNone(self.row["auto_close_at"])

    async def test_a_player_discord_cannot_find_has_left(self):
        self.server.members.remove(self.server.player)
        self.silent(50)
        await self.check()
        self.assertEqual(self.row["owner_left"], 1)
        self.assertIsNotNone(self.row["auto_close_at"])

    async def test_when_discord_does_not_answer_it_tries_again_later(self):
        self.server.members.remove(self.server.player)

        async def silent(_user_id):
            raise refuse(500)

        self.server.fetch_member = silent
        self.silent(50)
        await self.check()
        self.assertIsNone(self.row["inactivity_notice_at"])
        self.assertEqual(self.row["owner_left"], 0)


if __name__ == "__main__":
    unittest.main()
