import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import discord

from spinback.ai.assistant import (
    AssistantSettings,
    TicketAssistant,
    format_history,
    parse_reply,
    server_context,
)
from spinback.core.database import Database
from spinback.core.utils import legacy_custom_id, parse_ticket_topic, ticket_topic, utcnow


def settings(**overrides):
    base = dict(
        api_key_present=True, model="claude-opus-5-5", max_replies=3, server_info="EU 2x wipes Thursday"
    )
    base.update(overrides)
    return AssistantSettings(**base)


def make_db(tmp):
    database = Database(Path(tmp) / "test.sqlite3")
    database.migrate()
    return database


def open_ticket(database, ticket_id="AB12CD34", claimed_by=None, owner_id=7):
    now = utcnow().isoformat()
    database.create_ticket(
        ticket_id=ticket_id,
        guild_id=1,
        channel_id=abs(hash(ticket_id)) % 10**9,
        owner_id=owner_id,
        issue="base",
        region="EU",
        opened_at=now,
        last_activity_at=now,
        details="raided",
    )
    if claimed_by:
        database.update_ticket(ticket_id, claimed_by=claimed_by)
    return database.ticket(ticket_id)


class FakeChannel:
    def __init__(self, messages, channel_id=55):
        self.id = channel_id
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
    return SimpleNamespace(
        author=SimpleNamespace(id=author_id, display_name=name), content=text, embeds=[], attachments=[]
    )


class AiHelperTests(unittest.TestCase):
    def test_parse_reply_reads_json_and_tolerates_plain_text(self):
        answer = parse_reply(
            json.dumps(
                {"reply": "Hi!", "needs_staff": True, "staff_summary": "raid", "suggested_priority": "URGENT"}
            )
        )
        self.assertEqual(
            (answer.reply, answer.needs_staff, answer.suggested_priority), ("Hi!", True, "urgent")
        )
        self.assertEqual(parse_reply("just text").reply, "just text")
        self.assertEqual(
            parse_reply(json.dumps({"reply": "x", "suggested_priority": "weird"})).suggested_priority,
            "normal",
        )

    def test_history_labels_player_staff_and_bot(self):
        history = format_history(
            [msg(7, "my base got wiped"), msg(5, "on it", "Mod"), msg(99, "hello")], owner_id=7, bot_id=99
        )
        self.assertEqual(
            history.text.splitlines(), ["Player: my base got wiped", "Staff (Mod): on it", "Bot: hello"]
        )
        self.assertEqual(history.images, [])

    def test_settings_and_ticket_state_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            self.assertEqual(database.ai_settings(1), {"enabled": True, "knowledge": "", "log_channel": None})
            database.set_ai_settings(1, knowledge="Wipes Thursday 7pm UK")
            database.set_ai_settings(1, enabled=False)
            self.assertEqual(
                database.ai_settings(1),
                {"enabled": False, "knowledge": "Wipes Thursday 7pm UK", "log_channel": None},
            )
            database.count_ticket_ai_reply("T1")
            database.count_ticket_ai_reply("T1")
            database.set_ticket_ai_paused("T1", True)
            self.assertEqual(database.ticket_ai("T1")["replies"], 2)
            self.assertTrue(database.ticket_ai("T1")["paused"])

    def test_context_includes_host_and_staff_information(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            database.set_ai_settings(1, knowledge="Store: spinback.example")
            context = server_context(
                database, SimpleNamespace(id=1, name="SpinBack EU"), settings(), lambda g, s: f"{s} rule text"
            )
            for needle in (
                "SpinBack EU",
                "EU 2x wipes Thursday",
                "Store: spinback.example",
                "Game rules:\ngame rule text",
            ):
                self.assertIn(needle, context)

    def test_long_rules_reach_the_ai_one_block_per_rule(self):
        from spinback.ai.assistant import RULES_BLOCK_CHARS, rule_blocks
        from spinback.ai.budget import fit_context
        from spinback.brand.identity import RULES_DEFAULTS

        blocks = rule_blocks("Discord", RULES_DEFAULTS["discord"])
        self.assertEqual(len(blocks), 10)  # the opening lines and nine rules
        self.assertTrue(all(block.startswith("Discord rules:\n") for block in blocks))
        self.assertTrue(blocks[9].startswith("Discord rules:\n**9. Staff**"))
        context = "\n\n".join(["Server name: SpinBack", "Current time: Monday", *blocks])
        self.assertIn(
            "streaming NSFW".lower(), fit_context(context, "someone was streaming in voice", 700).lower()
        )
        self.assertEqual(rule_blocks("Game", "**1. No cheating.**"), ["Game rules:\n**1. No cheating.**"])
        long = rule_blocks("Game", "- a rule without numbers\n" * 200)
        self.assertGreater(len(long), 2)
        self.assertTrue(all(len(block) <= RULES_BLOCK_CHARS + 20 for block in long))
        self.assertEqual(sum(block.count("- a rule") for block in long), 200)

    def test_assistant_only_answers_open_unclaimed_tickets_within_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings())
            self.assertTrue(assistant.can_reply(row))
            self.assertFalse(
                TicketAssistant(database, settings=settings(api_key_present=False)).can_reply(row)
            )
            for _ in range(3):
                database.count_ticket_ai_reply(row["ticket_id"])
            self.assertFalse(assistant.can_reply(row))
            claimed = open_ticket(database, "CLAIMED1", claimed_by=5, owner_id=8)
            self.assertFalse(assistant.can_reply(claimed))
            database.set_ai_settings(1, enabled=False)
            self.assertFalse(assistant.can_reply(open_ticket(database, "OFF00001", owner_id=9)))

    def test_api_failure_posts_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings())

            async def boom(*args):
                raise RuntimeError("api down")

            assistant.reply_for = boom
            channel = FakeChannel([msg(7, "help")], row["channel_id"])
            self.assertFalse(asyncio.run(assistant.respond(channel, row)))
            self.assertEqual(channel.sent, [])


