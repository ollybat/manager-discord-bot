"""What happens to open tickets every five minutes (TicketService.look_after)."""

import unittest
from datetime import timedelta

import cards
from spinback.core.utils import utcnow
from spinback.tickets import reply_tracker
from test_ticket_tools import ToolsCase


class RoundTests(ToolsCase):
    """Kestrel's ticket is new, and Wren has been waiting for 45 minutes."""

    def setUp(self):
        super().setUp()
        self.db.upsert_config(1, inactivity_hours=24)
        self.waiting = self.server.ticket_of(21, "Wren", "WREN0001", opened=45)

    def ago(self, **time):
        return (utcnow() - timedelta(**time)).isoformat()

    async def look(self):
        await self.service.look_after(self.server)

    async def test_nothing_is_said_in_a_fresh_ticket(self):
        await self.look()
        self.assertEqual(self.channel.words(), "")
        self.assertEqual(self.server.player.dms, [])

    async def test_staff_are_called_once_more_to_a_ticket_nobody_has(self):
        await self.look()
        await self.look()
        self.assertEqual(self.waiting.words().count("Nobody has this ticket yet"), 1)
        self.assertIn("It has waited 45 minutes.", self.waiting.words())

    async def test_whoever_has_it_is_called_when_the_player_waits(self):
        self.db.set_claim("AB12CD34", 50)
        reply_tracker.player_wrote(self.db, self.row, utcnow() - timedelta(hours=3))
        await self.look()
        await self.look()
        (message,) = self.channel.messages
        self.assertIn("The player is waiting for you", cards.words(message.view))
        self.assertIn("<@50>", cards.words(message.view))
        self.assertEqual([user.id for user in message.sent["allowed_mentions"].users], [50])

    async def test_a_quiet_player_is_asked_and_the_ticket_closes_a_day_later(self):
        self.db.update_ticket("AB12CD34", last_activity_at=self.ago(hours=50), claimed_by=50)
        await self.look()
        self.assertIn("Do you still need help?", self.server.player.words())
        self.db.update_ticket("AB12CD34", auto_close_at=self.ago(minutes=1))
        await self.look()
        self.assertTrue(self.channel.deleted)
        self.assertEqual(self.row["status"], "closed")

    async def test_a_ticket_whose_channel_is_gone_is_closed(self):
        self.server.channels.remove(self.channel)
        await self.look()
        self.assertEqual(self.row["status"], "closed")

    async def test_one_ticket_that_goes_wrong_does_not_stop_the_next(self):
        remind = self.service.remind_unclaimed

        async def broken(guild, channel, row):
            if channel is self.channel:
                raise KeyError("x")
            return await remind(guild, channel, row)

        self.service.remind_unclaimed = broken
        with self.assertLogs("spinback.tickets.service", "ERROR"):
            await self.look()
        self.assertIn("Nobody has this ticket yet", self.waiting.words())

    async def test_a_server_without_a_set_up_is_left_alone(self):
        await self.service.look_after(type(self.server)(None, guild_id=77))


if __name__ == "__main__":
    unittest.main()
