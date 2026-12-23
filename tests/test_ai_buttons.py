"""The buttons under the AI helper's answers, and "Teach it" in its log (spinback/ai/actions.py and ai_log.py)."""

import unittest
from types import SimpleNamespace
from unittest import mock

import cards
from spinback.ai import actions, ai_log
from spinback.ai.assistant import REPLY_SCHEMA, TicketAssistant, parse_reply
from spinback.ai.providers import JSON_INSTRUCTION
from spinback.core import background
from spinback.tickets import saved_replies
from spinback.ui import kit
from test_ai import settings
from test_ticket_live import TicketCase


class GameBot:
    configured = True

    def __init__(self, result):
        self.result, self.calls = result, []

    async def unlink(self, guild_id, user_id):
        self.calls.append((guild_id, user_id))
        return self.result


class OfferTests(unittest.TestCase):
    def test_what_the_ai_can_offer_is_part_of_its_answer(self):
        self.assertIn("action", REPLY_SCHEMA["required"])
        self.assertIn("close_ticket", JSON_INSTRUCTION)
        for wanted, understood in (
            ('"Close_Ticket"', "close_ticket"),
            ('"add_teammate"', "add_teammate"),
            ('"send_transcript"', "send_transcript"),
            ('"ban_everyone"', "none"),
            ("null", "none"),
        ):
            answer = parse_reply(f'{{"reply": "x", "action": {wanted}}}')
            self.assertEqual(answer.action, understood)

    def test_unlinking_needs_the_game_bot(self):
        database = mock.Mock()
        self.assertNotIn("unlink_account", TicketAssistant(database, settings=settings()).available_actions())
        linked = TicketAssistant(database, settings=settings(), rce=GameBot({}))
        self.assertIn("unlink_account", linked.available_actions())


class ButtonCase(TicketCase):
    def setUp(self):
        super().setUp()
        self.channel = self.server.ticket()
        self.assistant = self.service.assistant = TicketAssistant(self.db, settings=settings())

    async def press(self, kind, label, user=None):
        """Somebody presses this button under an answer. Its message is `press.message`."""
        card = kit.Card("🤖 **AI helper**\nPress it.", actions.buttons(self.service, kind), timeout=None)
        press = self.server.press(user, self.channel, message=await self.channel.send(view=card))
        await cards.press(card, label, press)
        await background.settled()
        return press


