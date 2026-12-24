"""The set-up dashboard (spinback/staff/dashboard.py) and the AI helper's page (spinback/ai/pages.py)."""

import json
import time
import unittest
from types import SimpleNamespace

import discord

import cards
from server import Category, Role
from spinback.commands import access
from spinback.commands import ai as ai_commands
from spinback.commands import setup as commands
from spinback.community import posted
from spinback.staff import dashboard
from spinback.tickets.panel import support_channel
from test_community_start import CommandCase

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 50


class Assistant(SimpleNamespace):
    def __init__(self):
        super().__init__(
            available=True,
            model="test-model",
            settings=SimpleNamespace(provider_info=SimpleNamespace(name="Groq", free=True), max_replies=8),
            mock_warnings=2,
            mock_timeout_minutes=10,
            strike_hours=24,
            problem=None,
            problem_at=None,
            channels=SimpleNamespace(ensure=self.read, status=lambda _guild: (["rules"], time.time())),
        )

    async def read(self, _guild):
        return ""


class DashboardCase(CommandCase):
    modules = (commands, access, ai_commands)

    def setUp(self):
        super().setUp()
        self.bot.latency, self.bot.started_at = 0.042, time.time() - 7200
        self.bot.assistant = Assistant()
        self.server.me.may_everything = True

    def by(self, member=None):
        return self.server.press(member or self.server.owner)

    async def open(self, command=commands.dashboard, by=None):
        return await self.use(command, by)


class HomeTests(DashboardCase):
    async def test_a_new_server_starts_with_the_staff_roles(self):
        self.db.upsert_config(1, **dict.fromkeys(self.db.PERMISSION_ROLE_FIELDS))
        press = await self.open()
        self.assertIn("**Next: pick your staff roles**", press.words())
        self.assertIn("🔴 **Staff roles:** 5 are missing", press.words())
        press = await cards.press(press.card, "Pick them", self.by())
        self.assertIn("## 👮 Staff roles", press.words())

    async def test_then_whatever_is_missing_or_broken(self):
        self.db.upsert_config(1, ticket_category=None)
        self.assertIn("**Next: set up tickets**", (await self.open()).words())
        self.db.upsert_config(1, ticket_category=300, logs_channel=4040)
        press = await self.open()
        self.assertIn("**Next: set up tickets**", press.words())
        self.assertIn("The log channel is gone", press.words())

    async def test_everything_is_set_up(self):
        self.db.upsert_config(1, report_channel=201, panel_message=5)
        posted.save(self.db, 1, "rules", channel_id=210, message_id=5)
        said = (await self.open()).words()
        self.assertIn("✅ **Everything is set up**", said)
        self.assertIn("🟢 **Tickets:** <#200>", said)
        self.assertIn("⚫ **Link protection:** off", said)

    async def test_a_missing_permission_comes_with_what_it_is_for(self):
        self.db.upsert_config(1, report_channel=201)
        posted.save(self.db, 1, "rules", channel_id=210, message_id=5)
        self.server.me.may_everything = False
        press = await self.open()
        self.assertIn("I'm missing", press.words())
        press = await cards.pick(press.card, ["health"], self.by())
        self.assertIn("**Manage Channels:** opening and closing tickets", press.words())
        self.assertIn("**Answers in:** 42 ms", press.words())

    async def test_an_admin_sees_only_their_pages(self):
        admin = self.server.join(60, "Wren", "admin")
        press = await self.open(commands.setup_status, admin)
        pages = [line.value for line in cards.menu(press.card).options]
        self.assertNotIn("roles", pages)
        self.assertNotIn("reports", pages)
        self.assertIn("tickets", pages)
        self.db.upsert_config(1, moderator_role=None)
        press = await self.open(commands.setup_status, admin)
        self.assertNotIn("Pick them", cards.labels(press.card))

    async def test_every_page_opens_and_leads_back(self):
        press = await self.open()
        for page in [line.value for line in cards.menu(press.card).options]:
            there = await cards.pick(press.card, [page], self.by())
            self.assertIn("Back", cards.labels(there.card), page)
            press = await cards.press(there.card, "Back", self.by(), -1)
            self.assertIn("Open a page", cards.menu(press.card).placeholder, page)


