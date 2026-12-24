"""What the AI helper posts in a ticket: its answers with their buttons, the check-in later, and calling staff."""

import asyncio
import json
import unittest
from functools import partial
from unittest import mock

import cards
from spinback.ai import actions
from spinback.ai.assistant import (
    AUTO_CLOSE_REASON,
    SYSTEM_PROMPT,
    AssistantReply,
    TicketAssistant,
    explain_api_error,
    polish_reply,
    staff_wants_close,
    wants_close,
)
from spinback.core import background
from test_ai import settings
from test_ticket_live import TicketCase


class AnswerCase(TicketCase):
    """A ticket in which the AI helper gives the answers in `self.answers`."""

    def setUp(self):
        super().setUp()
        self.db.set_ai_settings(1, enabled=True, actor_id=1)
        self.assistant = self.service.assistant = TicketAssistant(self.db, settings=settings(max_replies=9))
        self.assistant.buttons = partial(actions.buttons, self.service)
        self.closed = []

        async def close_ticket(channel, reason):
            self.closed.append((channel.id, reason))

        self.assistant.close_ticket = close_ticket
        self.answers = []
        self.read = []

        async def reply_for(_guild, _row, history):
            self.read.append(history)
            return self.answers.pop(0)

        self.assistant.reply_for = reply_for
        self.channel = self.server.ticket()

    async def answer(self, words="help", *answer, who=None, **more):
        """The player writes `words` and the AI helper gives this answer. Gives back the message it is in."""
        self.answers.append(AssistantReply(*answer, **more))
        self.channel.said(who or self.server.player, words)
        before = len(self.channel.messages)
        posted = await self.assistant.respond(
            self.channel, self.channel.row(), on_answer=self.service.on_assistant_answer
        )
        await background.settled()
        self.assertTrue(posted)
        return self.channel.messages[before]