class ButtonTests(ButtonCase):
    async def test_buttons_keep_working_after_a_restart(self):
        self.assertTrue(actions.listeners(self.service).is_persistent())
        known = {item.custom_id for item in cards.items(actions.listeners(self.service))}
        for kind in (
            "answer",
            "check_in",
            "close_ticket",
            "unlink_account",
            "add_teammate",
            "send_transcript",
        ):
            card = kit.Card(actions.buttons(self.service, kind), timeout=None)
            self.assertLessEqual({item.custom_id for item in cards.items(card)}, known)
        self.assertEqual(
            known,
            {
                f"spinback:ai:{name}"
                for name in ("solved", "staff", "close", "keep", "unlink", "leave", "add", "copy")
            },
        )

    async def test_that_fixed_it_closes_the_ticket(self):
        press = await self.press("answer", "That fixed it")
        self.assertTrue(self.channel.deleted)
        row = self.channel.row()
        self.assertEqual((row["status"], row["close_reason"]), ("closed", "Solved with the AI helper"))
        self.assertTrue(self.db.has_audit("AB12CD34", "ai_solved"))
        self.assertFalse(self.db.has_audit("AB12CD34", "ai_auto_closed"))  # it would count twice
        self.assertIn("👋 Closing your ticket", self.channel.words())
        self.assertEqual(cards.labels(press.message.view), [])

    async def test_that_fixed_it_only_tells_staff_when_players_may_not_close(self):
        with mock.patch.dict("os.environ", {"AI_PLAYER_CLOSE": "0"}):
            press = await self.press("answer", "That fixed it")
        self.assertFalse(self.channel.deleted)
        self.assertEqual(self.channel.row()["status"], "close_requested")
        self.assertIn("Staff will close it", press.words())
        self.assertIn("📣 The player is done", self.channel.words())

    async def test_only_the_player_can_say_so(self):
        for label in ("That fixed it", "Get staff"):
            press = await self.press("answer", label, self.server.moderator)
            self.assertIn("Only for the player", press.words())
        self.assertFalse(self.channel.deleted)
        self.assertFalse(self.db.has_audit("AB12CD34", "ai_solved"))

    async def test_getting_staff(self):
        press = await self.press("answer", "Get staff")
        self.assertIn("📣 The player asks for a person", self.channel.words())
        self.assertIn("Staff were called", press.words())
        self.assertEqual(cards.labels(press.message.view), [])
        self.assertTrue(self.db.has_audit("AB12CD34", "ai_staff_requested"))
        self.assertIsNotNone(self.db.ticket_ai("AB12CD34")["handed_off_at"])

    async def test_closing(self):
        press = await self.press("close_ticket", "Close ticket")
        self.assertTrue(self.channel.deleted)
        self.assertTrue(self.db.has_audit("AB12CD34", "ai_closed"))
        self.assertEqual(self.channel.row()["close_reason"], "Solved with the AI helper")
        self.assertEqual(press.words(), "")

    async def test_staff_can_press_close_too_and_others_can_not(self):
        friend = type(self.server.player)(self.server, 8, "Bramble")
        press = await self.press("close_ticket", "Close ticket", friend)
        self.assertIn("Only for the player and staff", press.words())
        self.assertFalse(self.channel.deleted)
        await self.press("close_ticket", "Close ticket", self.server.moderator)
        self.assertTrue(self.channel.deleted)
        self.assertEqual(self.channel.row()["close_reason"], "Closed by staff in the ticket")

    async def test_not_yet(self):
        press = await self.press("check_in", "Not yet")
        self.assertIn("This ticket stays open", press.words())
        self.assertEqual(cards.labels(press.message.view), [])
        self.assertFalse(self.channel.deleted)

    async def test_unlinking(self):
        self.assistant.rce = GameBot({"unlinked": True, "gamerTag": "Rusty_Bob"})
        press = await self.press("unlink_account", "Unlink my gamer tag")
        self.assertEqual(self.assistant.rce.calls, [(1, 7)])
        self.assertIn("🔓 <@7> isn't linked to **Rusty\\_Bob** any more.", self.channel.words())
        self.assertIn("✅ Unlinked", press.words())
        self.assertIn("`/link`", press.words())
        self.assertTrue(self.db.has_audit("AB12CD34", "ai_unlinked"))
        self.assertEqual(cards.labels(press.message.view), [])

    async def test_unlinking_is_only_for_the_player(self):
        self.assistant.rce = GameBot({"unlinked": True})
        press = await self.press("unlink_account", "Unlink my gamer tag", self.server.owner)
        self.assertIn("Only for the player", press.words())
        self.assertEqual(self.assistant.rce.calls, [])

    async def test_unlinking_when_the_game_bot_is_away_is_for_staff(self):
        self.assistant.rce = GameBot(None)
        press = await self.press("unlink_account", "Unlink my gamer tag")
        self.assertIn("I asked staff to do it", press.words())
        self.assertIn("📣 The player wants their gamer tag unlinked", self.channel.words())
        self.assertEqual(cards.labels(press.message.view), [])

    async def test_nothing_to_unlink(self):
        self.assistant.rce = GameBot({"unlinked": False, "reason": "not_linked"})
        press = await self.press("unlink_account", "Unlink my gamer tag")
        self.assertIn("There's nothing to unlink", press.words())
        self.assertFalse(self.db.has_audit("AB12CD34", "ai_unlinked"))

    async def test_a_link_that_changed_can_be_tried_again(self):
        self.assistant.rce = GameBot({"unlinked": False, "reason": "changed"})
        press = await self.press("unlink_account", "Unlink my gamer tag")
        self.assertIn("Press the button again", press.words())
        self.assertEqual(cards.labels(press.message.view), ["Unlink my gamer tag", "Leave it linked"])

    async def test_leaving_it_linked(self):
        press = await self.press("unlink_account", "Leave it linked")
        self.assertIn("Nothing was changed", press.words())
        self.assertEqual(cards.labels(press.message.view), [])

    async def test_adding_a_teammate(self):
        press = await self.press("add_teammate", "Add a teammate")
        picker = press.answers[0]["view"]
        self.assertIn("Who should see this ticket?", cards.words(picker))
        self.assertTrue(press.answers[0]["ephemeral"])
        friend = type(self.server.player)(self.server, 8, "Bramble")
        again = self.server.press(None, self.channel)
        await cards.pick(picker, [friend], again)
        self.assertIn("✅ **Added** <@8> can see this ticket", again.words())
        self.assertIn("➕ <@7> added <@8> to this ticket.", self.channel.words())
        # A second try says why it doesn't work, on the same card.
        twice = self.server.press(None, self.channel)
        await cards.pick(again.answers[-1]["view"], [friend], twice)
        self.assertIn("Bramble can see this ticket already", twice.words())

    async def test_somebody_who_is_not_here_can_not_be_added(self):
        press = await self.press("add_teammate", "Add a teammate")
        again = self.server.press(None, self.channel)
        await cards.pick(press.answers[0]["view"], [SimpleNamespace(id=9)], again)
        self.assertIn("They aren't on this server", again.words())

    async def test_a_copy_in_private(self):
        self.channel.said(self.server.player, "my kit is gone")
        press = await self.press("send_transcript", "Send me a copy")
        self.assertIn("Your copy of the chat", self.server.player.words())
        sent = self.server.player.dms[0].sent["file"]
        self.assertTrue(sent.filename.endswith("-transcript.txt"))
        self.assertIn(b"my kit is gone", sent.fp.read())
        self.assertIn("It's in your private messages", press.words())
        self.assertTrue(self.db.has_audit("AB12CD34", "ai_transcript_sent"))

    async def test_a_copy_right_here_when_private_messages_are_closed(self):
        self.server.player.dms_closed = True
        press = await self.press("send_transcript", "Send me a copy")
        answer = press.answers[-1]
        self.assertTrue(answer["ephemeral"])
        self.assertTrue(answer["file"].filename.endswith("-transcript.txt"))
        self.assertIn("Only you can see this", cards.words(answer))

    async def test_a_copy_is_only_for_the_player(self):
        press = await self.press("send_transcript", "Send me a copy", self.server.moderator)
        self.assertIn("Only for the player", press.words())

    async def test_a_closed_ticket(self):
        self.db.update_ticket("AB12CD34", status="closed")
        for kind, label in (
            ("answer", "That fixed it"),
            ("check_in", "Not yet"),
            ("add_teammate", "Add a teammate"),
        ):
            press = await self.press(kind, label)
            self.assertIn("This ticket is closed", press.words())