class RoleTests(DashboardCase):
    LABELS = ("Owner", "Co-owner", "Head admin", "Admin", "Moderator")

    async def test_all_five_in_one_form(self):
        press = await self.open(commands.setup_roles)
        form = (await cards.press(press.card, "Change them", self.by())).response.modal
        self.assertEqual(tuple(cards.fields(form)), self.LABELS)
        new = Role(90, "Helpers", 5)
        self.server.roles.append(new)
        picked = [self.server.get_role(n) for n in (15, 14, 13, 12)] + [new]
        press = await cards.submit(
            form, {k: [v] for k, v in zip(self.LABELS, picked, strict=True)}, self.by()
        )
        self.assertIn("✅ **Saved**", press.words())
        self.assertEqual(self.db.config(1)["moderator_role"], 90)

    async def test_the_same_role_twice_or_one_that_is_not_for_people(self):
        robot = Role(91, "Some bot", 5)
        robot.managed = True
        self.server.roles.append(robot)
        for last, why in ((12, "different role"), (91, "belongs to a bot"), (1, "Everyone has that one")):
            press = await self.open(commands.setup_roles)
            form = (await cards.press(press.card, "Change them", self.by())).response.modal
            picked = [[self.server.get_role(n)] for n in (15, 14, 13, 12, last)]
            press = await cards.submit(form, dict(zip(self.LABELS, picked, strict=True)), self.by())
            self.assertIn(why, press.words())
        self.assertEqual(self.db.config(1)["moderator_role"], 11)

    async def test_making_the_missing_ones(self):
        self.db.upsert_config(1, moderator_role=None)
        press = await self.open(commands.setup_roles)
        press = await cards.press(press.card, "Make the missing ones", self.by())
        self.assertIn("You have <@&11> already", press.words())
        self.assertIsNone(self.db.config(1)["moderator_role"], "a role that exists isn't made staff unasked")
        self.server.roles = [role for role in self.server.roles if role.id != 11]
        press = await cards.press(press.card, "Make the missing ones", self.by())
        made = self.server.get_role(self.db.config(1)["moderator_role"])
        self.assertEqual(made.name, "Moderator")
        self.assertIn("Give them to your staff", press.words())

    async def test_only_the_server_owner_changes_them(self):
        fern = self.server.join(61, "Fern", "co_owner")
        press = await self.open(commands.dashboard, fern)
        press = await cards.pick(press.card, ["roles"], self.by(fern))
        self.assertNotIn("Change them", cards.labels(press.card))
        self.assertIn("Only the owner of this server", press.words())

    async def test_roles_that_can_read_along(self):
        press = await self.open(commands.setup_roles)
        extra = Role(92, "Trial", 4)
        self.server.roles.append(extra)
        await cards.pick(press.card, [extra], self.by())
        self.assertEqual(self.db.staff_role_ids(1), [92])
        await cards.pick(press.card, [], self.by())
        self.assertEqual(self.db.staff_role_ids(1), [])


class TicketTests(DashboardCase):
    async def test_the_bot_makes_only_what_is_missing(self):
        self.db.upsert_config(1, panel_channel=None, logs_channel=None)
        before = len(self.server.channels)
        press = await self.open(commands.setup_tickets)
        press = await cards.press(press.card, "Make them for me", self.by())
        self.assertIn("✅ **Tickets are ready**", press.words())
        self.assertEqual(len(self.server.channels), before + 2)
        self.assertEqual(self.db.config(1)["ticket_category"], 300)
        self.assertEqual(len(support_channel(self.db, self.server).messages), 1)
        self.assertNotIn("Make them for me", cards.labels(press.card))

    async def test_picking_them(self):
        other = Category(self.server, 301, "Help")
        self.server.channels.append(other)
        press = await self.open(commands.setup_tickets)
        press = await cards.pick(press.card, [other], self.by(), 0)
        self.assertEqual(self.db.config(1)["ticket_category"], 301)
        press = await cards.pick(press.card, [self.news], self.by(), 1)
        self.assertIn("**Posted**", press.words())
        self.assertEqual(self.db.config(1)["panel_channel"], 210)
        self.server.logs.can[1] = True
        press = await cards.pick(press.card, [self.server.logs], self.by(), 2)
        self.assertIn("Everybody can read #ticket-logs", press.words())
        press = await cards.pick(press.card, ["72"], self.by(), 3)
        self.assertEqual(self.db.config(1)["inactivity_hours"], 72)


