import asyncio
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import discord

from spinback.ai.assistant import AssistantReply, TicketAssistant, strip_mentions
from spinback.tickets.service import TicketService, bot_was_tagged
from spinback.tickets.tools import TOOLS, StaffToolsView, TicketControls
from test_ai import make_db, open_ticket, settings

BOT_ID = 999


def message(author_id, content="", channel="chan"):
    guild = SimpleNamespace(me=SimpleNamespace(id=BOT_ID))
    return SimpleNamespace(
        author=SimpleNamespace(id=author_id), content=content, channel=channel, guild=guild
    )


class TaggingTests(unittest.TestCase):
    def test_bot_was_tagged(self):
        self.assertTrue(bot_was_tagged(message(7, f"<@{BOT_ID}> help")))
        self.assertTrue(bot_was_tagged(message(7, f"hey <@!{BOT_ID}>")))
        self.assertFalse(bot_was_tagged(message(7, "<@123> hi")))
        self.assertFalse(bot_was_tagged(message(7, "<@&999> role ping")))
        self.assertFalse(bot_was_tagged(SimpleNamespace(content=f"<@{BOT_ID}>", guild=None)))

    def test_strip_mentions(self):
        self.assertEqual(strip_mentions(f"<@{BOT_ID}> what now?"), "what now?")
        self.assertEqual(strip_mentions("<@!1> <@&2>"), "")


class RoutingTests(unittest.TestCase):
    def _service(self, tmp):
        database = make_db(tmp)
        database.set_ai_settings(1, enabled=True, actor_id=1)
        assistant = TicketAssistant(database, settings=settings())
        service = TicketService(database, assistant)
        started, tagged = [], []
        service.start_assistant = lambda channel, row=None, **_: started.append(channel)

        async def fake_mention(msg, row, *, from_staff, on_answer=None):
            tagged.append(from_staff)
            return True

        assistant.answer_mention = fake_mention
        return database, assistant, service, started, tagged

    def test_a_tag_gets_an_answer_even_when_claimed(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, assistant, service, started, tagged = self._service(tmp)
            row = open_ticket(database, claimed_by=50)
            self.assertFalse(assistant.can_reply(row))
            self.assertTrue(assistant.can_answer_mention(row))

            async def run():
                with patch("spinback.tickets.service.staff_member", lambda member, db: member.id == 50):
                    service.on_ticket_message(message(7, f"<@{BOT_ID}> where is my VIP?"), row)
                    service.on_ticket_message(message(50, f"<@{BOT_ID}> summarise"), row)
                await asyncio.sleep(0)

            asyncio.run(run())
            self.assertEqual(tagged, [False, True])
            self.assertEqual(started, [])  # no second, automatic reply on top of the tagged one

    def test_first_staff_message_claims_the_ticket(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, assistant, service, started, tagged = self._service(tmp)
            row = open_ticket(database)
            with patch("spinback.tickets.service.staff_member", lambda member, db: member.id in {50, 51}):
                service.on_ticket_message(message(50, "Hi, looking now"), row)
                self.assertEqual(database.ticket_by_channel(row["channel_id"])["claimed_by"], 50)
                # A second staff member does not steal it.
                service.on_ticket_message(
                    message(51, "I can help too"), database.ticket_by_channel(row["channel_id"])
                )
            self.assertEqual(database.ticket_by_channel(row["channel_id"])["claimed_by"], 50)

    def test_players_and_friends_never_claim(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, assistant, service, started, tagged = self._service(tmp)
            row = open_ticket(database)
            with patch("spinback.tickets.service.staff_member", lambda member, db: False):
                service.on_ticket_message(message(8, "hello"), row)
            self.assertIsNone(database.ticket_by_channel(row["channel_id"])["claimed_by"])


class AnswerMentionTests(unittest.TestCase):
    def test_staff_question_gets_a_staff_answer_as_a_reply(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            database.set_ai_settings(1, enabled=True, actor_id=1)
            assistant = TicketAssistant(database, settings=settings())
            row = open_ticket(database, claimed_by=50)
            asked = {}

            async def fake_ask(system, prompt, *, images=None, structured):
                asked["prompt"], asked["structured"] = prompt, structured
                return "**Problem:** VIP missing"

            async def fake_history(channel, row):
                from spinback.ai.assistant import TicketHistory

                return TicketHistory(text="Player: my VIP is missing")

            assistant._ask = fake_ask
            assistant._history = fake_history
            replies = []

            class Typing:
                async def __aenter__(self):
                    return self

                async def __aexit__(self, *exc):
                    return False

            channel = SimpleNamespace(id=row["channel_id"], guild=SimpleNamespace(name="S"), typing=Typing)

            async def reply(**kwargs):
                replies.append(kwargs)

            msg = SimpleNamespace(
                channel=channel,
                content=f"<@{BOT_ID}> what's this about?",
                author=SimpleNamespace(id=50, display_name="Mod"),
                reply=reply,
            )
            self.assertTrue(asyncio.run(assistant.answer_mention(msg, row, from_staff=True)))
            self.assertIn("Staff member Mod asks you: what's this about?", asked["prompt"])
            self.assertFalse(asked["structured"])
            self.assertIn("VIP missing", replies[0]["embed"].description)

    def test_closed_or_disabled_ticket_is_not_answered(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            assistant = TicketAssistant(database, settings=settings())
            row = open_ticket(database)
            database.set_ai_settings(1, enabled=False, actor_id=1)
            self.assertFalse(assistant.can_answer_mention(row))
        self.assertIsInstance(AssistantReply(reply="x"), AssistantReply)


class ControlsTests(unittest.TestCase):
    def test_four_simple_buttons(self):
        buttons = [i for i in TicketControls(object()).children if isinstance(i, discord.ui.Button)]
        self.assertEqual([b.label for b in buttons], ["Claim", "Staff tools", "Get staff", "Close"])
        self.assertTrue(all(b.custom_id.startswith("spinback:ticket:") for b in buttons))

    def test_staff_tools_menu_fits_discord(self):
        view = StaffToolsView(SimpleNamespace())
        (select,) = view.children
        self.assertEqual(len(select.options), len(TOOLS))
        self.assertLessEqual(len(TOOLS), 25)
        for option in select.options:
            self.assertLessEqual(len(option.label), 100)
            self.assertLessEqual(len(option.description), 100)
        keys = [option.value for option in select.options]
        for key in ("claim", "transfer", "priority", "summary", "draft", "close"):
            self.assertIn(key, keys)


if __name__ == "__main__":
    unittest.main()
