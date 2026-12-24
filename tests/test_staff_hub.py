"""/staffhub, /duty and /staffboard: one private panel for the people who answer tickets."""

import asyncio
import json
import tempfile
import unittest
from datetime import UTC, datetime
from types import SimpleNamespace

import cards
from spinback.commands import access
from spinback.commands import staff as commands
from spinback.core import background
from spinback.staff import duty, reports
from spinback.staff.hub import collect
from spinback.tickets.service import TicketService
from test_ai import make_db, open_ticket
from test_community_start import CommandCase


class CollectTests(unittest.TestCase):
    def test_what_waits_what_is_yours_and_how_it_went(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            waiting = open_ticket(database, ticket_id="WAIT0001")
            mine = open_ticket(database, ticket_id="MINE0001", claimed_by=42, owner_id=8)
            hot = open_ticket(database, ticket_id="HOT00001", claimed_by=99, owner_id=9)
            database.update_ticket(hot["ticket_id"], priority="urgent")
            database.mark_ticket_ai_handed_off(waiting["ticket_id"])
            now = datetime.now(UTC)
            database.audit(1, waiting["ticket_id"], 0, "ai_reply")
            database.audit(1, waiting["ticket_id"], 0, "ai_staff_summary")
            database.audit(1, mine["ticket_id"], 7, "ai_auto_closed")
            database.save_feedback("OLD00001", 1, 5, 4, created_at=now.isoformat())
            data = collect(database, TicketService(database), 1, 42, now)
            self.assertEqual(data.open_count, 3)
            self.assertEqual([row["ticket_id"] for _, row in data.waiting], ["WAIT0001"])
            self.assertEqual([row["ticket_id"] for row in data.mine], ["MINE0001"])
            self.assertEqual([row["ticket_id"] for row in data.hot], ["HOT00001"])
            self.assertEqual((data.ai_replies, data.ai_closed, data.ai_handovers), (1, 1, 1))
            self.assertEqual((data.rating_average, data.rating_count), (4.0, 1))


class HubCase(CommandCase):
    modules = (commands, access)

    def setUp(self):
        super().setUp()
        reports.ensure_table(self.db)
        self.bot.assistant = None
        self.me = self.server.moderator

    def by(self, member=None, **more):
        return self.server.press(member or self.me, **more)

    async def hub(self):
        return await self.use(commands.staff_hub, self.me)


class HubTests(HubCase):
    async def test_a_calm_day(self):
        said = (await self.hub()).words()
        self.assertIn("Nothing is open right now", said)
        self.assertIn("Nobody is on duty", said)
        self.assertNotIn("report", said.lower().replace("weekly report", ""))

    async def test_who_waits_stands_on_top(self):
        self.server.ticket(opened=90)
        said = (await self.hub()).words()
        self.assertIn("**1 ticket is open**, 1 waits for staff", said)
        self.assertIn("**Waiting the longest**", said)
        self.assertIn("1 h 30 min", said)

    async def test_going_on_duty_and_off_again(self):
        press = await self.hub()
        press = await cards.press(press.card, "Go on duty", self.by())
        self.assertIn("**You're on duty**", press.words())
        self.assertIn("<@50>, since", press.words())
        press = await cards.press(press.card, "Go off duty", self.by())
        self.assertIn("**You're off duty**", press.words())
        self.assertEqual(duty.on_duty(self.db, 1), [])

    async def test_the_command_switches_at_once(self):
        press = await self.use(commands.duty_command, self.me)
        self.assertIn("**You're on duty**", press.words())
        self.assertTrue(duty.is_on_duty(self.db, 1, 50))
        press = await self.use(commands.duty_command, self.me)
        self.assertIn("**You're off duty**", press.words())
        self.assertIn("Nobody is on duty", press.words())

    async def test_reports_wait_here_too(self):
        wren = self.server.join(60, "Wren")
        with self.db.connect() as db:
            db.execute(
                "INSERT INTO reports(guild_id, target_id, reporter_id, words, created_at, channel_id, message_id) "
                "VALUES (1, 7, 60, 'Threats in voice', ?, 201, 5)",
                (datetime.now(UTC).isoformat(),),
            )
        press = await self.hub()
        self.assertIn("**1 report** waits", press.words())
        press = await cards.press(press.card, "Reports", self.by())
        self.assertIn("Threats in voice", press.words())
        form = (await cards.pick(press.card, ["1"], self.by())).response.modal
        press = await cards.submit(form, {"Tell Wren something": "Thank you, handled."}, self.by())
        await background.settled()
        self.assertIn("No report waits", press.words())
        self.assertIn("Thank you, handled.", wren.words())

    async def test_the_board_and_the_week(self):
        self.server.ticket("T1", opened=200)
        self.db.audit(1, "T1", 50, "ticket_claimed", json.dumps({"new_assignee": 50}))
        press = await self.use(commands.staff_leaderboard, self.me)
        self.assertIn("🥇 <@50>: 1 taken", press.words())
        press = await self.hub()
        press = await cards.pick(press.card, ["week"], self.by())
        self.assertIn("**Opened:** 1", press.words())

    async def test_the_summary_is_written_once(self):
        asked = []

        async def ask(*_words, **_more):
            asked.append(1)
            await asyncio.sleep(0)
            return "**Top issues**\n- Raids (2)"

        self.bot.assistant = SimpleNamespace(available=True, _ask=ask)
        self.server.ticket("T1", opened=200)
        self.server.ticket_of(61, "Fern", "T2", opened=100)
        press = await cards.pick((await self.hub()).card, ["week"], self.by())
        self.assertIn("Raids (2)", press.words())
        press = await cards.press(press.card, "Back", self.by())
        press = await cards.pick(press.card, ["week"], self.by())
        self.assertIn("Raids (2)", press.words())
        self.assertEqual(len(asked), 1)

    async def test_the_open_tickets_and_the_way_back(self):
        self.server.ticket(opened=30)
        press = await cards.press((await self.hub()).card, "Open tickets", self.by())
        self.assertIn("Nobody has it yet", press.words())
        press = await cards.press(press.card, "Back", self.by())
        self.assertIn("Waiting the longest", press.words())


if __name__ == "__main__":
    unittest.main()
