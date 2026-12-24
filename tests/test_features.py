"""Regression tests for the SpinBack features added on top of the SQLite core.

Covers ticket naming, the reimbursement form, member suggestions, the rules panel, and the
SpinBack branding: these grew out of the core suite and are kept separate so each file stays
small enough to read and review on its own.
"""

from __future__ import annotations

import asyncio
import tempfile
import unittest
from pathlib import Path

from spinback.core.database import Database

ROOT = Path(__file__).resolve().parent.parent  # the repository root


class SpinBackFeatureTests(unittest.TestCase):
    def test_ticket_channel_names_show_priority_and_stay_bounded(self):
        from spinback.core.utils import (
            PRIORITY_MARKERS,
            sanitize_channel_name,
            suggestion_custom_id,
            ticket_channel_name,
        )

        self.assertEqual(
            sanitize_channel_name("EU", "Bug / Links", "A--User", "ABC123"), "eu-bug-links-a-user-abc123"
        )
        self.assertEqual(sanitize_channel_name(""), "ticket")
        self.assertEqual(sanitize_channel_name("EU", "General", limit=6), "eu-gen")

        urgent = ticket_channel_name("reimburse", "Kestrel Bat", "A1B2C3", "urgent")
        self.assertTrue(urgent.startswith("🔴-"))
        self.assertIn("reimburse-kestrel-bat-a1b2c3", urgent)
        self.assertLessEqual(len(urgent), 95)
        self.assertTrue(
            ticket_channel_name("general", "player", "ID1").startswith(f"{PRIORITY_MARKERS['normal']}-")
        )
        self.assertTrue(ticket_channel_name("general", "player", "ID1", "not-a-priority").startswith("🔵-"))
        self.assertEqual(
            ticket_channel_name("general", "player", "ID1", region="NA"),
            f"{PRIORITY_MARKERS['normal']}-na-general-player-id1",
        )
        self.assertEqual(
            ticket_channel_name("general", "player", "ID1", "urgent", region="EU"),
            f"{PRIORITY_MARKERS['urgent']}-eu-general-player-id1",
        )
        self.assertEqual(sorted(PRIORITY_MARKERS), ["high", "low", "normal", "urgent"])

        self.assertEqual(suggestion_custom_id("up", "AB12"), "spinback:suggestion:AB12:up")
        self.assertEqual(suggestion_custom_id("down", "x!" * 40), "spinback:suggestion:" + "x" * 32 + ":down")
        self.assertLessEqual(len(suggestion_custom_id("down", "Z" * 90)), 100)
        for broken in ("sideways", ""):
            with self.assertRaises(ValueError):
                suggestion_custom_id(broken, "AB12")
        with self.assertRaises(ValueError):
            suggestion_custom_id("up", "")

    def test_reimburse_command_is_public(self):
        import spinback.bot as bot_module
        from spinback.commands.guides import COMMAND_ACCESS

        command = bot_module.bot.tree.get_command("reimburse")
        self.assertIsNotNone(command)
        self.assertEqual(command.description, "Ask staff to give back items you lost to a bug")
        self.assertEqual(COMMAND_ACCESS["reimburse"], "everyone")

    def test_rules_commands_are_registered_and_guided(self):
        import spinback.bot as bot_module
        from spinback.commands.guides import COMMAND_ACCESS

        group = bot_module.bot.tree.get_command("rules")
        self.assertIsNotNone(group)
        self.assertEqual({command.name for command in group.commands}, {"post", "edit", "preview"})
        self.assertIsNotNone(bot_module.bot.rules)
        for name in ("rules post", "rules edit", "rules preview"):
            self.assertEqual(COMMAND_ACCESS[name], "admin")

    def test_rules_emoji_overrides_are_stored_per_guild(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()

            self.assertEqual(database.rules_emojis(3), {})
            self.assertEqual(
                database.set_rules_emojis(3, discord="<:discord:1>", emblem="<:spinback:2>"),
                {"discord": "<:discord:1>", "emblem": "<:spinback:2>"},
            )
            self.assertEqual(database.rules_emojis(3), {"discord": "<:discord:1>", "emblem": "<:spinback:2>"})
            self.assertEqual(database.set_rules_emojis(3, discord=""), {"emblem": "<:spinback:2>"})
            self.assertEqual(database.rules_emojis(3), {"emblem": "<:spinback:2>"})
            self.assertEqual(database.rules_emojis(99), {})
            self.assertEqual(database.rules_emojis(0), {})
            database.upsert_config(3, rules_emojis="not json")
            self.assertEqual(database.rules_emojis(3), {})

    def test_emblem_is_found_or_uploaded_once_and_never_raises(self):
        from spinback.brand import emblem

        class Client:
            def __init__(self, existing):
                self.existing = existing
                self.created = []

            async def fetch_application_emojis(self):
                return self.existing

            async def create_application_emoji(self, *, name, image):
                self.created.append((name, len(image)))
                return "<a:spinback_emblem:7>"

        try:
            existing = type("Emoji", (), {"name": "spinback_emblem", "__str__": lambda self: "<a:x:1>"})()
            found = Client([existing])
            self.assertEqual(asyncio.run(emblem.ensure(found)), "<a:x:1>")
            self.assertEqual(
                [name for name, _size in found.created], ["spinback_discord"], "only the missing one"
            )

            fresh = Client([])
            self.assertEqual(asyncio.run(emblem.ensure(fresh)), "<a:spinback_emblem:7>")
            self.assertEqual([name for name, _size in fresh.created], ["spinback_emblem", "spinback_discord"])
            for path in emblem.EMOJIS.values():
                self.assertLess(path.stat().st_size, 256 * 1024, path.name)

            class Broken:
                async def fetch_application_emojis(self):
                    raise RuntimeError("Discord is down")

            emblem.set_current("")
            self.assertEqual(asyncio.run(emblem.ensure(Broken())), "")
        finally:
            for name in emblem.EMOJIS:
                emblem.set_current("", name)

    def test_setup_logo_is_guided_and_documented(self):
        import spinback.bot as bot_module
        from spinback.commands import guides

        tree = bot_module.bot.tree
        self.assertEqual(
            sorted(command.name for command in tree.get_command("setup").commands),
            ["logo", "roles", "status", "tickets", "welcomer"],
        )
        entries = {entry.path: entry for entry in guides.catalog(tree)}
        self.assertIn("setup logo", entries)
        self.assertEqual(entries["setup logo"].access, guides.ADMIN)

    def test_docs_describe_the_server_logo(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        guide = (ROOT / "docs" / "SETUP_GUIDE.md").read_text(encoding="utf-8")
        project_map = (ROOT / "docs" / "PROJECT_MAP.md").read_text(encoding="utf-8")
        for text in (readme, guide):
            self.assertIn("/setup logo", text)
            self.assertIn("512 KB", text)
            self.assertIn("bundled", text)
        self.assertIn("### Your own logo", readme)
        self.assertIn("## Your own logo", guide)
        self.assertIn("schema version is 28", project_map)
        self.assertIn("spinback/brand/logo.py", project_map)
        self.assertIn("spinback/brand/logo_image.py", project_map)

    def test_ticket_regions_cover_eu_and_na(self):
        from spinback.core.utils import (
            TICKET_REGION_VALUES,
            TICKET_REGIONS,
            region_display,
            region_flag,
            region_hint,
        )

        self.assertEqual([value for value, _, _ in TICKET_REGIONS], ["EU", "NA"])
        self.assertEqual(TICKET_REGION_VALUES, frozenset({"EU", "NA"}))
        self.assertEqual(region_flag("na"), "🇺🇸")
        self.assertEqual(region_display("EU"), "🇪🇺 EU")
        self.assertEqual(region_display("Asia"), "🌍 ASIA")
        self.assertIn("North American", region_hint("NA"))

    def test_every_shipped_file_uses_the_spinback_brand(self):
        stale = ("Grid A1", "GridA1", "grid_a1")
        for path in sorted((ROOT / "spinback").rglob("*.py")) + [
            ROOT / "README.md",
            ROOT / "docs" / "PROJECT_MAP.md",
            ROOT / "docs" / "SETUP_GUIDE.md",
        ]:
            source = path.read_text(encoding="utf-8")
            for needle in stale:
                self.assertNotIn(needle, source, f"{path.name} still mentions {needle}")


if __name__ == "__main__":
    unittest.main()
