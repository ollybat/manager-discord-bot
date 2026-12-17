import asyncio
import os
import tempfile
import unittest
from unittest import mock

from spinback.ai import AUTO_CLOSE_REASON, AssistantReply, TicketAssistant
from test_ai import FakeChannel, make_db, msg, open_ticket, settings


def run(tmp, messages, answer, env=None):
    database = make_db(tmp)
    row = open_ticket(database)
    assistant = TicketAssistant(database, settings=settings(max_replies=5))
    assistant.action_view_factory = lambda kind: f"ACTION:{kind}"
    closed = []

    async def close_ticket(channel, reason):
        closed.append((channel.id, reason))

    assistant.close_ticket = close_ticket

    async def reply(*args):
        return answer

    assistant.reply_for = reply
    channel = FakeChannel(messages, row["channel_id"])
    with mock.patch.dict(os.environ, env or {}):
        asyncio.run(assistant.respond(channel, row))
    return database, row, channel, closed


class AutoCloseTests(unittest.TestCase):
    def test_owner_asking_to_close_gets_a_goodbye_then_the_ticket_closes(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, row, channel, closed = run(
                tmp, [msg(7, "please delete my ticket")], AssistantReply("Done, bye!", action="close_ticket")
            )
            self.assertEqual(closed, [(row["channel_id"], AUTO_CLOSE_REASON)])
            content, kwargs = channel.sent[-1]
            self.assertNotIn("view", kwargs)
            self.assertIn("Closing this ticket", kwargs["embed"].footer.text)
            self.assertTrue(database.has_audit(row["ticket_id"], "ai_auto_closed"))

    def test_someone_else_asking_only_gets_the_button(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, channel, closed = run(
                tmp,
                [msg(7, "my base got raided"), msg(55, "close this ticket")],
                AssistantReply("Press close.", action="close_ticket"),
            )
            self.assertEqual(closed, [])
            self.assertEqual(channel.sent[-1][1]["view"], "ACTION:close_ticket")

    def test_can_be_switched_back_to_the_button(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, channel, closed = run(
                tmp,
                [msg(7, "close it")],
                AssistantReply("Press close.", action="close_ticket"),
                env={"AI_AUTO_CLOSE": "0"},
            )
            self.assertEqual(closed, [])
            self.assertEqual(channel.sent[-1][1]["view"], "ACTION:close_ticket")

    def test_other_answers_never_close(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, _, closed = run(tmp, [msg(7, "close it")], AssistantReply("Try relogging."))
            self.assertEqual(closed, [])


if __name__ == "__main__":
    unittest.main()