class ReportsAndLogoTests(DashboardCase):
    async def test_a_channel_for_reports(self):
        press = await self.open()
        press = await cards.pick(press.card, ["reports"], self.by())
        press = await cards.press(press.card, "Make one for me", self.by())
        made = self.server.get_channel(self.db.config(1)["report_channel"])
        self.assertEqual(made.name, "reports")
        self.assertIn(f"<#{made.id}>", press.words())
        await cards.pick(press.card, [], self.by())
        self.assertIsNone(self.db.config(1)["report_channel"])

    async def test_a_logo_goes_up_shows_and_comes_off(self):
        async def read():
            return PNG

        press = await self.open(commands.setup_logo)
        form = (await cards.press(press.card, "Upload a logo", self.by())).response.modal
        file = SimpleNamespace(size=len(PNG), read=read, filename="us.png")
        press = await cards.submit(form, {"Your logo": [file]}, self.by())
        self.assertIsNotNone(self.db.guild_logo(1))
        self.assertIsInstance(press.response.edits[-1]["attachments"][0], discord.File)
        press = await cards.press(press.card, "Take it off", self.by())
        self.assertIsNone(self.db.guild_logo(1))

        async def words():
            return b"hello"

        form = (await cards.press(press.card, "Upload a logo", self.by())).response.modal
        file = SimpleNamespace(size=5, read=words, filename="us.txt")
        press = await cards.submit(form, {"Your logo": [file]}, self.by())
        self.assertIn("⚠️", press.words())
        file.size = 10**7
        form = (await cards.press(press.card, "Upload a logo", self.by())).response.modal
        press = await cards.submit(form, {"Your logo": [file]}, self.by())
        self.assertIn("512 KB", press.words())


class AiTests(DashboardCase):
    async def test_on_makes_the_log_and_off_keeps_it(self):
        self.db.set_ai_settings(1, enabled=False)
        press = await self.open(ai_commands.ai_setup)
        press = await cards.press(press.card, "Off", self.by())
        saved = self.db.ai_settings(1)
        self.assertTrue(saved["enabled"])
        self.assertIsNotNone(self.server.get_channel(saved["log_channel"]))
        press = await cards.press(press.card, "On", self.by())
        self.assertFalse(self.db.ai_settings(1)["enabled"])
        self.assertEqual(self.db.ai_settings(1)["log_channel"], saved["log_channel"])

    async def test_what_staff_tell_it(self):
        press = await self.open(ai_commands.ai_info)
        press = await cards.submit(
            press.response.modal, {"What should it know?": "Wipe is Friday"}, self.by()
        )
        self.assertEqual(self.db.ai_settings(1)["knowledge"], "Wipe is Friday")
        self.assertIn("✅ **Saved**", press.words())

    async def test_how_it_is_doing(self):
        press = await self.open(ai_commands.ai_status)
        self.assertIn("🟢 **Working:**", press.words())
        self.assertIn("**Reads your channels:** #rules", press.words())
        self.bot.assistant.available = False
        press = await self.open(ai_commands.ai_status)
        self.assertIn("GROQ_API_KEY", press.words())
        self.bot.assistant.available, self.bot.assistant.problem = True, "The limit is reached."
        press = await self.open(ai_commands.ai_status)
        self.assertIn("The limit is reached.", press.words())

    async def test_questions_it_could_not_answer(self):
        self.server.ticket()
        for _ in range(2):
            self.db.audit(1, "AB12CD34", 0, "ai_knowledge_gap", json.dumps({"question": "When is wipe?"}))
        press = await self.open(ai_commands.ai_setup)
        press = await cards.press(press.card, "Teach it", self.by())
        self.assertIn("When is wipe? (asked 2 times)", press.words())
        form = (await cards.pick(press.card, ["0"], self.by())).response.modal
        self.assertEqual(cards.fields(form)["The question"].default, "When is wipe?")


class GuessTests(DashboardCase):
    def test_roles_are_guessed_by_their_names(self):
        self.server.roles = [
            Role(95, "Head Admin", 5),
            Role(96, "🔨 Moderators", 4),
            Role(97, "VIP", 6),
        ]
        self.assertEqual(dashboard.guess(self.server, "head_admin_role").id, 95)
        self.assertEqual(dashboard.guess(self.server, "moderator_role").id, 96)
        self.assertIsNone(dashboard.guess(self.server, "admin_role"), "Head Admin isn't Admin")


if __name__ == "__main__":
    unittest.main()