class AnswerTests(AnswerCase):
    async def test_an_answer_and_its_buttons(self):
        message = await self.answer("lag", "Try a wired connection.")
        words = cards.words(message.view)
        self.assertIn("🤖 **AI helper**\nTry a wired connection.", words)
        self.assertEqual(cards.labels(message.view), ["That fixed it", "Get staff"])
        self.assertTrue(words.endswith("***Powered by SpinBack***"), "like every card")
        self.assertEqual(message.sent["allowed_mentions"].to_dict(), {"parse": []})

    async def test_only_the_first_one_says_that_an_ai_wrote_it(self):
        first = await self.answer("lag", "Try a wired connection.")
        self.assertIn("-# An AI wrote this", cards.words(first.view))
        second = await self.answer("still", "Restart the router.")
        self.assertNotIn("-#", cards.words(second.view))

    async def test_only_the_newest_answer_keeps_its_buttons(self):
        first = await self.answer("lag", "Try a wired connection.")
        second = await self.answer("still", "Restart the router.")
        self.assertEqual(cards.labels(first.view), [])
        self.assertIn("Try a wired connection.", cards.words(first.view))
        self.assertEqual(cards.labels(second.view), ["That fixed it", "Get staff"])

    async def test_what_it_offers_is_a_button(self):
        self.assistant.rce = mock.Mock(
            configured=True, **{"rules_text.return_value": "", "status_text.return_value": ""}
        )
        for name in ("ensure_rules", "ensure_status", "ensure_knowledge", "player"):
            setattr(self.assistant.rce, name, mock.AsyncMock(return_value=None))
        for action, labels in (
            ("close_ticket", ["Close ticket", "Keep it open"]),
            ("unlink_account", ["Unlink my gamer tag", "Leave it linked"]),
            ("add_teammate", ["Add a teammate"]),
            ("send_transcript", ["Send me a copy"]),
        ):
            with mock.patch.dict("os.environ", {"AI_AUTO_CLOSE": "0"}):
                message = await self.answer("hi", "Press the button.", action=action)
            self.assertEqual(cards.labels(message.view), labels)

    async def test_unlinking_without_the_game_bot_is_for_staff(self):
        message = await self.answer("unlink me", "Staff do that.", action="unlink_account")
        self.assertEqual(cards.labels(message.view), [])
        self.assertIsNotNone(self.db.ticket_ai("AB12CD34")["handed_off_at"])
        self.assertIn("The player wants their gamer tag unlinked.", self.channel.words())

    async def test_calling_staff(self):
        message = await self.answer("raided!", "Staff are on the way.", True, "Raid at G12", "urgent")
        self.assertIn("-# Staff were called and will answer here.", cards.words(message.view))
        self.assertEqual(cards.labels(message.view), [])
        call, line = self.channel.messages[-2:]
        words = cards.words(call.view)
        self.assertIn("📣 The AI helper asks for a person", words)
        self.assertIn("**What it's about:** Raid at G12", words)
        self.assertIn("**Priority:** 🔴 Urgent", words)
        self.assertEqual({role.id for role in call.sent["allowed_mentions"].roles}, {11, 12, 13, 14, 15})
        self.assertIn("You're next in line", cards.words(line.view))
        self.assertEqual(self.channel.row()["priority"], "urgent")
        self.assertTrue(self.channel.name.startswith("🔴"))
        self.assertFalse(self.assistant.can_reply(self.channel.row()))
        self.assertEqual(self.db.ticket_ai("AB12CD34")["replies"], 1)

    async def test_a_lower_priority_never_replaces_a_higher_one(self):
        self.db.update_ticket("AB12CD34", priority="urgent")
        await self.answer("hi", "OK.", suggested_priority="high")
        self.assertEqual(self.channel.row()["priority"], "urgent")

    def test_a_problem_with_the_ai_service_is_explained_in_plain_words(self):
        credit = "Your credit balance is too low to access the Anthropic API."
        self.assertIn("no credits", explain_api_error(400, credit))
        self.assertIn("ANTHROPIC_API_KEY", explain_api_error(401, "invalid x-api-key"))
        self.assertIn("AI_MODEL", explain_api_error(404, "model not found"))
        self.assertIn("resume", explain_api_error(529, "overloaded"))

    async def test_when_the_ai_service_is_down_staff_are_called(self):
        from spinback.ai.assistant import AssistantUnavailable

        async def down(*_):
            raise AssistantUnavailable("Add credits")

        self.assistant.reply_for = down
        self.channel.said(self.server.player, "help")
        await self.assistant.respond(
            self.channel, self.channel.row(), on_answer=self.service.on_assistant_answer
        )
        words = self.channel.words()
        self.assertIn("Staff were called and will answer here.", words)
        self.assertNotIn("Add credits", words)  # the player doesn't need to know
        self.assertIn("Add credits", self.server.logs.words())


class ClosingByAskingTests(AnswerCase):
    async def test_the_player_is_done(self):
        message = await self.answer("please delete my ticket", "Bye!", action="close_ticket")
        self.assertIn("-# Closing this ticket, as you asked.", cards.words(message.view))
        self.assertEqual(cards.labels(message.view), [])
        self.assertEqual(self.closed, [(self.channel.id, AUTO_CLOSE_REASON)])
        self.assertTrue(self.db.has_audit("AB12CD34", "ai_auto_closed"))

    async def test_when_it_is_not_clear_there_is_a_button(self):
        friend = type(self.server.player)(self.server, 8, "Bramble")
        asked = {
            "close this ticket": friend,
            "it's fixed but don't close yet, my mate has a question": self.server.player,
        }
        self.channel.said(self.server.player, "my base got raided")
        for words, who in asked.items():
            message = await self.answer(words, "Press close.", action="close_ticket", who=who)
            self.assertEqual(cards.labels(message.view), ["Close ticket", "Keep it open"], words)
        self.assertEqual(self.closed, [])

    async def test_other_answers_never_close(self):
        await self.answer("close it", "Try relogging.")
        self.assertEqual(self.closed, [])

    async def test_it_says_nothing_while_the_ticket_closes(self):
        self.assistant.is_closing = lambda _channel_id: True
        self.channel.said(self.server.player, "ty")
        self.assertFalse(await self.assistant.respond(self.channel, self.channel.row()))
        self.assertEqual(self.read, [])

    async def test_an_answer_that_waits_can_be_stopped(self):
        asked = []

        async def respond(*_, **__):
            asked.append(1)

        self.assistant.respond = respond
        task = self.assistant.schedule(self.channel, self.channel.row(), delay=0.05)
        self.assistant.cancel_pending(self.channel.id)
        await asyncio.sleep(0.1)
        self.assertTrue(task.done())
        self.assertEqual(asked, [])


