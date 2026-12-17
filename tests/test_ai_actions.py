import asyncio
import json
import tempfile
import unittest
from types import SimpleNamespace

from spinback.ai.actions import ADD_ID, CLOSE_ID, COPY_ID, KEEP_ID, UNLINK_ID, AiActionView
from spinback.ai.assistant import (
    REPLY_SCHEMA,
    AssistantReply,
    AssistantReplyView,
    TicketAssistant,
    parse_reply,
)
from spinback.ai.providers import JSON_INSTRUCTION
from test_ai import FakeChannel, make_db, msg, open_ticket, settings


class Response:
    def __init__(self):
        self.messages = []
        self.done = False

    async def send_message(self, text, **kwargs):
        self.messages.append(text)
        self.done = True

    async def defer(self, **kwargs):
        self.done = True

    def is_done(self):
        return self.done


class Followup:
    def __init__(self):
        self.messages = []

    async def send(self, text, **kwargs):
        self.messages.append(text)


class Message:
    def __init__(self):
        self.edits = []

    async def edit(self, **kwargs):
        self.edits.append(kwargs)


class Channel:
    def __init__(self, channel_id):
        self.id = channel_id
        self.sent = []

    async def send(self, content=None, **kwargs):
        self.sent.append(content)


def interaction(row, user_id):
    return SimpleNamespace(
        channel=Channel(row["channel_id"]),
        guild=SimpleNamespace(id=1),
        user=SimpleNamespace(id=user_id, mention=f"<@{user_id}>"),
        response=Response(),
        followup=Followup(),
        message=Message(),
    )


class FakeTickets:
    def __init__(self, database, rce=None):
        self.db = database
        self.closed = []
        self.notices = []
        self.assistant = SimpleNamespace(rce=rce)

    async def close(self, interaction, reason, allow_owner=False):
        self.closed.append((interaction.user.id, reason, allow_owner))

    async def notify_staff(self, guild, channel, ticket_id, notice=""):
        self.notices.append(notice)
        return True


class FakeRce:
    configured = True

    def __init__(self, result):
        self.result = result
        self.calls = []

    async def player(self, guild_id, user_id):
        return None

    async def ensure_rules(self, guild_id):
        return ""

    async def ensure_status(self, guild_id):
        return ""

    def rules_text(self, guild_id):
        return ""

    def status_text(self, guild_id):
        return ""

    async def unlink(self, guild_id, user_id):
        self.calls.append((guild_id, user_id))
        return self.result


class ActionParsingTests(unittest.TestCase):
    def test_action_is_part_of_the_answer_and_bad_values_mean_none(self):
        self.assertIn("action", REPLY_SCHEMA["required"])
        self.assertIn("close_ticket", JSON_INSTRUCTION)
        self.assertEqual(
            parse_reply(json.dumps({"reply": "x", "action": "Close_Ticket"})).action, "close_ticket"
        )
        self.assertEqual(parse_reply(json.dumps({"reply": "x", "action": "ban_everyone"})).action, "none")
        self.assertEqual(parse_reply(json.dumps({"reply": "x"})).action, "none")

    def test_unlink_is_only_offered_when_the_rce_bot_is_linked(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            plain = TicketAssistant(database, settings=settings()).available_actions()
            self.assertNotIn("unlink_account", plain)
            self.assertIn("add_teammate", plain)
            linked = TicketAssistant(database, settings=settings(), rce=FakeRce({}))
            self.assertIn("unlink_account", linked.available_actions())


class ActionReplyTests(unittest.TestCase):
    def run_reply(self, answer, rce=None):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings(max_replies=5), rce=rce)
            assistant.view_factory = lambda: "BUTTONS"
            assistant.action_view_factory = lambda kind: f"ACTION:{kind}"

            async def reply(*args):
                return answer

            assistant.reply_for = reply
            channel = FakeChannel([msg(7, "help")], row["channel_id"])
            asyncio.run(assistant.respond(channel, row))
            return channel.sent[-1][1].get("view"), database.ticket_ai(row["ticket_id"])["handed_off_at"]

    def test_close_action_shows_the_confirm_buttons(self):
        view, handed = self.run_reply(AssistantReply("Glad it works!", action="close_ticket"))
        self.assertEqual((view, handed), ("ACTION:close_ticket", None))

    def test_unlink_with_the_rce_bot_shows_the_unlink_button(self):
        view, _ = self.run_reply(AssistantReply("Press unlink.", action="unlink_account"), rce=FakeRce({}))
        self.assertEqual(view, "ACTION:unlink_account")

    def test_unlink_without_the_rce_bot_hands_over_to_staff(self):
        view, handed = self.run_reply(AssistantReply("Press unlink.", action="unlink_account"))
        self.assertIsNone(view)
        self.assertIsNotNone(handed)

    def test_no_action_keeps_the_normal_buttons(self):
        view, _ = self.run_reply(AssistantReply("Try relogging."))
        self.assertEqual(view, "BUTTONS")


