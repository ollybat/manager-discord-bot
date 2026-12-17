"""Tests for the ticket upgrades: forms, transcripts and the new commands."""

import gzip
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from spinback import bot as bot_module
from spinback.ai.assistant import TicketAssistant
from spinback.tickets.service import ReimburseModal, TicketService, transcript_file
from spinback.ui.views import QUESTION_SETS, DetailsModal, RegionSelect, _question_label
from test_ai import make_db, open_ticket, settings


class TicketUpgradeTests(unittest.IsolatedAsyncioTestCase):
    def test_question_labels_fit_discord(self):
        for first, second in QUESTION_SETS.values():
            self.assertLessEqual(len(first), 45)
            self.assertLessEqual(len(second), 45)
        long = "Which shop item or purchase is this about and when did you buy it?"
        label = _question_label(long)
        self.assertLessEqual(len(label), 45)
        self.assertTrue(label.endswith("…"))

    async def test_form_shows_the_real_questions(self):
        modal = DetailsModal(TicketService(None), "raid", "Ticket Raid", "EU")
        self.assertEqual(modal.question_one.label, QUESTION_SETS["raid"][0])
        self.assertEqual(modal.question_two.label, QUESTION_SETS["raid"][1])

    async def test_panel_reimbursement_opens_the_reimbursement_form(self):
        sent = []

        class Response:
            async def send_modal(self, modal):
                sent.append(modal)

        class Interaction:
            response = Response()

        select = RegionSelect(TicketService(None), "reimburse", "Ticket Reimburse")
        select._values = ["NA"]
        await select.callback(Interaction())
        self.assertIsInstance(sent[0], ReimburseModal)
        self.assertEqual(sent[0].region, "NA")
        self.assertIsNone(sent[0].region_field)
        self.assertEqual(len(sent[0].children), 4)

    async def test_reimburse_command_still_asks_for_the_region(self):
        modal = ReimburseModal(TicketService(None))
        self.assertIsNotNone(modal.region_field)
        self.assertEqual(len(modal.children), 5)

    def test_small_transcripts_stay_plain_text(self):
        name, data = transcript_file("ticket-1", "hello", limit=1000)
        self.assertEqual(name, "ticket-1-transcript.txt")
        self.assertEqual(data, b"hello")

    def test_big_transcripts_are_compressed(self):
        text = "player: my base got wiped\n" * 5000
        name, data = transcript_file("ticket-1", text, limit=10_000)
        self.assertEqual(name, "ticket-1-transcript.txt.gz")
        self.assertLess(len(data), 10_000)
        self.assertEqual(gzip.decompress(data).decode(), text)

    def test_ticket_add_and_owner_close_request_are_registered(self):
        group = bot_module.bot.tree.get_command("ticket")
        self.assertIsNotNone(group.get_command("add"))
        request = group.get_command("requestclose")
        self.assertEqual(request.description, "Ask for this ticket to be closed")
        # Ticket owners must be able to see it, so it has no default permission gate.
        self.assertIsNone(request.default_permissions)