class ClosingWordsTests(unittest.TestCase):
    def check(self, asks, closes, does_not):
        for words in closes:
            self.assertTrue(asks(words), words)
        for words in does_not:
            self.assertFalse(asks(words), words)

    def test_what_players_write_when_they_are_done(self):
        self.check(
            wants_close,
            (
                "please delete my ticket",
                "get rid of it",
                "close it",
                "can you close my ticket?",
                "all good you can close it",
                "sorted thanks you can close",
                "ok close it",
                "close it bro",
                "im done close it",
                "can u close this",
                "thanks all sorted, close please",
                "ticket can be closed",
                "issue fixed you can close the ticket",
                "close ticket",
                "delete ticket",
            ),
            (
                "how do I close a ticket",
                "how do i close my ticket",
                "close this door",
                "why did you close my ticket",
                "my base",
                "done",
                "I'll close my base door tonight",
            ),
        )

    def test_not_closing_it_is_not_closing_it(self):
        self.check(
            wants_close,
            (),
            (
                "dont close my ticket",
                "do not delete this ticket",
                "don't close it yet",
                "not yet, wait",
                "wait dont close",
                "pls don't delete it",
                "no need to close",
            ),
        )

    def test_what_staff_write(self):
        self.check(
            staff_wants_close,
            ("close", "close ticket", "close this", "delete ticket", "close pls"),
            ("I'll close this once you send the clip", "can you close the gate", "closed", "close this door"),
        )


class CheckInTests(AnswerCase):
    LATER = 10**9

    async def test_it_asks_once_whether_that_fixed_it(self):
        answer = await self.answer("my door is stuck", "Try relogging.")
        self.assertEqual(await self.assistant.follow_up(), 0)  # too soon
        self.assertEqual(await self.assistant.follow_up(now=self.LATER), 1)
        message = self.channel.messages[-1]
        self.assertIn("👋 Did that fix it?\n<@7>", cards.words(message.view))
        self.assertEqual(cards.labels(message.view), ["Yes, close it", "Not yet"])
        self.assertEqual([one.id for one in message.sent["allowed_mentions"].users], [7])
        self.assertEqual(cards.labels(answer.view), [])
        self.assertTrue(self.db.has_audit("AB12CD34", "ai_followup"))
        self.assertEqual(await self.assistant.follow_up(now=self.LATER), 0)

    async def test_not_when_somebody_wrote_since(self):
        await self.answer("my door is stuck", "Try relogging.")
        self.channel.said(self.server.player, "one moment")
        self.assertEqual(await self.assistant.follow_up(now=self.LATER), 0)

    async def test_not_when_staff_have_it(self):
        await self.answer("my door is stuck", "Try relogging.")
        self.db.mark_ticket_ai_handed_off("AB12CD34")
        self.assertEqual(await self.assistant.follow_up(now=self.LATER), 0)

    async def test_not_after_a_call_for_staff_or_a_button(self):
        await self.answer("hi", "Press close.", action="add_teammate")
        self.assertEqual(await self.assistant.follow_up(now=self.LATER), 0)
        await self.answer("hi", "Staff are coming.", True, "x")
        self.assertEqual(await self.assistant.follow_up(now=self.LATER), 0)

    async def test_it_can_be_turned_off(self):
        await self.answer("my door is stuck", "Try relogging.")
        with mock.patch.dict("os.environ", {"AI_FOLLOWUP_MINUTES": "0"}):
            self.assertEqual(await self.assistant.follow_up(now=self.LATER), 0)