def picture(name="shot.png", content_type="image/png", size=1000, url="https://cdn.example/shot.png"):
    return SimpleNamespace(filename=name, content_type=content_type, size=size, url=url)


class AiUpgradeTests(unittest.TestCase):
    def test_player_screenshots_are_passed_on_and_other_files_are_not(self):
        player = msg(7, "look")
        player.attachments = [
            picture(),
            picture("clip.mp4", "video/mp4", url="https://cdn.example/clip.mp4"),
            picture("huge.png", size=50 * 1024 * 1024, url="https://cdn.example/huge.png"),
        ]
        staff = msg(5, "staff pic", "Mod")
        staff.attachments = [picture(url="https://cdn.example/staff.png")]
        history = format_history([player, staff], owner_id=7, bot_id=99)
        self.assertEqual(history.images, ["https://cdn.example/shot.png"])
        self.assertIn("[3 attachment(s): shot.png, clip.mp4, huge.png]", history.text)
        many = msg(7, "")
        many.attachments = [picture(url=f"https://cdn.example/{n}.png") for n in range(6)]
        self.assertEqual(len(format_history([many], 7, 99).images), 4)

    def test_bot_form_embeds_are_readable(self):
        form = discord.Embed(title="Ticket", description="Opened by Kestrel")
        form.add_field(name="Grid Location", value="G12")
        bot_message = SimpleNamespace(
            author=SimpleNamespace(id=99), content="", embeds=[form], attachments=[]
        )
        self.assertIn("Grid Location: G12", format_history([bot_message], 7, 99).text)

    def test_unreadable_screenshot_retries_without_pictures(self):
        import anthropic
        import httpx2 as httpx

        with tempfile.TemporaryDirectory() as tmp:
            assistant = TicketAssistant(make_db(tmp), settings=settings())
            calls = []

            async def fake_create(params):
                calls.append(params["messages"][0]["content"])
                if len(calls) == 1:
                    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
                    raise anthropic.BadRequestError(
                        "bad image", response=httpx.Response(400, request=request), body=None
                    )
                return SimpleNamespace(
                    stop_reason="end_turn", content=[SimpleNamespace(type="text", text="ok")]
                )

            assistant._create = fake_create
            text = asyncio.run(
                assistant._ask("sys", "hi", images=["https://cdn.example/x.png"], structured=False)
            )
            self.assertEqual(text, "ok")
            self.assertEqual(calls[0][0]["type"], "image")
            self.assertEqual([block["type"] for block in calls[1]], ["text"])

    def test_quick_messages_get_one_reply(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings(reply_delay=0.05))
            replies = []

            async def fake_respond(channel, ticket_row, on_answer=None, view_factory=None):
                replies.append(ticket_row["ticket_id"])
                return True

            assistant.respond = fake_respond
            channel = SimpleNamespace(id=row["channel_id"])

            async def burst():
                for _ in range(3):
                    assistant.schedule(channel, row)
                    await asyncio.sleep(0.01)
                await asyncio.sleep(0.15)

            asyncio.run(burst())
            self.assertEqual(replies, [row["ticket_id"]])

    def test_no_reply_is_posted_once_staff_claim_mid_answer(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings())

            async def slow_reply(guild, ticket_row, history):
                database.update_ticket(ticket_row["ticket_id"], claimed_by=5)
                return parse_reply(
                    json.dumps(
                        {
                            "reply": "hi",
                            "needs_staff": False,
                            "staff_summary": "",
                            "suggested_priority": "low",
                        }
                    )
                )

            assistant.reply_for = slow_reply
            channel = FakeChannel([msg(7, "hello")])
            channel.id = row["channel_id"]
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
