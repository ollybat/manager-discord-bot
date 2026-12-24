"""Who gets an answer to a message in a ticket: the AI helper, the line of waiting players, or nobody."""

import unittest
from types import SimpleNamespace

import cards
from spinback.ai.assistant import TicketAssistant, strip_mentions
from spinback.core import background
from spinback.tickets import reply_tracker
from spinback.tickets.service import bot_was_tagged
from test_ai import settings
from test_ticket_live import TicketCase

BOT_ID = 999


class TaggingTests(unittest.TestCase):
    def test_bot_was_tagged(self):
        def message(content, me=BOT_ID):
            guild = SimpleNamespace(me=SimpleNamespace(id=me)) if me else None
            return SimpleNamespace(content=content, guild=guild)

        self.assertTrue(bot_was_tagged(message(f"<@{BOT_ID}> help")))
        self.assertTrue(bot_was_tagged(message(f"hey <@!{BOT_ID}>")))
        self.assertFalse(bot_was_tagged(message("<@123> hi")))
        self.assertFalse(bot_was_tagged(message("<@&999> role ping")))
        self.assertFalse(bot_was_tagged(message(f"<@{BOT_ID}>", me=None)))

    def test_strip_mentions(self):
        self.assertEqual(strip_mentions(f"<@{BOT_ID}> what now?"), "what now?")
        self.assertEqual(strip_mentions("<@!1> <@&2>"), "")


class RoutingTests(TicketCase):
    def setUp(self):
        super().setUp()
        self.db.set_ai_settings(1, enabled=True, actor_id=1)
        self.assistant = self.service.assistant = TicketAssistant(self.db, settings=settings())
        self.started, self.tagged = [], []
        self.service.start_assistant = lambda channel, row=None, **_: self.started.append(channel)

        async def answer_mention(_message, _row, *, from_staff, on_answer=None):
            self.tagged.append(from_staff)
            return True

        self.assistant.answer_mention = answer_mention
        self.channel = self.server.ticket()

    async def says(self, who, words):
        self.service.on_ticket_message(self.channel.said(who, words), self.channel.row())
        await background.settled()

    async def test_what_the_player_writes_goes_to_the_ai(self):
        await self.says(self.server.player, "my kit is gone")
        self.assertEqual(self.started, [self.channel])
        self.assertIsNotNone(reply_tracker.waiting_since(self.db, "AB12CD34"))

    async def test_a_tag_gets_an_answer_even_when_claimed(self):
        self.db.update_ticket("AB12CD34", claimed_by=50)
        self.assertFalse(self.assistant.can_reply(self.channel.row()))
        await self.says(self.server.player, f"<@{BOT_ID}> where is my VIP?")
        await self.says(self.server.moderator, f"<@{BOT_ID}> summarise")
        self.assertEqual(self.tagged, [False, True])
        self.assertEqual(self.started, [])  # no second, automatic answer after the one to the tag

    async def test_the_first_answer_from_staff_takes_the_ticket(self):
        await self.says(self.server.moderator, "Hi, looking now")
        self.assertEqual(self.channel.row()["claimed_by"], 50)
        self.assertIn("✋ <@50> is handling this ticket.", self.channel.words())
        self.assertTrue(self.db.ticket_ai("AB12CD34")["paused"])
        self.assertIsNone(reply_tracker.waiting_since(self.db, "AB12CD34"))
        await self.says(self.server.owner, "I can help too")
        self.assertEqual(self.channel.row()["claimed_by"], 50)

    async def test_a_friend_in_the_ticket_changes_nothing(self):
        friend = type(self.server.player)(self.server, 8, "Bramble")
        await self.says(friend, "hello")
        await self.says(friend, "close this ticket")
        self.assertIsNone(self.channel.row()["claimed_by"])
        self.assertEqual(self.started, [])
        self.assertFalse(self.channel.deleted)

    async def test_the_player_asks_to_close_it(self):
        await self.says(self.server.player, "please delete my ticket")
        self.assertTrue(self.channel.deleted)
        self.assertTrue(self.db.has_audit("AB12CD34", "ai_auto_closed"))

    async def test_staff_who_opened_a_ticket_are_its_player(self):
        self.server.player.own_roles.append(self.server.roles_by_key["moderator"])
        await self.says(self.server.player, "my own base got raided")
        self.assertIsNone(self.channel.row()["claimed_by"])
        await self.says(self.server.player, "please delete my ticket")
        self.assertTrue(self.db.has_audit("AB12CD34", "ai_auto_closed"))

    async def test_staff_write_close(self):
        await self.says(self.server.moderator, "I'll close this once you send the clip")
        self.assertFalse(self.channel.deleted)
        await self.says(self.server.moderator, "close ticket")
        self.assertTrue(self.channel.deleted)
        self.assertTrue(self.db.has_audit("AB12CD34", "staff_typed_close"))

    async def test_switched_off_the_ai_answers_a_wish_to_close(self):
        with unittest.mock.patch.dict("os.environ", {"AI_AUTO_CLOSE": "0"}):
            await self.says(self.server.player, "close it")
        self.assertFalse(self.channel.deleted)
        self.assertEqual(self.started, [self.channel])


class AnswerMentionTests(TicketCase):
    def setUp(self):
        super().setUp()
        self.db.set_ai_settings(1, enabled=True, actor_id=1)
        self.assistant = TicketAssistant(self.db, settings=settings())

    async def test_a_question_from_staff_gets_an_answer_for_staff(self):
        asked = {}

        async def ask(_system, prompt, *, images=None, structured):
            asked["prompt"], asked["structured"] = prompt, structured
            return "**Problem:** VIP missing"

        self.assistant._ask = ask
        channel = self.server.ticket(claimed_by=50)
        channel.said(self.server.player, "my VIP is missing")
        message = channel.said(self.server.moderator, f"<@{BOT_ID}> what's this about?")
        self.assertTrue(await self.assistant.answer_mention(message, channel.row(), from_staff=True))
        self.assertIn("Staff member Fennick asks you: what's this about?", asked["prompt"])
        self.assertFalse(asked["structured"])
        answer = channel.messages[-1]
        self.assertIn("**Problem:** VIP missing", cards.words(answer.view))
        self.assertEqual(cards.labels(answer.view), [])

    async def test_a_ticket_without_the_ai_is_not_answered(self):
        self.db.set_ai_settings(1, enabled=False, actor_id=1)
        self.assertFalse(self.assistant.can_answer_mention(self.server.ticket().row()))


if __name__ == "__main__":
    unittest.main()