class AiStaffHandOverTests(unittest.TestCase):
    def _service(self, tmp):
        database = make_db(tmp)
        database.set_ai_settings(1, enabled=True, actor_id=1)
        assistant = TicketAssistant(database, settings=settings())
        service = TicketService(database, assistant)
        started = []
        service.start_assistant = lambda channel, row=None, **_: started.append(channel)
        return database, assistant, service, started

    def test_owner_message_starts_the_ai(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, assistant, service, started = self._service(tmp)
            row = open_ticket(database)
            service.on_ticket_message(SimpleNamespace(author=SimpleNamespace(id=7), channel="chan"), row)
            self.assertEqual(started, ["chan"])

    def test_staff_reply_pauses_the_ai_and_it_can_be_turned_back_on(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, assistant, service, started = self._service(tmp)
            row = open_ticket(database)
            self.assertTrue(assistant.can_reply(row))
            staff = SimpleNamespace(author=SimpleNamespace(id=50), channel="chan")
            with patch("spinback.tickets.service.staff_member", lambda member, db: member.id == 50):
                service.on_ticket_message(staff, row)
            self.assertEqual(started, [])
            self.assertFalse(assistant.can_reply(row))
            database.mark_ticket_ai_handed_off(row["ticket_id"])
            database.resume_ticket_ai(row["ticket_id"])
            self.assertTrue(assistant.can_reply(row))

    def test_other_members_do_not_change_the_ai(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, assistant, service, started = self._service(tmp)
            row = open_ticket(database)
            friend = SimpleNamespace(author=SimpleNamespace(id=8), channel="chan")
            with patch("spinback.tickets.service.staff_member", lambda member, db: False):
                service.on_ticket_message(friend, row)
            self.assertEqual(started, [])
            self.assertTrue(assistant.can_reply(row))


if __name__ == "__main__":
    unittest.main()


class AiUnavailableTests(unittest.TestCase):
    def test_api_errors_are_explained_in_plain_words(self):
        from spinback.ai.assistant import explain_api_error

        self.assertIn(
            "no credits",
            explain_api_error(400, "Your credit balance is too low to access the Anthropic API."),
        )
        self.assertIn("ANTHROPIC_API_KEY", explain_api_error(401, "invalid x-api-key"))
        self.assertIn("AI_MODEL", explain_api_error(404, "model not found"))
        self.assertIn("resume", explain_api_error(529, "overloaded"))

    def test_an_unavailable_helper_hands_the_ticket_to_staff(self):
        import asyncio

        from spinback.ai.assistant import UNAVAILABLE_REPLY, AssistantUnavailable
        from test_ai import FakeChannel, msg

        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            database.set_ai_settings(1, enabled=True, actor_id=1)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings())

            async def no_credits(guild, ticket_row, history):
                raise AssistantUnavailable("The Anthropic account has no credits.")

            assistant.reply_for = no_credits
            handed = []

            async def notify(channel, ticket_row, answer):
                handed.append(answer)

            channel = FakeChannel([msg(7, "my kit never arrived")], row["channel_id"])
            self.assertTrue(asyncio.run(assistant.respond(channel, row, on_answer=notify)))
            self.assertEqual(channel.sent[0][1]["embed"].description, UNAVAILABLE_REPLY)
            self.assertTrue(handed[0].needs_staff)
            self.assertIn("no credits", handed[0].staff_summary)
            self.assertFalse(assistant.can_reply(row))  # it does not keep retrying in this ticket


class CloseFollowupTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_reply_into_the_deleted_ticket_channel_is_skipped(self):
        import discord

        from spinback.tickets.service import _followup

        class Gone:
            async def send(self, *args, **kwargs):
                raise discord.NotFound(SimpleNamespace(status=404, reason="Not Found"), "Unknown Channel")

        result = await _followup(SimpleNamespace(followup=Gone()), "✅ Transcript archived", ephemeral=True)
        self.assertIsNone(result)

    async def test_unknown_channel_400_is_skipped_but_other_errors_raise(self):
        import discord

        from spinback.tickets.service import _followup

        class Unknown:
            async def send(self, *args, **kwargs):
                raise discord.HTTPException(
                    SimpleNamespace(status=400, reason="Bad Request"),
                    {"code": 10003, "message": "Unknown Channel"},
                )

        class Broken:
            async def send(self, *args, **kwargs):
                raise discord.HTTPException(
                    SimpleNamespace(status=400, reason="Bad Request"), {"code": 50035, "message": "Invalid"}
                )

        self.assertIsNone(await _followup(SimpleNamespace(followup=Unknown()), "x"))
        with self.assertRaises(discord.HTTPException):
            await _followup(SimpleNamespace(followup=Broken()), "x")


class SupportPanelPublishTests(unittest.TestCase):
    def test_old_embed_panel_is_edited_or_replaced(self):
        import asyncio

        import discord

        from spinback.ui.views import publish_support_panel

        class Old:
            def __init__(self, refuse):
                self.refuse, self.deleted, self.edits = refuse, False, []

            async def edit(self, **kwargs):
                if self.refuse:
                    raise discord.HTTPException(SimpleNamespace(status=400, reason="Bad"), "no")
                self.edits.append(kwargs)
                return self

            async def delete(self):
                self.deleted = True

        class Channel:
            def __init__(self, old):
                self.old, self.sent = old, []

            async def fetch_message(self, _id):
                if self.old is None:
                    raise discord.NotFound(SimpleNamespace(status=404, reason="x"), "gone")
                return self.old

            async def send(self, **kwargs):
                self.sent.append(kwargs)
                return "new"

        panel = object()
        editable = Channel(Old(refuse=False))
        self.assertIs(asyncio.run(publish_support_panel(editable, panel, 5)), editable.old)
        self.assertEqual(
            editable.old.edits, [{"content": None, "embed": None, "attachments": [], "view": panel}]
        )

        refused = Channel(Old(refuse=True))
        self.assertEqual(asyncio.run(publish_support_panel(refused, panel, 5)), "new")
        self.assertTrue(refused.old.deleted)

        gone = Channel(None)
        self.assertEqual(asyncio.run(publish_support_panel(gone, panel, 5)), "new")