class ActionButtonTests(unittest.TestCase):
    def test_each_kind_only_shows_its_own_buttons(self):
        tickets = FakeTickets(None)

        def ids(view):
            return {item.custom_id for item in view.children}

        async def build():
            return (
                ids(AiActionView(tickets)),
                ids(AiActionView(tickets, "close_ticket")),
                ids(AiActionView(tickets, "unlink_account")),
            )

        every, close, unlink = asyncio.run(build())
        self.assertEqual(every, {CLOSE_ID, UNLINK_ID, KEEP_ID, ADD_ID, COPY_ID})
        self.assertEqual(close, {CLOSE_ID, KEEP_ID})
        self.assertEqual(unlink, {UNLINK_ID, KEEP_ID})

    def test_close_needs_the_owner_and_then_really_closes(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            tickets = FakeTickets(database)

            async def run():
                view = AiActionView(tickets, "close_ticket")
                stranger = interaction(row, 123)
                await view.close.callback(stranger)
                self.assertIn("Only the player", stranger.response.messages[0])
                self.assertEqual(tickets.closed, [])
                owner = interaction(row, 7)
                await view.close.callback(owner)
                self.assertEqual(owner.message.edits, [{"view": None}])

            asyncio.run(run())
            self.assertEqual(len(tickets.closed), 1)
            self.assertEqual(tickets.closed[0][0], 7)
            self.assertTrue(tickets.closed[0][2])
            self.assertTrue(database.has_audit(row["ticket_id"], "ai_closed"))

    def test_unlink_removes_the_link_and_says_so_in_the_ticket(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            rce = FakeRce({"unlinked": True, "gamerTag": "Rusty_Bob"})
            tickets = FakeTickets(database, rce)

            async def run():
                view = AiActionView(tickets, "unlink_account")
                owner = interaction(row, 7)
                await view.unlink.callback(owner)
                return owner

            owner = asyncio.run(run())
            self.assertEqual(rce.calls, [(1, 7)])
            self.assertIn("Rusty", owner.channel.sent[0])
            self.assertIn("unlinked", owner.followup.messages[0])
            self.assertTrue(database.has_audit(row["ticket_id"], "ai_unlinked"))

    def test_unlink_is_owner_only_and_falls_back_to_staff(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            tickets = FakeTickets(database, FakeRce(None))

            async def run():
                view = AiActionView(tickets, "unlink_account")
                stranger = interaction(row, 123)
                await view.unlink.callback(stranger)
                self.assertIn("Only the player", stranger.response.messages[0])
                owner = interaction(row, 7)
                await view.unlink.callback(owner)
                return owner

            owner = asyncio.run(run())
            self.assertEqual(tickets.assistant.rce.calls, [(1, 7)])
            self.assertIn("asked staff", owner.followup.messages[0])
            self.assertEqual(len(tickets.notices), 1)

    def test_not_linked_gets_a_friendly_answer(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            tickets = FakeTickets(database, FakeRce({"unlinked": False, "reason": "not_linked"}))

            async def run():
                owner = interaction(row, 7)
                await AiActionView(tickets, "unlink_account").unlink.callback(owner)
                return owner

            owner = asyncio.run(run())
            self.assertIn("nothing to unlink", owner.followup.messages[0])
            self.assertFalse(database.has_audit(row["ticket_id"], "ai_unlinked"))

    def test_that_fixed_it_closes_the_ticket_straight_away(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            tickets = FakeTickets(database)

            async def run():
                await AssistantReplyView(tickets).solved.callback(interaction(row, 7))

            asyncio.run(run())
            self.assertEqual(len(tickets.closed), 1)
            self.assertTrue(database.has_audit(row["ticket_id"], "ai_solved"))


class MoreActionTests(unittest.TestCase):
    def test_new_actions_parse(self):
        for kind in ("add_teammate", "send_transcript"):
            self.assertEqual(parse_reply(json.dumps({"reply": "x", "action": kind})).action, kind)

    def test_add_teammate_opens_the_member_picker(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            tickets = FakeTickets(database)
            sent = []

            async def run():
                owner = interaction(row, 7)

                async def send_message(text, **kwargs):
                    sent.append((text, kwargs))

                owner.response.send_message = send_message
                await AiActionView(tickets, "add_teammate").add.callback(owner)

            asyncio.run(run())
            self.assertIn("Pick who to add", sent[0][0])
            self.assertEqual(type(sent[0][1]["view"]).__name__, "PickMemberView")

    def test_copy_is_dmed_and_falls_back_when_dms_are_closed(self):
        import discord

        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            tickets = FakeTickets(database)

            async def transcript(channel):
                return "player: help\nAI: try this"

            tickets.transcript = transcript
            dms = []

            async def run(closed):
                person = interaction(row, 7)

                async def send(text, **kwargs):
                    if closed:
                        raise discord.Forbidden(SimpleNamespace(status=403, reason="x"), "closed")
                    dms.append((text, kwargs["file"].filename))

                person.user.send = send
                await AiActionView(tickets, "send_transcript").copy.callback(person)
                return person

            opened = asyncio.run(run(False))
            self.assertIn("Check your DMs", opened.followup.messages[0])
            self.assertTrue(dms[0][1].endswith("-transcript.txt"))
            closed = asyncio.run(run(True))
            self.assertIn("DMs are closed", closed.followup.messages[0])
            self.assertTrue(database.has_audit(row["ticket_id"], "ai_transcript_sent"))
            stranger = interaction(row, 123)
            asyncio.run(AiActionView(tickets, "send_transcript").copy.callback(stranger))
            self.assertIn("Only the player", stranger.response.messages[0])


if __name__ == "__main__":
    unittest.main()
