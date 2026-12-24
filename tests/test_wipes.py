"""Wipes that were planned here before /wipe moved to the game bot (spinback/community/wipes.py)."""

import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest import mock

import cards
from server import Role
from spinback.ai import assistant
from spinback.community import wipes
from spinback.core.utils import utcnow
from test_community_start import CommunityCase
from test_ticket_live import refuse


class WipeCase(CommunityCase):
    def setUp(self):
        super().setUp()
        self.role = Role(78, "Wipes", 1)
        self.db.upsert_config(1, wipe_channel=self.news.id, wipe_ping_role=78, wipe_announce_enabled=1)

    def plan(self, title="Weekly wipe", minutes=-1, wipe_id="AAA1"):
        with self.db.connect() as db:
            db.execute(
                "INSERT INTO wipes(wipe_id, guild_id, region, title, scheduled_at, created_by, created_at) "
                "VALUES (?, 1, 'EU', ?, ?, 100, '2026-12-01')",
                (wipe_id, title, (utcnow() + timedelta(minutes=minutes)).isoformat()),
            )


class AnnounceTests(WipeCase):
    async def test_the_time_has_come(self):
        self.plan()
        self.plan("Season start", minutes=600, wipe_id="BBB2")
        self.assertEqual(await wipes.announce(self.bot), 1)
        message = self.news.messages[0]
        said = cards.words(message.sent)
        self.assertIn("## Weekly wipe", said)
        self.assertIn("**Region:** EU", said)
        self.assertRegex(said, r"\*\*Time:\*\* <t:\d+:R>, <t:\d+:f>")
        self.assertIn("<@&78>", said)
        self.assertEqual([role.id for role in message.sent["allowed_mentions"].roles], [78])
        self.assertEqual(await wipes.announce(self.bot), 0, "only once")
        self.assertEqual([row["title"] for row in wipes.planned(self.db, 1)], ["Season start"])

    async def test_switched_off_or_no_channel(self):
        self.plan()
        self.db.upsert_config(1, wipe_announce_enabled=0)
        self.assertEqual(await wipes.announce(self.bot), 0)
        self.db.upsert_config(1, wipe_announce_enabled=1, wipe_channel=404)
        self.assertEqual(await wipes.announce(self.bot), 0)
        self.assertEqual(self.news.messages, [])

    async def test_discord_says_no(self):
        self.plan()
        self.news.refuse = refuse(403)
        with self.assertLogs(wipes.log, "WARNING"):
            self.assertEqual(await wipes.announce(self.bot), 0)
        self.news.refuse = None
        self.assertEqual(await wipes.announce(self.bot), 1, "it's tried again")

    def test_staff_can_drop_them(self):
        self.plan(minutes=60)
        self.plan("Season start", minutes=600, wipe_id="BBB2")
        self.assertEqual(self.db.drop_wipes(1, 100, utcnow().isoformat()), 2)
        self.assertEqual(wipes.planned(self.db, 1), [])
        with self.db.connect() as db:
            self.assertIsNotNone(
                db.execute("SELECT 1 FROM audit_log WHERE action='wipes_dropped'").fetchone()
            )

    def test_the_ai_only_hears_about_the_ones_to_come(self):
        self.plan("Last month's wipe", minutes=-40000)
        self.plan("Season start", minutes=600, wipe_id="BBB2")
        with mock.patch.object(self.db, "ai_settings", return_value={"knowledge": ""}):
            said = assistant.server_context(self.db, self.server, SimpleNamespace(server_info=""))
        self.assertIn("Season start", said)
        self.assertNotIn("Last month's wipe", said)


if __name__ == "__main__":
    unittest.main()
