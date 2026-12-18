import asyncio
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from spinback.commands.player_hub import PlayerHub, ticket_lines, tickets_embed
from spinback.core.database import Database


def row(**values):
    base = {
        "ticket_id": "T-1",
        "channel_id": 50,
        "issue": "Raid help",
        "status": "open",
        "claimed_by": None,
        "last_activity_at": "2026-12-18T10:00:00+00:00",
        "closed_at": None,
        "close_reason": None,
    }
    base.update(values)
    return base


class PlayerHubTests(unittest.TestCase):
    def test_open_and_closed_tickets_are_split(self):
        open_lines, closed_lines = ticket_lines(
            [
                row(),
                row(ticket_id="T-2", status="close_requested", claimed_by=9),
                row(
                    ticket_id="T-0",
                    status="closed",
                    closed_at="2026-12-01T10:00:00+00:00",
                    close_reason="Fixed",
                ),
            ]
        )
        self.assertEqual(len(open_lines), 2)
        self.assertIn("waiting for staff", open_lines[0])
        self.assertIn("<@9> is helping you", open_lines[1])
        self.assertIn("<t:", open_lines[0])
        self.assertEqual(len(closed_lines), 1)
        self.assertIn("Fixed", closed_lines[0])

    def test_no_tickets_points_to_the_panel(self):
        box = tickets_embed(None, None, [], 77)
        self.assertIn("<#77>", box.description)

    def test_markdown_in_issue_is_escaped(self):
        open_lines, _ = ticket_lines([row(issue="**bold** _x_")])
        self.assertIn("\\*\\*bold", open_lines[0])

    def test_hub_buttons_belong_to_one_player(self):
        async def go():
            hub = PlayerHub(1)
            sent = []

            async def send_message(*args, **kwargs):
                sent.append(args)

            stranger = SimpleNamespace(
                user=SimpleNamespace(id=2), response=SimpleNamespace(send_message=send_message)
            )
            self.assertFalse(await hub.interaction_check(stranger))
            self.assertIn("/hub", sent[0][0])
            self.assertEqual(
                [item.label for item in hub.children], ["My tickets", "My account", "Server status", "Rules"]
            )

        asyncio.run(go())

    def test_owner_tickets_lists_open_first_and_only_theirs(self):
        database = Database(Path(tempfile.mkdtemp()) / "t.db")
        for name in ("initialize", "setup", "migrate", "init"):
            if hasattr(database, name):
                getattr(database, name)()
        with database.connect() as db:
            for ticket_id, owner, status, opened in (
                ("A", 1, "closed", "2026-12-10"),
                ("B", 1, "open", "2026-12-01"),
                ("C", 2, "open", "2026-12-11"),
                ("D", 1, "closed", "2026-12-12"),
            ):
                db.execute(
                    "INSERT INTO tickets (ticket_id, guild_id, channel_id, owner_id, issue, region, status, opened_at, last_activity_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (ticket_id, 5, hash(ticket_id) % 10000, owner, "x", "eu", status, opened, opened),
                )
        self.assertEqual([r["ticket_id"] for r in database.owner_tickets(5, 1)], ["B", "D", "A"])


if __name__ == "__main__":
    unittest.main()
