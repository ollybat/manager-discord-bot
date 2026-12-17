import asyncio
import json
import os
import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest import mock

from spinback.commands.guides import COMMAND_ACCESS, STAFF
from spinback.staff import duty, leaderboard
from spinback.tickets.service import TicketService
from test_ai import make_db, open_ticket


class DutyTests(unittest.TestCase):
    def test_toggle_on_and_off_logs_the_shift(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            start = datetime(2026, 12, 17, 10, tzinfo=UTC)
            self.assertEqual(duty.toggle(database, 1, 42, start), (True, 0))
            self.assertEqual([user for user, _ in duty.on_duty(database, 1, start)], [42])
            self.assertEqual(duty.on_duty(database, 2, start), [])  # other servers are separate
            on, minutes = duty.toggle(database, 1, 42, start + timedelta(minutes=95))
            self.assertEqual((on, minutes), (False, 95))
            self.assertEqual(duty.on_duty(database, 1, start + timedelta(minutes=96)), [])
            totals = duty.minutes_between(database, 1, start - timedelta(days=1), start + timedelta(hours=3))
            self.assertEqual(totals, {42: 95})

    def test_forgotten_shift_ends_after_the_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            start = datetime(2026, 12, 17, 0, tzinfo=UTC)
            duty.toggle(database, 1, 42, start)
            later = start + timedelta(hours=duty.MAX_SHIFT_HOURS + 5)
            self.assertEqual(duty.on_duty(database, 1, later), [])
            self.assertEqual(duty.minutes_between(database, 1, start, later), {42: duty.MAX_SHIFT_HOURS * 60})

    def test_current_shift_counts_towards_minutes(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            start = datetime(2026, 12, 17, 9, tzinfo=UTC)
            duty.toggle(database, 1, 7, start)
            self.assertEqual(duty.minutes_between(database, 1, start, start + timedelta(minutes=30)), {7: 30})

    def test_hours(self):
        self.assertEqual(duty.hours(45), "45m")
        self.assertEqual(duty.hours(120), "2h")
        self.assertEqual(duty.hours(135), "2h 15m")


class FakeMember:
    def __init__(self, user_id):
        self.id = user_id
        self.mention = f"<@{user_id}>"


class FakeGuild:
    def __init__(self, members, role_ids=()):
        self.id = 1
        self._members = {member.id: member for member in members}
        self._roles = {role_id: SimpleNamespace(id=role_id, mention=f"<@&{role_id}>") for role_id in role_ids}

    def get_member(self, user_id):
        return self._members.get(user_id)

    def get_role(self, role_id):
        return self._roles.get(role_id)


class FakeChannel:
    def __init__(self):
        self.sent = []

    async def send(self, content=None, **kwargs):
        self.sent.append((content, kwargs))


class DutyPingTests(unittest.TestCase):
    def ping(self, database, guild):
        channel = FakeChannel()
        service = TicketService(database)
        with mock.patch.object(database, "configured_permission_role_ids", return_value=[500]):
            sent = asyncio.run(service.notify_staff(guild, channel, "AB12CD34", notice="Needs help"))
        return sent, channel.sent

    def test_on_duty_staff_are_pinged_instead_of_the_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            duty.toggle(database, 1, 42)
            duty.toggle(database, 1, 99)  # left the server: not pinged
            sent, messages = self.ping(database, FakeGuild([FakeMember(42)], role_ids=[500]))
            self.assertTrue(sent)
            content, kwargs = messages[0]
            self.assertIn("<@42>", content)
            self.assertNotIn("<@&500>", content)
            self.assertNotIn("<@99>", content)
            self.assertFalse(kwargs["allowed_mentions"].roles)

    def test_nobody_on_duty_pings_the_role(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            sent, messages = self.ping(database, FakeGuild([FakeMember(42)], role_ids=[500]))
            self.assertTrue(sent)
            self.assertIn("<@&500>", messages[0][0])

    def test_duty_pings_can_be_turned_off(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            duty.toggle(database, 1, 42)
            with mock.patch.dict(os.environ, {"DUTY_PINGS": "0"}):
                _, messages = self.ping(database, FakeGuild([FakeMember(42)], role_ids=[500]))
            self.assertIn("<@&500>", messages[0][0])


class LeaderboardTests(unittest.TestCase):
    def test_week_ranks_staff_by_closes_claims_ratings_and_duty(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            now = datetime.now(UTC)
            one = open_ticket(database, ticket_id="ONE00001", owner_id=7)
            two = open_ticket(database, ticket_id="TWO00001", owner_id=8)
            own = open_ticket(database, ticket_id="OWN00001", owner_id=9)
            bot = open_ticket(database, ticket_id="BOT00001", owner_id=10)
            database.audit(1, one["ticket_id"], 42, "ticket_claimed", json.dumps({"new_assignee": 42}))
            database.audit(1, two["ticket_id"], 42, "ticket_claimed", json.dumps({"new_assignee": 42}))
            database.audit(1, own["ticket_id"], 55, "ticket_claimed", json.dumps({"new_assignee": 55}))
            closed = now.isoformat()
            database.update_ticket(
                one["ticket_id"], status="closed", closed_at=closed, closed_by=42, claimed_by=42
            )
            database.update_ticket(
                two["ticket_id"], status="closed", closed_at=closed, closed_by=55, claimed_by=42
            )
            database.update_ticket(
                own["ticket_id"], status="closed", closed_at=closed, closed_by=9, claimed_by=55
            )
            database.update_ticket(bot["ticket_id"], status="closed", closed_at=closed, closed_by=1000)
            database.save_feedback(one["ticket_id"], 1, 7, 5, created_at=closed)
            database.save_feedback(two["ticket_id"], 1, 8, 4, created_at=closed)
            duty.toggle(database, 1, 77, now - timedelta(hours=2))

            rows = leaderboard.collect(database, 1, now + timedelta(minutes=1), ignore={1000})
            by_user = {row.user_id: row for row in rows}
            self.assertEqual(rows[0].user_id, 42)
            self.assertEqual((by_user[42].closed, by_user[42].claimed), (1, 2))
            self.assertEqual(by_user[42].ratings, [5, 4])
            self.assertEqual(len(by_user[42].pickup_minutes), 2)
            self.assertEqual(
                (by_user[55].closed, by_user[55].claimed), (1, 1)
            )  # player self-close not counted
            self.assertNotIn(1000, by_user)  # the bot is ignored
            self.assertNotIn(9, by_user)
            self.assertGreaterEqual(by_user[77].duty_minutes, 120)

            text = str(
                leaderboard.leaderboard_embed(SimpleNamespace(name="SpinBack", icon=None), rows).to_dict()
            )
            self.assertIn("🥇 <@42>", text)
            self.assertIn("⭐ 4.5 (2)", text)
            self.assertIn("Team total", text)

    def test_empty_week(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            rows = leaderboard.collect(database, 1)
            self.assertEqual(rows, [])
            self.assertIn("No staff activity", str(leaderboard.leaderboard_embed(None, rows).to_dict()))


class CommandAccessTests(unittest.TestCase):
    def test_new_staff_commands_are_staff_only(self):
        for name in ("duty", "staffboard", "reply", "staffhub"):
            self.assertEqual(COMMAND_ACCESS[name], STAFF, name)


if __name__ == "__main__":
    unittest.main()
