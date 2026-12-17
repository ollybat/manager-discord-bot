import asyncio
import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

from spinback.ai.assistant import AssistantReply, TicketAssistant
from test_ai import FakeChannel, make_db, msg, open_ticket, settings


class Channel(FakeChannel):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.last_message_id = None

    async def send(self, content=None, **kwargs):
        self.sent.append((content, kwargs))
        self.last_message_id = len(self.sent)
        return SimpleNamespace(id=len(self.sent), edit=self._edit)

    async def _edit(self, **kwargs):
        return None


def setup(tmp, answer):
    database = make_db(tmp)
    row = open_ticket(database)
    assistant = TicketAssistant(database, settings=settings(max_replies=5))
    assistant.action_view_factory = lambda kind: f"ACTION:{kind}"

    async def reply(*args):
        return answer

    assistant.reply_for = reply
    channel = Channel([msg(7, "my door is bugged")], row["channel_id"])
    asyncio.run(assistant.respond(channel, row))
    return database, row, assistant, channel


class FollowUpTests(unittest.TestCase):
    def test_checks_in_once_after_the_player_goes_quiet(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, row, assistant, channel = setup(tmp, AssistantReply("Try relogging."))
            self.assertEqual(asyncio.run(assistant.follow_up()), 0)  # too soon
            later = 10**9
            self.assertEqual(asyncio.run(assistant.follow_up(now=later)), 1)
            content, kwargs = channel.sent[-1]
            self.assertIn("<@7>", content)
            self.assertIn("Did that sort it", kwargs["embed"].description)
            self.assertEqual(kwargs["view"], "ACTION:close_ticket")
            self.assertTrue(database.has_audit(row["ticket_id"], "ai_followup"))
            self.assertEqual(asyncio.run(assistant.follow_up(now=later)), 0)  # only once

    def test_no_check_in_when_someone_wrote_or_staff_took_over(self):
        with tempfile.TemporaryDirectory() as tmp:
            database, row, assistant, channel = setup(tmp, AssistantReply("Try relogging."))
            channel.last_message_id = 999  # the player replied
            self.assertEqual(asyncio.run(assistant.follow_up(now=10**9)), 0)
        with tempfile.TemporaryDirectory() as tmp:
            database, row, assistant, channel = setup(tmp, AssistantReply("Try relogging."))
            database.mark_ticket_ai_handed_off(row["ticket_id"])
            self.assertEqual(asyncio.run(assistant.follow_up(now=10**9)), 0)

    def test_no_check_in_after_a_handover_or_an_action(self):
        for answer in (
            AssistantReply("Staff are coming.", needs_staff=True, staff_summary="x"),
            AssistantReply("Press close.", action="close_ticket"),
        ):
            with tempfile.TemporaryDirectory() as tmp:
                _, _, assistant, _ = setup(tmp, answer)
                self.assertEqual(asyncio.run(assistant.follow_up(now=10**9)), 0)

    def test_can_be_turned_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, _, assistant, _ = setup(tmp, AssistantReply("Try relogging."))
            with mock.patch.dict(os.environ, {"AI_FOLLOWUP_MINUTES": "0"}):
                self.assertEqual(asyncio.run(assistant.follow_up(now=10**9)), 0)


if __name__ == "__main__":
    unittest.main()
