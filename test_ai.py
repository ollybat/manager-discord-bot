import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import discord

from spinback.ai import (
    ASSISTANT_NAME,
    AssistantSettings,
    TicketAssistant,
    format_history,
    parse_reply,
    server_context,
)
from spinback.database import Database
from spinback.utils import legacy_custom_id, parse_ticket_topic, ticket_topic, utcnow


def settings(**overrides):
    base = dict(api_key_present=True, model="claude-opus-5-5", max_replies=3, server_info="EU 2x wipes Thursday")
    base.update(overrides)
    return AssistantSettings(**base)


def make_db(tmp):
    database = Database(Path(tmp) / "test.sqlite3")
    database.migrate()
    return database


def open_ticket(database, ticket_id="AB12CD34", claimed_by=None, owner_id=7):
    now = utcnow().isoformat()
    database.create_ticket(
        ticket_id=ticket_id, guild_id=1, channel_id=abs(hash(ticket_id)) % 10**9, owner_id=owner_id, issue="base", region="EU",
        opened_at=now, last_activity_at=now, details="raided",
    )
    if claimed_by:
        database.update_ticket(ticket_id, claimed_by=claimed_by)
    return database.ticket(ticket_id)


class FakeChannel:
    def __init__(self, messages):
        self.id = 55
        self.guild = SimpleNamespace(id=1, name="SpinBack EU", me=SimpleNamespace(id=99))
        self._messages = messages
        self.sent = []

    def history(self, limit=40):
        async def gen():
            for message in reversed(self._messages[-limit:]):
                yield message
        return gen()

    def typing(self):
        class _Typing:
            async def __aenter__(self_inner):
                return None

            async def __aexit__(self_inner, *args):
                return False
        return _Typing()

    async def send(self, content=None, **kwargs):
        self.sent.append((content, kwargs))


def msg(author_id, text, name="someone"):
    return SimpleNamespace(author=SimpleNamespace(id=author_id, display_name=name), content=text, embeds=[], attachments=[])


class AiHelperTests(unittest.TestCase):
    def test_parse_reply_reads_json_and_tolerates_plain_text(self):
        answer = parse_reply(json.dumps({"reply": "Hi!", "needs_staff": True, "staff_summary": "raid", "suggested_priority": "URGENT"}))
        self.assertEqual((answer.reply, answer.needs_staff, answer.suggested_priority), ("Hi!", True, "urgent"))
        self.assertEqual(parse_reply("just text").reply, "just text")
        self.assertEqual(parse_reply(json.dumps({"reply": "x", "suggested_priority": "weird"})).suggested_priority, "normal")

    def test_history_labels_player_staff_and_bot(self):
        text = format_history([msg(7, "my base got wiped"), msg(5, "on it", "Mod"), msg(99, "hello")], owner_id=7, bot_id=99)
        self.assertEqual(text.splitlines(), ["Player: my base got wiped", "Staff (Mod): on it", "Assistant/Bot: hello"])

    def test_settings_and_ticket_state_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            self.assertEqual(database.ai_settings(1), {"enabled": True, "knowledge": ""})
            database.set_ai_settings(1, knowledge="Wipes Thursday 7pm UK")
            database.set_ai_settings(1, enabled=False)
            self.assertEqual(database.ai_settings(1), {"enabled": False, "knowledge": "Wipes Thursday 7pm UK"})
            database.count_ticket_ai_reply("T1"); database.count_ticket_ai_reply("T1")
            database.set_ticket_ai_paused("T1", True)
            self.assertEqual(database.ticket_ai("T1")["replies"], 2)
            self.assertTrue(database.ticket_ai("T1")["paused"])

    def test_context_includes_host_and_staff_information(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            database.set_ai_settings(1, knowledge="Store: spinback.example")
            context = server_context(database, SimpleNamespace(id=1, name="SpinBack EU"), settings(), lambda g, s: f"{s} rule text")
            for needle in ("SpinBack EU", "EU 2x wipes Thursday", "Store: spinback.example", "Game rules:\ngame rule text"):
                self.assertIn(needle, context)

    def test_assistant_only_answers_open_unclaimed_tickets_within_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings())
            self.assertTrue(assistant.can_reply(row))
            self.assertFalse(TicketAssistant(database, settings=settings(api_key_present=False)).can_reply(row))
            for _ in range(3):
                database.count_ticket_ai_reply(row["ticket_id"])
            self.assertFalse(assistant.can_reply(row))
            claimed = open_ticket(database, "CLAIMED1", claimed_by=5, owner_id=8)
            self.assertFalse(assistant.can_reply(claimed))
            database.set_ai_settings(1, enabled=False)
            self.assertFalse(assistant.can_reply(open_ticket(database, "OFF00001", owner_id=9)))

    def test_respond_posts_reply_and_hands_over_to_staff(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings())
            seen = {}

            async def fake_reply(guild, ticket_row, history_text):
                seen["history"] = history_text
                return parse_reply(json.dumps({"reply": "Staff are on the way.", "needs_staff": True,
                                               "staff_summary": "Raid at G12", "suggested_priority": "high"}))
            assistant.reply_for = fake_reply
            handed = []

            async def notify(channel, ticket_row, answer):
                handed.append(answer.staff_summary)

            channel = FakeChannel([msg(7, "I got raided by cheaters at G12")])
            posted = asyncio.run(assistant.respond(channel, row, notify_staff=notify))
            self.assertTrue(posted)
            self.assertIn("Player: I got raided", seen["history"])
            embed = channel.sent[0][1]["embed"]
            self.assertIsInstance(embed, discord.Embed)
            self.assertEqual(embed.author.name, ASSISTANT_NAME)
            self.assertEqual(handed, ["Raid at G12"])
            state = database.ticket_ai(row["ticket_id"])
            self.assertEqual(state["replies"], 1)
            self.assertIsNotNone(state["handed_off_at"])
            self.assertFalse(assistant.can_reply(row))  # quiet after the hand-over

    def test_api_failure_posts_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings())

            async def boom(*args):
                raise RuntimeError("api down")
            assistant.reply_for = boom
            channel = FakeChannel([msg(7, "help")])
            self.assertFalse(asyncio.run(assistant.respond(channel, row)))
            self.assertEqual(channel.sent, [])


class RenameCompatibilityTests(unittest.TestCase):
    def test_old_ticket_channels_are_still_recognised(self):
        topic = ticket_topic("AB12CD34", 7, "base", "EU")
        self.assertTrue(topic.startswith("spinback-ticket;"))
        for value in (topic, topic.replace("spinback-ticket;", "grid-a1-ticket;", 1)):
            channel = discord.TextChannel.__new__(discord.TextChannel)
            channel.topic = value
            self.assertEqual(parse_ticket_topic(channel)["id"], "AB12CD34")

    def test_old_button_ids_map_to_the_pre_rename_prefix(self):
        self.assertEqual(legacy_custom_id("spinback:ticket:claim"), "grid-a1:ticket:claim")
        self.assertIsNone(legacy_custom_id("other:thing"))
        self.assertIsNone(legacy_custom_id(None))


if __name__ == "__main__":
    unittest.main()
