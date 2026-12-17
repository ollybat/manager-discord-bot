import unittest
from types import SimpleNamespace

from spinback.ai.assistant import SYSTEM_PROMPT, assistant_embed, bot_icon, handover_embed, polish_reply
from spinback.brand.theme import CYAN, SKY, STEEL


class PolishTests(unittest.TestCase):
    def test_filler_sign_offs_and_blank_lines_are_removed(self):
        text = "Restart your console.\n\n\n\nThen rejoin.\nHope this helps!"
        self.assertEqual(polish_reply(text), "Restart your console.\n\nThen rejoin.")
        self.assertEqual(polish_reply("Done. Let me know if you need anything else :)"), "Done.")
        self.assertEqual(polish_reply("Keep the helps coming."), "Keep the helps coming.")

    def test_long_replies_are_cut_at_a_sentence(self):
        text = "First sentence here. " * 30
        short = polish_reply(text, limit=200)
        self.assertLessEqual(len(short), 200)
        self.assertTrue(short.endswith("here. …"))

    def test_ai_card_shows_what_happens_next(self):
        box = assistant_embed("Try a wired connection.", icon_url="https://cdn/bot.png")
        self.assertEqual(box.colour, CYAN)
        self.assertEqual(box.author.icon_url, "https://cdn/bot.png")
        self.assertIn("keep typing", box.footer.text)
        self.assertIsNotNone(box.timestamp)
        handed = assistant_embed("Staff are coming.", handed_off=True)
        self.assertEqual(handed.colour, SKY)
        self.assertIn("Staff have been notified", handed.footer.text)

    def test_handover_card_for_staff(self):
        box = handover_embed("Raid at G12, clip attached", "urgent")
        self.assertEqual(box.colour, STEEL)
        self.assertEqual(box.fields[0].value, "🔴 Urgent")
        self.assertIn("G12", box.description)

    def test_bot_icon_is_optional(self):
        self.assertIsNone(bot_icon(SimpleNamespace(me=SimpleNamespace(id=1))))
        guild = SimpleNamespace(me=SimpleNamespace(display_avatar=SimpleNamespace(url="https://cdn/a.png")))
        self.assertEqual(bot_icon(guild), "https://cdn/a.png")

    def test_prompt_has_examples_and_answer_first_rule(self):
        self.assertIn("<examples>", SYSTEM_PROMPT)
        self.assertIn("Answer first.", SYSTEM_PROMPT)


if __name__ == "__main__":
    unittest.main()


class TidyChatTests(unittest.TestCase):
    def test_only_the_newest_ai_reply_keeps_buttons(self):
        import asyncio
        import tempfile

        from spinback.ai.assistant import AssistantReply, TicketAssistant
        from test_ai import FakeChannel, make_db, msg, open_ticket, settings

        class Posted:
            def __init__(self):
                self.views = []

            async def edit(self, **kwargs):
                self.views.append(kwargs.get("view", "unchanged"))

        class Channel(FakeChannel):
            async def send(self, content=None, **kwargs):
                self.sent.append((content, kwargs))
                return Posted()

        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings(max_replies=5))

            async def reply(*args):
                return AssistantReply("Try this.")

            assistant.reply_for = reply
            channel = Channel([msg(7, "help")], row["channel_id"])
            asyncio.run(assistant.respond(channel, row, view_factory=lambda: "buttons"))
            first = assistant._buttons[channel.id]
            asyncio.run(assistant.respond(channel, row, view_factory=lambda: "buttons"))
            self.assertEqual(first.views, [None])  # old buttons removed
            self.assertIsNot(assistant._buttons[channel.id], first)

    def test_handover_ping_carries_the_card(self):
        import asyncio
        from unittest import mock

        from spinback.tickets.service import TicketService

        service = TicketService.__new__(TicketService)
        service.db = mock.Mock(configured_permission_role_ids=mock.Mock(return_value=[5]))
        role = SimpleNamespace(mention="@Staff")
        guild = SimpleNamespace(id=1, get_role=lambda role_id: role)
        sent = []

        class Channel:
            async def send(self, content=None, **kwargs):
                sent.append((content, kwargs))

        card = handover_embed("Raid at G12")
        self.assertTrue(asyncio.run(service.notify_staff(guild, Channel(), "AB12", notice="Hi", embed=card)))
        self.assertIn("@Staff", sent[0][0])
        self.assertIs(sent[0][1]["embed"], card)
