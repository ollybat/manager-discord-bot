"""Regression tests for the SpinBack features added on top of the SQLite core.

Covers ticket naming, the reimbursement form, member suggestions, the rules panel, and the
SpinBack branding: these grew out of the core suite and are kept separate so each file stays
small enough to read and review on its own.
"""

from __future__ import annotations

import asyncio
import inspect
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import discord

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
        from spinback.commands.guides import ACCESS_LABELS, COMMAND_ACCESS, catalog, render_guide

        command = bot_module.bot.tree.get_command("reimburse")
        self.assertIsNotNone(command)
        self.assertEqual(command.description, "Ask staff to give back items you lost to a bug")
        self.assertEqual(COMMAND_ACCESS["reimburse"], "everyone")

        entries = catalog(bot_module.bot.tree)
        rendered = "\n".join(value for _, value in render_guide(entries, list(ACCESS_LABELS), max_total=6000))
        self.assertIn("/reimburse", rendered)

    def test_suggestions_store_votes_and_toggle_cleanly(self):
        from spinback.community.suggestions import (
            SuggestionService,
            new_suggestion_id,
            suggestion_embed,
            suggestion_line,
        )

        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            service = SuggestionService(database)

            self.assertEqual(len(new_suggestion_id()), 6)
            with self.assertRaises(ValueError):
                database.create_suggestion(
                    suggestion_id="SHORT", guild_id=1, author_id=2, body="hi", created_at="now"
                )
            with self.assertRaises(ValueError):
                database.create_suggestion(
                    suggestion_id="LONG", guild_id=1, author_id=2, body="x" * 1001, created_at="now"
                )

            row = service.create(1, 2, "  Add   a   replay   night  ")
            self.assertEqual(row["body"], "Add a replay night")
            self.assertIsNone(database.suggestion(99, row["suggestion_id"]))
            self.assertEqual([item["suggestion_id"] for item in service.listing(1)], [row["suggestion_id"]])

            self.assertEqual(database.record_suggestion_vote(row["suggestion_id"], 2, 1, "t1"), 1)
            self.assertEqual(database.record_suggestion_vote(row["suggestion_id"], 3, 1, "t1"), 1)
            self.assertEqual(database.suggestion_votes(row["suggestion_id"]), {"up": 2, "down": 0})
            self.assertEqual(database.record_suggestion_vote(row["suggestion_id"], 2, 1, "t2"), 0)
            self.assertEqual(database.suggestion_votes(row["suggestion_id"]), {"up": 1, "down": 0})
            self.assertEqual(database.record_suggestion_vote(row["suggestion_id"], 2, -1, "t3"), -1)
            self.assertEqual(database.suggestion_votes(row["suggestion_id"]), {"up": 1, "down": 1})
            self.assertEqual(database.suggestion_vote_of(row["suggestion_id"], 2), -1)
            self.assertEqual(database.suggestion_vote_of(row["suggestion_id"], 4), 0)
            with self.assertRaises(ValueError):
                database.record_suggestion_vote(row["suggestion_id"], 2, 5, "t4")

            totals = database.suggestion_votes_many([row["suggestion_id"], "MISSING"])
            self.assertEqual(totals[row["suggestion_id"]], {"up": 1, "down": 1})
            self.assertEqual(totals["MISSING"], {"up": 0, "down": 0})
            self.assertEqual(database.suggestion_votes_many([]), {})

            self.assertEqual(database.published_suggestions_all(), [])
            self.assertTrue(database.attach_suggestion_message(row["suggestion_id"], 55, 66))
            self.assertFalse(database.attach_suggestion_message("NOPE", 55, 66))
            published = database.published_suggestions_all()
            self.assertEqual([item["suggestion_id"] for item in published], [row["suggestion_id"]])
            self.assertEqual(published[0]["message_id"], 66)

            panel = suggestion_embed(row, {"up": 3, "down": 1}, viewer_vote=1)
            values = "\n".join(field.value for field in panel.fields)
            self.assertIn("**3**", values)
            self.assertIn("<@2>", values)
            self.assertIn("75% of 4", values)
            self.assertIn("👍 yes", values)
            self.assertIn("vote back", (panel.footer.text or "").lower())
            self.assertIn("No votes yet", suggestion_embed(row, {}).fields[5].value)
            self.assertIn(row["suggestion_id"], suggestion_line(row, {"up": 1, "down": 0}))

    def test_suggestion_commands_and_vote_view_are_wired(self):
        import spinback.bot as bot_module
        from spinback.commands.guides import ACCESS_LABELS, COMMAND_ACCESS, catalog, render_guide
        from spinback.community.suggestions import SuggestionModal, SuggestionVoteView

        group = bot_module.bot.tree.get_command("suggestion")
        self.assertIsNotNone(group)
        self.assertEqual({command.name for command in group.commands}, {"send", "list", "config"})
        self.assertIsNotNone(bot_module.bot.suggestions)
        self.assertEqual(COMMAND_ACCESS["suggestion send"], "everyone")
        self.assertEqual(COMMAND_ACCESS["suggestion config"], "admin")

        modal = SuggestionModal(bot_module.bot.suggestions)
        self.assertEqual(len(modal.children), 1)
        self.assertEqual(modal.children[0].max_length, 1000)
        self.assertEqual(modal.children[0].style, discord.TextStyle.paragraph)

        view = SuggestionVoteView(bot_module.bot.suggestions, "AB12CD")
        self.assertEqual(
            {item.custom_id for item in view.children},
            {"spinback:suggestion:AB12CD:up", "spinback:suggestion:AB12CD:down"},
        )

        entries = catalog(bot_module.bot.tree)
        rendered = "\n".join(value for _, value in render_guide(entries, list(ACCESS_LABELS), max_total=6000))
        for command in ("/suggestion send", "/suggestion list", "/suggestion config"):
            self.assertIn(command, rendered)

    def test_suggestion_vote_view_counts_toggles_and_reports(self):
        from spinback.community.suggestions import SuggestionService, SuggestionVoteView

        class Recorder:
            def __init__(self):
                self.calls = []

            async def __call__(self, *args, **kwargs):
                self.calls.append((args, kwargs))

        class FakeInteraction:
            def __init__(self, user_id, guild_id=3):
                self.guild = SimpleNamespace(id=guild_id)
                self.user = SimpleNamespace(id=user_id, name=f"member-{user_id}")
                self.replied = Recorder()
                self.edited = Recorder()
                self.response = SimpleNamespace(send_message=self.replied, edit_message=self.edited)

        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            service = SuggestionService(database)
            row = service.create(3, 900, "Add a weekly replay night")
            view = SuggestionVoteView(service, row["suggestion_id"])

            first = FakeInteraction(900)
            asyncio.run(view._record(first, 1))
            self.assertEqual(database.suggestion_votes(row["suggestion_id"]), {"up": 1, "down": 0})
            embed_items = first.edited.calls[0][1]
            self.assertIn("**1**", "\n".join(field.value for field in embed_items["embed"].fields))

            second = FakeInteraction(900)
            asyncio.run(view._record(second, 1))
            self.assertEqual(database.suggestion_votes(row["suggestion_id"]), {"up": 0, "down": 0})
            self.assertIn("vote was removed", second.edited.calls[0][1]["embed"].description)

            third = FakeInteraction(901)
            asyncio.run(view._record(third, -1))
            self.assertEqual(database.suggestion_votes(row["suggestion_id"]), {"up": 0, "down": 1})

            outsider = FakeInteraction(902, guild_id=77)
            asyncio.run(view._record(outsider, 1))
            self.assertIn("no longer available", outsider.replied.calls[0][0][0])

    def test_suggestion_publish_requires_a_configured_channel(self):
        from spinback.community.suggestions import SuggestionService

        class Recorder:
            def __init__(self):
                self.calls = []

            async def __call__(self, *args, **kwargs):
                self.calls.append((args, kwargs))

        class FakeDatabase:
            def __init__(self, config):
                self._config = config

            def config(self, guild_id):
                return self._config

        class FakeInteraction:
            def __init__(self, guild_id=3):
                self.guild = SimpleNamespace(id=guild_id)
                self.user = SimpleNamespace(id=5, name="member")
                self.sent = Recorder()
                self.response = SimpleNamespace(send_message=self.sent, defer=Recorder())

        service = SuggestionService(FakeDatabase(None))
        first = FakeInteraction()
        asyncio.run(service.publish(first, "Add a shop"))
        self.assertIn("No suggestion channel is set", first.sent.calls[0][0][0])

        service = SuggestionService(FakeDatabase({"suggestion_channel": 4242}))
        second = FakeInteraction()
        second.guild = SimpleNamespace(id=3, get_channel=lambda channel_id: None)
        asyncio.run(service.publish(second, "Add a shop"))
        self.assertIn("suggestion channel is missing", second.sent.calls[0][0][0].lower())

    def test_rules_commands_are_registered_and_guided(self):
        import spinback.bot as bot_module
        from spinback.commands.guides import ACCESS_LABELS, COMMAND_ACCESS, catalog, render_guide

        group = bot_module.bot.tree.get_command("rules")
        self.assertIsNotNone(group)
        self.assertEqual({command.name for command in group.commands}, {"post", "edit", "preview"})
        self.assertIsNotNone(bot_module.bot.rules)
        for name in ("rules post", "rules edit", "rules preview"):
            self.assertEqual(COMMAND_ACCESS[name], "admin")

        entries = catalog(bot_module.bot.tree)
        rendered = "\n".join(value for _, value in render_guide(entries, list(ACCESS_LABELS), max_total=6000))
        for command in ("/rules post", "/rules edit", "/rules preview"):
            self.assertIn(command, rendered)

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

    def test_the_welcome_message_carries_the_server_logo(self):
        from spinback.brand import logo
        from spinback.community.welcomer import welcome_embed

        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            guild = SimpleNamespace(id=8, name="SpinBack 5X [EU]", emojis=[], member_count=3)
            member = SimpleNamespace(mention="<@1>", display_name="Kestrel")
            config = {
                "welcome_channel": 1,
                "link_channel": 2,
                "bot_commands_channel": 3,
                "shop_channel": 4,
                "verify_channel": 5,
            }
            welcome = welcome_embed(SimpleNamespace(user=None, database=database), guild, member, config)
            self.assertEqual(welcome.thumbnail.url, "attachment://spinback-logo.jpg")
            database.set_guild_logo(
                8, b"\x89PNG\r\n\x1a\n" + b"mine-picture", "spinback-logo.png", "image/png"
            )
            self.assertEqual(logo.logo_file(8, database).filename, "spinback-logo.png")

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
            emblem.set_current("")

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
        rendered = "\n".join(
            value
            for _, value in guides.render_guide(
                guides.catalog(tree), list(guides.ACCESS_LABELS), max_total=20000
            )
        )
        self.assertIn("/setup logo", rendered)

    def test_docs_describe_the_server_logo(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        guide = (ROOT / "docs" / "SETUP_GUIDE.md").read_text(encoding="utf-8")
        project_map = (ROOT / "docs" / "PROJECT_MAP.md").read_text(encoding="utf-8")
        for text in (readme, guide):
            self.assertIn("/setup logo image:", text)
            self.assertIn("512 KB", text)
            self.assertIn("bundled", text)
        self.assertIn("### Your own logo", readme)
        self.assertIn("## Your own logo", guide)
        self.assertIn("schema version is 28", project_map)
        self.assertIn("spinback/brand/logo.py", project_map)
        self.assertIn("spinback/brand/logo_image.py", project_map)

    def test_new_utility_commands_are_registered_with_plain_descriptions(self):
        import spinback.bot as bot_module
        from spinback.commands import guides

        tree = bot_module.bot.tree
        info = tree.get_command("info")
        self.assertEqual(sorted(command.name for command in info.commands), ["bot", "server", "user"])
        for name in ("avatar", "slowmode", "modstats"):
            self.assertIsNotNone(tree.get_command(name), name)

        entries = {entry.path: entry for entry in guides.catalog(tree)}
        for command_path in ("info user", "info bot", "avatar", "slowmode", "modstats"):
            self.assertIn(command_path, entries)
            self.assertTrue(entries[command_path].description, command_path)
            self.assertFalse(
                any(ord(character) > 0x2100 for character in entries[command_path].description),
                command_path,
            )
        rendered = "\n".join(
            value
            for _, value in guides.render_guide(
                guides.catalog(tree),
                list(guides.ACCESS_LABELS),
                max_total=8000,
            )
        )
        for command_path in ("/info user", "/info bot", "/avatar", "/slowmode", "/modstats"):
            self.assertIn(command_path, rendered)

    def test_staff_only_commands_refuse_members_without_a_configured_role(self):
        from discord import app_commands

        import spinback.bot as bot_module

        for name in ("slowmode", "modstats"):
            command = bot_module.bot.tree.get_command(name)
            self.assertTrue(command.checks, name)
            self.assertIn("staff_member", inspect.getsource(command.checks[0]))

        class FakeMember:
            def __init__(self):
                self.id = 4242
                self.roles = ()
                self.guild = SimpleNamespace(id=77, owner_id=1)

        class FakeInteraction:
            def __init__(self):
                self.guild = SimpleNamespace(id=77, owner_id=1)
                self.user = FakeMember()

        command = bot_module.bot.tree.get_command("slowmode")
        with self.assertRaises(app_commands.CheckFailure):
            asyncio.run(command.checks[0](FakeInteraction()))

    def test_moderation_activity_summary_counts_actions_and_moderators(self):
        from datetime import timedelta

        import spinback.bot as bot_module
        from spinback.core.utils import utcnow

        class FakeResponse:
            def __init__(self):
                self.embed = None
                self.ephemeral = None

            async def send_message(self, embed=None, ephemeral=False, **kwargs):
                self.embed = embed
                self.ephemeral = ephemeral

        class FakeInteraction:
            def __init__(self):
                self.guild = SimpleNamespace(id=77)
                self.user = SimpleNamespace(id=9001, __str__=lambda self: "moderator")
                self.response = FakeResponse()

        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.audit(77, None, 9001, "kick", '{"member=5"}')
            database.audit(77, None, 9001, "warn", '{"member=6"}')
            database.audit(77, None, 9002, "warn", '{"member=7"}')
            database.audit(77, None, 9001, "slowmode", "seconds=5")

            since = (utcnow() - timedelta(days=7)).isoformat()
            rows = database.moderation_activity(77, since)
            self.assertEqual([row["action"] for row in rows], ["warn", "warn", "kick"])
            self.assertEqual(database.moderation_activity(77, utcnow().isoformat()), [])

            command = bot_module.bot.tree.get_command("modstats")
            interaction = FakeInteraction()
            original = bot_module.bot.database
            bot_module.bot.database = database
            try:
                asyncio.run(command.callback(interaction, 7))
            finally:
                bot_module.bot.database = original

            card = interaction.response.embed
            self.assertEqual(card.description, "Recorded actions in the last 7 day(s): 3")
            fields = {field.name: field.value for field in card.fields}
            self.assertEqual(fields["By action"], "warn: 2\nkick: 1")
            self.assertIn("<@9001>: 2", fields["Most active moderators"])
            self.assertIn("Newest record", fields)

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