class TeachingTests(ButtonCase):
    async def open_form(self, user=None):
        await ai_log.post(
            self.server,
            self.db,
            "ai_knowledge_gap",
            title="The AI helper didn't know this",
            lines=[f"**Question:** {ai_log.clip('When is the *EU* wipe?')}"],
            ticket_id="AB12CD34",
            channel=self.channel,
        )
        message = self.server.logs.messages[-1]
        press = self.server.press(user or self.server.moderator, self.server.logs, message=message)
        await cards.press(ai_log.listeners(self.db), "Teach it", press)
        return message, press

    async def test_teaching_the_answer(self):
        message, press = await self.open_form()
        form = press.response.modal
        self.assertEqual(cards.fields(form)["The question"].default, "When is the *EU* wipe?")
        sent = self.server.press(self.server.moderator, self.server.logs, message=message)
        await cards.submit(form, {"The answer": "Every Friday at 8 pm UK time."}, sent)
        self.assertEqual(
            saved_replies.get_reply(self.db, 1, "When is the *EU* wipe?"), "Every Friday at 8 pm UK time."
        )
        words = self.server.logs.words()
        self.assertIn("✅ **<@50> taught it the answer:** Every Friday at 8 pm UK time.", words)
        self.assertEqual(cards.labels(message.view), [])

    async def test_only_staff_can_teach_it(self):
        _message, press = await self.open_form(self.server.player)
        self.assertIsNone(press.response.modal)
        self.assertIn("Only for staff", press.words())

    async def test_other_cards_in_the_log_have_no_button(self):
        await ai_log.post(self.server, self.db, "ai_reply", title="The AI helper answered")
        self.assertEqual(cards.labels(self.server.logs.messages[-1].view), [])


if __name__ == "__main__":
    unittest.main()