class WhatItReadsTests(AnswerCase):
    async def test_the_form_comes_first_and_the_ticket_card_is_left_out(self):
        self.db.update_ticket("AB12CD34", status="closed")
        self.answers = [AssistantReply("Hello.")]
        _press, self.channel = await self.open(details="In-game name: Kestrel\nWhat's wrong? Nothing came")
        await self.answer("hello?", "Which one?")
        text = self.read[-1].text
        self.assertTrue(
            text.startswith("Player (the form): In-game name: Kestrel | What's wrong? Nothing came\n"), text
        )
        self.assertNotIn("Only you and staff", text)
        self.assertIn("Player: hello?", text)

    async def test_an_answer_staff_sent_with_a_button_is_theirs(self):
        from spinback.tickets import actions as ticket_actions

        await ticket_actions.say(
            self.service, self.channel, self.server.moderator, "On it, give me a minute."
        )
        history = await self.assistant._history(self.channel, self.channel.row())
        self.assertIn("Staff (Fennick): On it, give me a minute.", history.text)

    async def test_its_own_answers_without_the_small_print(self):
        await self.answer("lag", "Try a wired connection.")
        await self.answer("still", "Restart the router.")
        self.assertIn("Bot: Try a wired connection.\n", self.read[-1].text)

    async def test_a_picture_from_the_form_counts_as_the_players(self):
        from test_ticket_live import upload

        self.db.update_ticket("AB12CD34", status="closed")
        self.answers = [AssistantReply("Hello.")]
        _press, channel = await self.open(files=[upload("proof.png")])
        for message in channel.messages:
            for one in message.attachments:
                one.content_type, one.size = "image/png", 1000
        history = await self.assistant._history(channel, self.db.ticket_by_channel(channel.id))
        self.assertEqual(history.images, ["https://cdn.example/1-proof.png"])


class PolishTests(unittest.TestCase):
    def test_filler_sign_offs_and_blank_lines_are_removed(self):
        text = "Restart your console.\n\n\n\nThen rejoin.\nHope this helps!"
        self.assertEqual(polish_reply(text), "Restart your console.\n\nThen rejoin.")
        self.assertEqual(polish_reply("Done. Let me know if you need anything else :)"), "Done.")
        self.assertEqual(polish_reply("Keep the helps coming."), "Keep the helps coming.")

    def test_long_replies_are_cut_at_a_sentence(self):
        short = polish_reply("First sentence here. " * 30, limit=200)
        self.assertLessEqual(len(short), 200)
        self.assertTrue(short.endswith("here. …"))

    def test_the_instructions_have_examples_and_put_the_answer_first(self):
        self.assertIn("<examples>", SYSTEM_PROMPT)
        self.assertIn("Answer first.", SYSTEM_PROMPT)

    def test_dashes_of_an_ai_become_commas(self):
        self.assertEqual(polish_reply("Restart it — then rejoin."), "Restart it, then rejoin.")
        self.assertEqual(polish_reply("Thursday 19:00–21:00"), "Thursday 19:00–21:00")


class LogTests(AnswerCase):
    async def test_every_answer_is_in_the_log(self):
        await self.answer("lag", "Try a wired connection.")
        words = self.server.logs.words()
        self.assertIn("💬 The AI helper answered", words)
        self.assertIn("**Asked:** lag", words)
        self.assertIn("**Answered:** Try a wired connection.", words)
        self.assertIn("**Player:** <@7>", words)

    async def test_what_it_did_not_know_can_be_taught(self):
        await self.answer("wipe?", "Staff will confirm.", unknown_question="When is the EU wipe?")
        told = json.loads(
            next(row["metadata"] for row in self.audits() if row["action"] == "ai_knowledge_gap")
        )
        self.assertEqual(told, {"question": "When is the EU wipe?"})
        message = next(m for m in self.server.logs.messages if "didn't know" in cards.words(m.view))
        self.assertIn("**Question:** When is the EU wipe?", cards.words(message.view))
        self.assertEqual(cards.labels(message.view), ["Teach it"])

    def audits(self):
        with self.db.connect() as db:
            return db.execute("SELECT action, metadata FROM audit_log").fetchall()


if __name__ == "__main__":
    unittest.main()
