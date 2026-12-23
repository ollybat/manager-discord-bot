import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import discord

from spinback.ai.assistant import (
    ASSISTANT_NAME,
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

    def test_respond_posts_reply_and_hands_over_to_staff(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings())
            seen = {}

            async def fake_reply(guild, ticket_row, history):
                seen["history"] = history.text
                return parse_reply(
                    json.dumps(
                        {
                            "reply": "Staff are on the way.",
                            "needs_staff": True,
                            "staff_summary": "Raid at G12",
                            "suggested_priority": "high",
                        }
                    )
                )

            assistant.reply_for = fake_reply
            handed = []

            async def notify(channel, ticket_row, answer):
                handed.append(answer.staff_summary)

            channel = FakeChannel([msg(7, "I got raided by cheaters at G12")], row["channel_id"])
            posted = asyncio.run(assistant.respond(channel, row, on_answer=notify))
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

    def test_reply_carries_buttons_unless_handed_over(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            assistant = TicketAssistant(database, settings=settings())
            assistant.view_factory = lambda: "VIEW"
            answers = iter(
                [
                    {
                        "reply": "Try relogging.",
                        "needs_staff": False,
                        "staff_summary": "",
                        "suggested_priority": "low",
                    },
                    {
                        "reply": "Staff are coming.",
                        "needs_staff": True,
                        "staff_summary": "x",
                        "suggested_priority": "normal",
                    },
                ]
            )

            async def fake_reply(guild, ticket_row, history):
                return parse_reply(json.dumps(next(answers)))

            assistant.reply_for = fake_reply
            channel = FakeChannel([msg(7, "lag")])
            channel.id = row["channel_id"]
            asyncio.run(assistant.respond(channel, row))
            asyncio.run(assistant.respond(channel, row))
            self.assertEqual(channel.sent[0][1].get("view"), "VIEW")
            self.assertNotIn("view", channel.sent[1][1])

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

    def test_urgent_reports_raise_priority_and_hand_over(self):
        from spinback.ai.assistant import AssistantReply
        from spinback.tickets.service import TicketService

        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            service = TicketService(database)
            pings, renamed, cards = [], [], []

            async def notify(guild, channel, ticket_id, notice="", embed=None):
                pings.append(notice)
                cards.append(embed)
                return True

            async def rename(channel, ticket_row=None, priority=None):
                renamed.append(priority)
                return True

            service.notify_staff = notify
            service.sync_channel_name = rename
            channel = FakeChannel([])
            asyncio.run(
                service.on_assistant_answer(
                    channel, row, AssistantReply("on it", True, "Raid now at G12", "urgent")
                )
            )
            self.assertEqual(database.ticket(row["ticket_id"])["priority"], "urgent")
            self.assertEqual(renamed, ["urgent"])
            self.assertIn("urgent priority", pings[0])
            self.assertIn("Raid now at G12", cards[0].description)  # handover card rides on the ping
            # the summary rides on the ping; the only other message is the player's place in line
            self.assertEqual([kw["embed"].title for _, kw in channel.sent], ["🕒 Waiting for staff"])
            self.assertIn("next in line", channel.sent[0][1]["embed"].description)
            # A lower suggestion never downgrades what staff or the player set.
            asyncio.run(
                service.on_assistant_answer(
                    channel, database.ticket(row["ticket_id"]), AssistantReply("ok", False, "", "high")
                )
            )
            self.assertEqual(database.ticket(row["ticket_id"])["priority"], "urgent")

    def test_reply_buttons_are_owner_only_and_solved_requests_closure(self):
        from spinback.ai.assistant import AssistantReplyView
        from spinback.tickets.service import TicketService

        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            row = open_ticket(database)
            service = TicketService(database)

            async def notify(*args, **kwargs):
                return True

            service.notify_staff = notify

            class Response:
                def __init__(self):
                    self.messages = []

                async def send_message(self, text, **kwargs):
                    self.messages.append(text)

                async def defer(self, **kwargs):
                    pass

            class Followup:
                def __init__(self):
                    self.messages = []

                async def send(self, text, **kwargs):
                    self.messages.append(text)

            def interaction(user_id):
                return SimpleNamespace(
                    channel=SimpleNamespace(id=row["channel_id"]),
                    guild=SimpleNamespace(id=1),
                    user=SimpleNamespace(id=user_id),
                    response=Response(),
                    followup=Followup(),
                )

            async def run():
                view = AssistantReplyView(service)
                self.assertEqual(
                    {item.custom_id for item in view.children}, {"spinback:ai:solved", "spinback:ai:staff"}
                )
                stranger = interaction(123)
                await view.solved.callback(stranger)
                self.assertIn("Only the player", stranger.response.messages[0])
                owner = interaction(7)
                await view.solved.callback(owner)
                self.assertIn("Glad that sorted it", owner.followup.messages[0])

            with mock.patch.dict(os.environ, {"AI_PLAYER_CLOSE": "0"}):
                asyncio.run(run())
            self.assertEqual(database.ticket(row["ticket_id"])["status"], "close_requested")
            self.assertIsNotNone(database.ticket_ai(row["ticket_id"])["handed_off_at"])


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
