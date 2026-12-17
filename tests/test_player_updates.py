import asyncio
import os
import unittest
from types import SimpleNamespace
from unittest import mock

import discord

from spinback.tickets.player_updates import AWAY_SECONDS, REPLY_DM_GAP_SECONDS, PlayerUpdates


class Member:
    def __init__(self, member_id=7, name="Player", closed=False):
        self.id, self.display_name, self.bot, self.closed = member_id, name, False, closed
        self.dms = []

    async def send(self, **kwargs):
        if self.closed or ("file" in kwargs and self.closed == "files"):
            raise discord.Forbidden(SimpleNamespace(status=403, reason="closed"), "DMs closed")
        self.dms.append(kwargs)


CHANNEL = SimpleNamespace(id=55, guild=SimpleNamespace(id=1, name="SpinBack EU"))


def staff_message(text="Hi! Can you send your gamertag?"):
    return SimpleNamespace(content=text, author=SimpleNamespace(display_name="Mod Max"), channel=CHANNEL)


class PlayerUpdateTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, {"PLAYER_DMS": "1"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_claim_dm_links_to_the_ticket(self):
        owner = Member()
        self.assertTrue(asyncio.run(PlayerUpdates().claimed(owner, Member(9, "Mod Max"), CHANNEL)))
        card = owner.dms[0]["embed"]
        self.assertIn("Mod Max", card.description)
        self.assertIn("https://discord.com/channels/1/55", card.description)
        self.assertEqual(card.footer.text, "SpinBack EU · support")
        # nobody is told about claiming their own ticket
        self.assertFalse(asyncio.run(PlayerUpdates().claimed(owner, owner, CHANNEL)))

    def test_reply_dm_only_when_away_and_not_too_often(self):
        updates, owner = PlayerUpdates(), Member()
        updates.owner_wrote("T1", now=1000)
        self.assertFalse(asyncio.run(updates.staff_replied(owner, staff_message(), "T1", now=1000 + 60)))
        away = 1000 + AWAY_SECONDS
        self.assertTrue(asyncio.run(updates.staff_replied(owner, staff_message(), "T1", now=away)))
        self.assertIn("> Hi! Can you send your gamertag?", owner.dms[0]["embed"].description)
        self.assertFalse(asyncio.run(updates.staff_replied(owner, staff_message(), "T1", now=away + 60)))
        later = away + REPLY_DM_GAP_SECONDS
        self.assertTrue(asyncio.run(updates.staff_replied(owner, staff_message(), "T1", now=later)))

    def test_long_replies_and_mentions_are_tidied(self):
        owner = Member()
        asyncio.run(
            PlayerUpdates().staff_replied(owner, staff_message("@everyone " + "x" * 600), "T2", now=0)
        )
        text = owner.dms[0]["embed"].description
        self.assertIn("…", text)
        self.assertNotIn("@everyone", text)

    def test_close_dm_carries_reason_and_transcript(self):
        owner = Member()
        sent = asyncio.run(PlayerUpdates().closed(owner, CHANNEL, "T3", "Reimbursed", "t.txt", b"log"))
        self.assertTrue(sent)
        self.assertIn("**Reason:** Reimbursed", owner.dms[0]["embed"].description)
        self.assertEqual(owner.dms[0]["file"].filename, "t.txt")

    def test_closed_dms_and_switch_off_are_quiet(self):
        self.assertFalse(asyncio.run(PlayerUpdates().claimed(Member(closed=True), Member(9), CHANNEL)))
        with mock.patch.dict(os.environ, {"PLAYER_DMS": "0"}):
            owner = Member()
            self.assertFalse(asyncio.run(PlayerUpdates().claimed(owner, Member(9), CHANNEL)))
            self.assertEqual(owner.dms, [])
        self.assertFalse(asyncio.run(PlayerUpdates().claimed(None, Member(9), CHANNEL)))


class CatchUpTests(unittest.TestCase):
    def test_new_handler_gets_a_private_summary(self):
        from spinback.tickets.service import claim_catch_up

        sent = []
        interaction = SimpleNamespace(
            channel=CHANNEL,
            followup=SimpleNamespace(send=mock.AsyncMock(side_effect=lambda **k: sent.append(k))),
        )
        assistant = SimpleNamespace(
            enabled_for=lambda guild_id: True, summarise=mock.AsyncMock(return_value="**Problem:** raid")
        )
        service = SimpleNamespace(assistant=assistant)
        asyncio.run(claim_catch_up(interaction, service, {"guild_id": 1, "ticket_id": "AB12"}))
        self.assertTrue(sent[0]["ephemeral"])
        self.assertIn("Catch-up · AB12", sent[0]["embed"].title)
        # AI off: nothing extra
        assistant.enabled_for = lambda guild_id: False
        asyncio.run(claim_catch_up(interaction, service, {"guild_id": 1, "ticket_id": "AB12"}))
        self.assertEqual(len(sent), 1)


if __name__ == "__main__":
    unittest.main()
