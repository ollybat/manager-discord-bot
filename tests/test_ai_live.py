import tempfile
import unittest
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from spinback.ai.assistant import SYSTEM_PROMPT, AssistantSettings, countdown, server_context
from spinback.core.rce import format_status
from test_ai import make_db

NOW = datetime(2026, 12, 16, 17, 40, tzinfo=UTC)
SETTINGS = AssistantSettings(api_key_present=True, model="m", max_replies=3, server_info="")


class LiveContextTests(unittest.TestCase):
    def test_countdown(self):
        self.assertEqual(countdown((NOW + timedelta(days=2, hours=3)).isoformat(), NOW), " (in 2 days 3 h)")
        self.assertEqual(countdown((NOW + timedelta(hours=1, minutes=5)).isoformat(), NOW), " (in 1 h 5 min)")
        self.assertEqual(countdown("2026-12-16T17:52:00", NOW), " (in 12 min)")  # naive = UTC
        self.assertEqual(countdown((NOW - timedelta(hours=1)).isoformat(), NOW), "")
        self.assertEqual(countdown("not a time", NOW), "")

    def test_context_has_the_time_and_live_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            database = make_db(tmp)
            guild = SimpleNamespace(id=1, name="SpinBack")
            text = server_context(
                database, guild, SETTINGS, live_status="Game server: online right now, 3 players on.", now=NOW
            )
            self.assertIn("Current time: Wednesday 16 December 2026, 17:40 UTC", text)
            self.assertIn("3 players on", text)
            self.assertIn("Game server", SYSTEM_PROMPT)
            self.assertIn("when is wipe?", SYSTEM_PROMPT)

    def test_status_lines(self):
        self.assertIn(
            "online right now, 37 players on", format_status({"reachable": True, "playersOnline": 37})
        )
        self.assertIn("1 player on", format_status({"reachable": True, "playersOnline": 1}))
        self.assertIn("could not reach", format_status({"reachable": False, "playersOnline": None}))
        wipe = format_status({"reachable": False, "nextWipe": "2026-12-25T20:00:00.000Z"})
        self.assertIn("The next wipe is on Friday 25 December at 20:00 UTC.", wipe)
        self.assertEqual(format_status({"reachable": None}), "")  # no game server set up
        self.assertEqual(format_status("junk"), "")


if __name__ == "__main__":
    unittest.main()
