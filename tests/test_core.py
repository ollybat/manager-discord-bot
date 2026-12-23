"""Stdlib regression tests for the SQLite core and source safety checks."""

from __future__ import annotations

import ast
import asyncio
import inspect
import json
import os
import sqlite3
import tempfile
import unittest
from datetime import UTC
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import discord
from discord import app_commands

import spinback.commands.access as access_module
import spinback.commands.community as community_commands
import spinback.commands.info as info_commands
import spinback.commands.moderation as moderation_commands
import spinback.commands.prefix as prefix_commands
import spinback.commands.setup as setup_commands
import spinback.commands.tickets as ticket_commands
from spinback.commands.general import _validate_image
from spinback.community.polls import PollVoteView, parse_poll_options, poll_embed
from spinback.core.config import Settings, validate_runtime
from spinback.core.database import SCHEMA_VERSION, Database
from spinback.core.utils import (
    active_ticket_owner,
    anti_link_config_updates,
    detected_external_links,
    inactivity_custom_id,
    is_http_url,
    safe_json_list,
    sanitize_channel_name,
    ticket_status_title,
)
from spinback.tickets.tools import TicketControls
from spinback.ui.embeds import inactivity_indicator
from spinback.ui.views import DashboardView, LegacyTicketControls

ROOT = Path(__file__).resolve().parent.parent  # the repository root
# The bot's own command layer: start-up and events, the bot class, and one module per command area.
BOT_FILES = (
    ROOT / "spinback" / "bot.py",
    ROOT / "spinback" / "client.py",
    *(
        ROOT / "spinback" / "commands" / f"{name}.py"
        for name in ("access", "ai", "community", "info", "moderation", "prefix", "setup", "staff", "tickets")
    ),
)


def bot_sources() -> str:
    return "\n".join(path.read_text(encoding="utf-8") for path in BOT_FILES)


def _contains_emoji(text):
    """True when a description carries emoji or pictographs instead of plain words."""
    for character in text:
        point = ord(character)
        if (
            0x1F000 <= point <= 0x1FAFF
            or 0x2600 <= point <= 0x27BF
            or 0x2B00 <= point <= 0x2BFF
            or point == 0xFE0F
        ):
            return True
    return False


def _is_command_decorator(decorator):
    """A @something.command(...) or @something.group(...) decorator."""
    return (
        isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr in {"command", "group"}
    )


def _is_slash_command(decorator):
    """Slash commands hang off the shared tree or off a named command group."""
    owner = decorator.func.value
    return (isinstance(owner, ast.Attribute) and owner.attr == "tree") or (
        isinstance(owner, ast.Name) and owner.id.endswith("_group")
    )


def _described_options(node):
    """Option names that carry an app_commands.describe hint."""
    return {
        keyword.arg
        for decorator in node.decorator_list
        if isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr == "describe"
        for keyword in decorator.keywords
        if keyword.arg
    }


class CoreTests(unittest.TestCase):
    def test_sanitize_channel_name_collapses_dashes(self):
        self.assertEqual(
            sanitize_channel_name("EU", "Bug / Links", "A--User", "ABC123"), "eu-bug-links-a-user-abc123"
        )

    def test_env_examples_do_not_ship_a_real_owner_id(self):
        for filename in (".env.example", ".env.owner.example"):
            source = (ROOT / filename).read_text(encoding="utf-8")
            owner_line = next(line for line in source.splitlines() if line.startswith("OWNER_ID="))
            self.assertEqual(owner_line.partition("=")[2].strip(), "", filename)

    def test_help_fields_fit_discord_embed_limits_for_the_widest_access(self):
        from spinback.bot import bot as runtime_bot
        from spinback.commands.guides import ACCESS_LABELS, catalog, render_guide

        entries = catalog(runtime_bot.tree)
        fields = render_guide(entries, list(ACCESS_LABELS), max_total=6000)
        self.assertTrue(fields)
        for name, value in fields:
            self.assertLessEqual(len(name), 256)
            self.assertLessEqual(len(value), 1024)
        self.assertLessEqual(sum(len(name) + len(value) for name, value in fields), 6000)

    def test_custom_embed_image_validation_checks_type_and_extension(self):
        self.assertIsNone(_validate_image(None))
        supported = SimpleNamespace(content_type="image/png", filename="image.PNG")
        self.assertIsNone(_validate_image(supported))
        wrong_content = SimpleNamespace(content_type="text/plain", filename="image.png")
        self.assertIn("not an image", _validate_image(wrong_content))
        wrong_extension = SimpleNamespace(content_type="image/png", filename="image.svg")
        self.assertIn("extension", _validate_image(wrong_extension))

    def test_ticket_owner_buttons_reject_staff_and_closed_tickets(self):
        open_row = {"status": "open", "owner_id": 42}
        close_requested = {"status": "close_requested", "owner_id": 42}
        closed = {"status": "closed", "owner_id": 42}
        self.assertTrue(active_ticket_owner(open_row, 42))
        self.assertTrue(active_ticket_owner(close_requested, 42))
        self.assertFalse(active_ticket_owner(open_row, 99))
        self.assertFalse(active_ticket_owner(closed, 42))
        self.assertFalse(active_ticket_owner(None, 42))

    def test_safe_json_list_malformed_and_typed_data(self):
        self.assertEqual(safe_json_list("not-json", int), [])
        self.assertEqual(safe_json_list('{"not": "a list"}', int), [])
        self.assertEqual(safe_json_list('[1, true, "2", null, "bad"]', int), [1, 2])

    def test_railway_database_path_must_be_inside_the_attached_volume(self):
        with patch.dict(
            os.environ,
            {"DISCORD_TOKEN": "token", "OWNER_ID": "1", "RAILWAY_VOLUME_MOUNT_PATH": "/data"},
            clear=True,
        ):
            self.assertEqual(Settings.from_env().database_path, Path("/data/manager.sqlite3"))
        settings = Settings("token", "!", Path("/data/manager.sqlite3"), 1, "INFO")
        with patch.dict(os.environ, {"RAILWAY_SERVICE_ID": "service"}, clear=True):
            problems = validate_runtime(settings)
            self.assertTrue(any("persistent volume is not detected" in problem for problem in problems))
        with patch.dict(
            os.environ, {"RAILWAY_SERVICE_ID": "service", "RAILWAY_VOLUME_MOUNT_PATH": "/data"}, clear=True
        ):
            self.assertFalse(
                any(
                    "Railway" in problem or "DATABASE_PATH" in problem
                    for problem in validate_runtime(settings)
                )
            )
        wrong_path = Settings("token", "!", Path("/app/manager.sqlite3"), 1, "INFO")
        with patch.dict(
            os.environ, {"RAILWAY_SERVICE_ID": "service", "RAILWAY_VOLUME_MOUNT_PATH": "/data"}, clear=True
        ):
            self.assertTrue(
                any("outside Railway's mounted volume" in problem for problem in validate_runtime(wrong_path))
            )

    def test_fresh_and_repeat_migration_preserve_ticket_and_config(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.upsert_config(
                42,
                owner_role=101,
                co_owner_role=102,
                head_admin_role=103,
                admin_role=104,
                moderator_role=105,
                report_channel=9900,
            )
            database.create_ticket(
                ticket_id="ABC123",
                guild_id=42,
                channel_id=9001,
                owner_id=7001,
                issue="links",
                region="EU",
                opened_at="2024-01-01T00:00:00+00:00",
                last_activity_at="2024-01-01T00:00:00+00:00",
            )
            database.migrate()
            self.assertEqual(SCHEMA_VERSION, 28)
            self.assertEqual(database.ticket("ABC123")["issue"], "links")
            self.assertEqual(database.config(42)["owner_role"], 101)
            self.assertEqual(database.config(42)["report_channel"], 9900)
            self.assertEqual(database.startup_check()["schema_version"], SCHEMA_VERSION)

    def test_bundled_logo_is_a_real_picture_inside_the_upload_limit(self):
        import base64

        from spinback.brand import logo
        from spinback.brand import logo_image as brand_logo

        data = brand_logo.bundled_logo_bytes()
        self.assertIs(data, brand_logo.bundled_logo_bytes())
        self.assertEqual(logo.sniff_image(data), "jpeg")
        self.assertEqual(len(data), len(base64.b64decode(brand_logo.LOGO_BASE64)))
        self.assertLessEqual(len(data), logo.MAX_LOGO_BYTES)
        self.assertEqual((brand_logo.LOGO_WIDTH, brand_logo.LOGO_HEIGHT), (400, 400))
        self.assertEqual(logo.bundled_logo()[1], brand_logo.LOGO_FILENAME)
        self.assertEqual(logo.bundled_logo()[2], brand_logo.LOGO_CONTENT_TYPE)

    def test_logo_upload_validation_accepts_the_supported_formats(self):
        from spinback.brand import logo

        cases = (
            (b"\x89PNG\r\n\x1a\n" + b"rest", ("spinback-logo.png", "image/png")),
            (b"\xff\xd8\xff" + b"rest", ("spinback-logo.jpg", "image/jpeg")),
            (b"GIF89a" + b"rest", ("spinback-logo.gif", "image/gif")),
            (b"RIFF\x00\x00\x00\x00WEBP" + b"rest", ("spinback-logo.webp", "image/webp")),
        )
        for payload, expected in cases:
            self.assertEqual(logo.validate_upload(payload)[1:], expected)
        for payload, expected_message in (
            (b"", "empty"),
            (b"x" * (logo.MAX_LOGO_BYTES + 1), "Keep logos under"),
            (b"total junk", "not a PNG, JPEG, GIF, or WebP"),
        ):
            with self.assertRaises(logo.LogoRejected) as caught:
                logo.validate_upload(payload)
            self.assertIn(expected_message, str(caught.exception))

    def test_guild_logos_round_trip_and_fall_back_to_the_bundled_mark(self):
        from spinback.brand import logo

        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            self.assertIsNone(database.guild_logo(42))
            self.assertFalse(database.clear_guild_logo(42))
            with self.assertRaises(ValueError):
                database.set_guild_logo(42, b"", "spinback-logo.png", "image/png")
            self.assertEqual(logo.guild_logo(42, database), logo.bundled_logo())
            database.set_guild_logo(
                42, b"\x89PNG\r\n\x1a\n" + b"mine-picture", "spinback-logo.png", "image/png", 7
            )
            row = database.guild_logo(42)
            self.assertEqual(row["filename"], "spinback-logo.png")
            self.assertEqual(row["content_type"], "image/png")
            self.assertEqual(row["updated_by"], 7)
            self.assertEqual(bytes(row["logo"]), b"\x89PNG\r\n\x1a\n" + b"mine-picture")
            self.assertEqual(logo.guild_logo(42, database)[1], "spinback-logo.png")
            self.assertEqual(logo.source_label(42, database), "Your uploaded logo")
            self.assertEqual(logo.source_label(43, database), "The bundled 400x400 SpinBack mark")
            self.assertTrue(database.clear_guild_logo(42))
            self.assertEqual(logo.guild_logo(42, database), logo.bundled_logo())

    def test_unusable_stored_logos_fall_back_to_the_bundled_mark(self):
        from spinback.brand import logo

        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            self.assertIsNone(logo.stored_logo(5, None))
            self.assertIsNone(logo.stored_logo(0, database))
            database.set_guild_logo(5, b"not a picture", "spinback-logo.png", "image/png")
            self.assertEqual(logo.guild_logo(5, database), logo.bundled_logo())

    def test_logo_helpers_point_embeds_and_files_at_the_same_attachment(self):
        from spinback.brand import logo
        from spinback.ui.embeds import embed

        _data, filename, _content_type = logo.guild_logo(0, None)
        self.assertEqual(logo.logo_url(filename), "attachment://" + filename)
        card = embed("Title", "Body")
        card_file = logo.attach_logo(card, 0, None)
        self.assertEqual(card.image.url, "attachment://" + filename)
        self.assertEqual(card_file.filename, filename)
        thumb = embed("Title", "Body")
        logo.attach_logo(thumb, 0, None, thumbnail=True)
        self.assertEqual(thumb.thumbnail.url, "attachment://" + filename)

    def test_setup_logo_command_is_plain_and_manage_server_only(self):
        import spinback.bot as bot_module

        group = bot_module.bot.tree.get_command("setup")
        command = group.get_command("logo")
        self.assertIsNotNone(command)
        self.assertEqual(command.description, "Set the picture shown on panels and messages")
        self.assertFalse(_contains_emoji(command.description))
        self.assertTrue(command.default_permissions.manage_guild)
        self.assertEqual(sorted(command._params), ["clear", "image"])

    def test_ticket_create_rolls_back_when_audit_insert_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            with database.connect() as db:
                db.execute(
                    "CREATE TRIGGER fail_audit_insert BEFORE INSERT ON audit_log BEGIN SELECT RAISE(ABORT, 'synthetic audit failure'); END"
                )
            with self.assertRaises(sqlite3.IntegrityError):
                database.create_ticket(
                    ticket_id="AUDITFAIL",
                    guild_id=42,
                    channel_id=9012,
                    owner_id=7005,
                    issue="general",
                    region="EU",
                    opened_at="now",
                    last_activity_at="now",
                )
            self.assertIsNone(database.ticket("AUDITFAIL"))

    def test_config_upsert_rolls_back_partial_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.upsert_config(42)
            with database.connect() as db:
                db.execute(
                    "CREATE TRIGGER fail_co_owner BEFORE UPDATE OF co_owner_role ON guild_config BEGIN SELECT RAISE(ABORT, 'synthetic config failure'); END"
                )
            with self.assertRaises(sqlite3.IntegrityError):
                database.upsert_config(42, owner_role=101, co_owner_role=102)
            self.assertIsNone(database.config(42)["owner_role"])

    def test_transcript_renders_plain_text_without_reading_attachments(self):
        from datetime import datetime, timedelta

        from spinback.tickets.transcript import render

        read_called = False

        async def read_image():
            nonlocal read_called
            read_called = True
            return b"image-bytes"

        start = datetime(2026, 12, 21, 17, 55, 38, tzinfo=UTC)
        me = SimpleNamespace(id=1, display_name="SpinBack Manager", bot=True)
        rce = SimpleNamespace(id=2, display_name="SpinBack RCE", bot=True)
        owner = SimpleNamespace(id=7004, display_name="OLLY vex", bot=False)
        roles = [SimpleNamespace(id=n) for n in range(5)]

        def msg(seconds, author, content="", **extra):
            base = {"mentions": [], "role_mentions": [], "embeds": [], "components": [], "attachments": []}
            base.update(extra)
            return SimpleNamespace(
                author=author, content=content, created_at=start + timedelta(seconds=seconds), **base
            )

        attachment = SimpleNamespace(
            filename="spinback-logo.jpg", url="https://cdn.example/logo.jpg", read=read_image
        )
        embed = SimpleNamespace(
            title="SpinBack AI", description="Here are the rules.", fields=[], author=None
        )
        messages = [
            msg(0, me, "<@7004>", mentions=[owner], attachments=[attachment]),
            msg(
                1,
                me,
                "📣 <@&0> <@&1> — A support ticket needs attention (ticket **C7E59B36**).",
                role_mentions=roles,
            ),
            msg(14, owner, "hello <@1>", mentions=[me]),
            msg(15, me, embeds=[embed]),
            msg(341, owner, "!pop"),
            msg(
                342,
                rce,
                embeds=[SimpleNamespace(title="Population", description="12 online", fields=[], author=None)],
            ),
            msg(
                13589,
                me,
                "📣 <@&0> — The AI helper handed this ticket over to staff (ticket **C7E59B36**).",
                role_mentions=roles,
            ),
            msg(
                15585,
                me,
                "📣 <@&0> — This ticket has waited 33 min with nobody on it (ticket **C7E59B36**).",
                role_mentions=roles,
            ),
            msg(16106, owner, "close my ticket <@1>", mentions=[me]),
        ]
        guild = SimpleNamespace(
            name="SpinBack", me=me, get_member=lambda member_id: {7004: owner}.get(member_id)
        )
        channel = SimpleNamespace(guild=guild, created_at=start, id=456, name="eu-general-kestrel-c7e59b36")
        record = {
            "ticket_id": "C7E59B36",
            "opened_at": start.isoformat(),
            "closed_at": (start + timedelta(seconds=16119)).isoformat(),
            "claimed_by": None,
            "status": "closed",
        }
        text = asyncio.run(
            render(
                messages,
                channel,
                {"id": "C7E59B36", "owner": "7004"},
                record,
                closed_by=owner,
                reason="Solved",
            )
        )

        self.assertFalse(read_called)
        self.assertIn("📋 SUPPORT TICKET TRANSCRIPT", text.splitlines()[1])
        self.assertTrue(text.startswith("╔"))
        for line in (
            "• Server:          SpinBack",
            "• Channel:         #eu-general-kestrel-c7e59b36",
            "• Ticket ID:       C7E59B36",
            "• Ticket Owner:    OLLY vex (ID: 7004)",
            "• Claimed By:      ❌ Unclaimed (No staff responded)",
            "• Final Status:    🔒 Closed by User — Solved",
            "• Opened:          Dec 21, 2026 at 5:55:38 PM",
            "• Escalated:       Dec 21, 2026 at 9:42:07 PM (After 3h 46m)",
            "• Closed:          Dec 21, 2026 at 10:24:17 PM",
            "• Total Duration:  4 hours, 28 minutes, 39 seconds",
            "• Message Count:   9 messages (3 User | 6 Bot)",
            "• Avg Bot Reply:   ~1.0 seconds",
            "[05:55:38 PM] 🤖 SpinBack Manager [BOT]",
            "   ├─ Mentioned: @OLLY vex",
            "   └─ 📎 Attachment: spinback-logo.jpg — https://cdn.example/logo.jpg",
            '   └─ 📣 Staff Alert: Pinged 5 Staff Roles — "A support ticket needs attention"',
            '   └─ ⏰ SLA Reminder: Pinged 5 Staff Roles — "This ticket has waited 33 min with nobody on it"',
            "[05:55:52 PM] 👤 OLLY vex",
            "   └─ hello @SpinBack Manager",
            "[06:01:20 PM] ⚙️ SpinBack RCE [BOT]",
            "   └─ 📦 [Embed: Population]",
            "         12 online",
            '3. User ran the "!pop" command via SpinBack RCE.',
            "4. The AI helper handed the ticket over and re-pinged staff.",
            "5. Ticket went unanswered for 33 minutes, triggering an automated reminder.",
            "6. User closed the ticket: Solved.",
        ):
            self.assertIn(line, text)
        self.assertIn("2. User talked to the AI helper (2 messages).", text)
        self.assertTrue(text.endswith("═" * 76 + "\n"))
        self.assertTrue(all(len(line) <= 120 for line in text.splitlines()[:3]))

    def test_transcript_header_handles_unclaimed_and_unresolved_members(self):
        from spinback.tickets.transcript import render

        guild = SimpleNamespace(name="SpinBack", me=None, get_member=lambda _member_id: None)
        channel = SimpleNamespace(guild=guild, created_at=None, id=789, name="ticket-42")
        text = asyncio.run(render([], channel, {"owner": "9999"}, {"status": "open"}))
        self.assertIn("• Channel:         #ticket-42", text)
        self.assertIn("• Message Count:   0 messages (0 User | 0 Bot)", text)
        self.assertIn("• Opened:          Unknown", text)
        self.assertIn("• Ticket Owner:    Unknown (ID: 9999)", text)
        self.assertIn("• Claimed By:      ❌ Unclaimed (No staff responded)", text)
        self.assertIn("• Final Status:    🟢 Still open", text)
        self.assertIn("• Copy Made:", text)
        self.assertIn("Generated by SpinBack Manager • ", text)

    def test_build_stats_summarises_open_closed_and_claims(self):
        from datetime import datetime

        from spinback.staff.stats import build_stats, format_duration

        now = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)

        def ticket(
            ticket_id,
            status="open",
            region="EU",
            opened_at="2026-11-16T10:00:00+00:00",
            closed_at=None,
            claimed_by=None,
            priority="normal",
        ):
            return {
                "ticket_id": ticket_id,
                "status": status,
                "region": region,
                "opened_at": opened_at,
                "closed_at": closed_at,
                "claimed_by": claimed_by,
                "priority": priority,
            }

        def claim(ticket_id, created_at, assignee):
            return {
                "ticket_id": ticket_id,
                "created_at": created_at,
                "actor_id": assignee,
                "metadata": json.dumps({"new_assignee": assignee}),
            }

        tickets = [
            ticket("A", claimed_by=1, priority="high"),
            ticket("B", status="close_requested", region="NA"),
            ticket(
                "C",
                status="closed",
                opened_at="2026-11-10T10:00:00+00:00",
                closed_at="2026-11-10T11:00:00+00:00",
                claimed_by=2,
            ),
            ticket(
                "D",
                status="closed",
                opened_at="2026-10-01T10:00:00+00:00",
                closed_at="2026-10-01T10:30:00+00:00",
                claimed_by=2,
            ),
        ]
        claims = [
            claim("A", "2026-11-16T10:30:00+00:00", 1),
            claim("C", "2026-11-10T10:15:00+00:00", 2),
            claim("D", "2026-10-01T10:05:00+00:00", 2),
        ]

        stats = build_stats(tickets, claims, now=now)

        self.assertEqual((stats.open_total, stats.claimed, stats.unclaimed), (2, 1, 1))
        self.assertEqual(stats.close_requested, 1)
        self.assertEqual((stats.closed_recent, stats.closed_month), (1, 1))
        self.assertAlmostEqual(stats.average_claim_minutes or 0, 16.67, places=2)
        self.assertAlmostEqual(stats.average_close_minutes or 0, 45.0, places=2)
        self.assertEqual(stats.regions, (("EU", 1), ("NA", 1)))
        self.assertEqual(stats.top_claimers, ((2, 2, 10.0), (1, 1, 30.0)))
        self.assertEqual(stats.priorities, (("low", 0), ("normal", 1), ("high", 1), ("urgent", 0)))
        self.assertEqual(format_duration(stats.average_claim_minutes), "17m")
        self.assertEqual(format_duration(None), "—")
        self.assertEqual((stats.rating_average, stats.rating_count), (None, 0))

        rated = build_stats(tickets, [], now=now, ratings=[5, 4, 4])
        self.assertEqual(rated.rating_count, 3)
        self.assertAlmostEqual(rated.rating_average or 0, 4.33, places=2)

    def test_ticket_stats_embed_reports_queue_and_empty_states(self):
        from spinback.staff.stats import TicketStats
        from spinback.ui.embeds import ticket_stats_embed

        guild = SimpleNamespace(name="SpinBack")
        empty = ticket_stats_embed(guild, TicketStats())
        empty_fields = {field.name: field.value for field in empty.fields}
        self.assertIn("Support statistics", empty.title)
        self.assertEqual(len(empty.fields), 7)
        self.assertEqual(empty_fields["🌍 Open by region"], "No open tickets right now.")
        self.assertEqual(empty_fields["🥇 Most claims"], "No claims recorded yet.")
        self.assertEqual(empty_fields["🚦 Open by priority"], "No open tickets right now.")
        self.assertEqual(
            empty_fields["⭐ Feedback"], "No ratings yet. Owners are asked privately after closure."
        )

        busy = ticket_stats_embed(
            guild,
            TicketStats(
                open_total=3,
                claimed=2,
                unclaimed=1,
                close_requested=1,
                closed_recent=4,
                closed_month=9,
                average_claim_minutes=12.0,
                average_close_minutes=95.0,
                regions=(("EU", 2),),
                priorities=(("low", 0), ("normal", 2), ("high", 1), ("urgent", 3)),
                top_claimers=((77, 5, 12.0), (78, 2, None)),
            ),
        )
        busy_fields = {field.name: field.value for field in busy.fields}
        self.assertIn("Queue: **3**", busy.fields[0].value)
        self.assertIn("1h 35m", busy.fields[2].value)
        self.assertIn("<@77> — **5** • 12m avg", busy_fields["🥇 Most claims"])
        self.assertIn("<@78> — **2**", busy_fields["🥇 Most claims"])
        self.assertNotIn("<@78> — **2** •", busy_fields["🥇 Most claims"])
        self.assertIn("🔴 Urgent: **3**", busy_fields["🚦 Open by priority"])
        self.assertIn("No ratings yet", busy_fields["⭐ Feedback"])

        rated = ticket_stats_embed(guild, TicketStats(rating_average=4.5, rating_count=8))
        rated_fields = {field.name: field.value for field in rated.fields}
        self.assertIn("Average: **4.50/5**", rated_fields["⭐ Feedback"])
        self.assertIn("Ratings: **8**", rated_fields["⭐ Feedback"])

    def test_collect_reads_ticket_workload_from_sqlite(self):
        from datetime import datetime

        from spinback.staff.stats import collect

        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.create_ticket(
                ticket_id="STAT1",
                guild_id=42,
                channel_id=9501,
                owner_id=8001,
                issue="general",
                region="EU",
                opened_at="2026-11-16T09:00:00+00:00",
                last_activity_at="2026-11-16T09:00:00+00:00",
            )
            database.assign_ticket("STAT1", 8002)
            stats = collect(database, 42, now=datetime(2026, 11, 16, 12, 0, tzinfo=UTC))
            self.assertEqual((stats.open_total, stats.claimed, stats.unclaimed), (1, 1, 0))
            self.assertEqual([(assignee, count) for assignee, count, _ in stats.top_claimers], [(8002, 1)])
            self.assertEqual(stats.regions, (("EU", 1),))
            self.assertEqual(stats.priorities, (("low", 0), ("normal", 1), ("high", 0), ("urgent", 0)))
            self.assertEqual((stats.rating_average, stats.rating_count), (None, 0))
            database.save_feedback("STAT1", 42, 8001, 5)
            scored = collect(database, 42)
            self.assertEqual((scored.rating_average, scored.rating_count), (5.0, 1))

    def test_ticket_priority_is_validated_audited_and_counted(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.create_ticket(
                ticket_id="PRI1",
                guild_id=42,
                channel_id=9701,
                owner_id=8801,
                issue="general",
                region="EU",
                opened_at="2026-11-16T09:00:00+00:00",
                last_activity_at="2026-11-16T09:00:00+00:00",
            )
            self.assertEqual(database.ticket("PRI1")["priority"], "normal")
            self.assertEqual(database.priority_counts(42), {"normal": 1})
            self.assertTrue(database.set_priority("PRI1", "urgent", 8802))
            self.assertEqual(database.ticket("PRI1")["priority"], "urgent")
            self.assertEqual(database.priority_counts(42), {"urgent": 1})
            with database.connect() as db:
                rows = db.execute(
                    "SELECT actor_id, metadata FROM audit_log WHERE ticket_id='PRI1' AND action='priority_changed'"
                ).fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["actor_id"], 8802)
            self.assertEqual(json.loads(rows[0]["metadata"]), {"from": "normal", "to": "urgent"})
            with self.assertRaises(ValueError):
                database.set_priority("PRI1", "extreme", 8802)
            with self.assertRaises(ValueError):
                database.update_ticket("PRI1", priority="blocker")
            database.update_ticket(
                "PRI1", status="closed", closed_at="2026-11-16T10:00:00+00:00", closed_by=8802
            )
            self.assertFalse(database.set_priority("PRI1", "low", 8802))
            self.assertEqual(database.priority_counts(42), {})

    def test_priority_embed_labels_the_staff_choice(self):
        from spinback.ui.embeds import priority_embed

        actor = SimpleNamespace(display_name="Saturn Staff")
        urgent = priority_embed("urgent", actor)
        self.assertIn("🔴 Urgent", urgent.title)
        self.assertEqual(urgent.footer.text, "Set by Saturn Staff")
        self.assertIn("🟠 High", priority_embed("high", actor).title)
        self.assertIn("Priority", priority_embed("weird", actor).title)

    def test_new_moderation_and_listing_commands_are_registered(self):
        import spinback.bot as bot_module

        for name in ("unban", "untimeout", "purge", "modlog"):
            self.assertIsNotNone(bot_module.bot.tree.get_command(name), name)
        self.assertIsNotNone(community_commands.giveaway_group.get_command("list"))
        self.assertIsNone(bot_module.bot.tree.get_command("poll"))  # the RCE bot's /poll is the restart vote

        bulk = moderation_commands.moderation_purge
        self.assertEqual((bulk._params["count"].min_value, bulk._params["count"].max_value), (1, 100))
        self.assertTrue(bulk.checks, "purge should carry a permission check")
        self.assertEqual(moderation_commands.moderation_unban._params["user_id"].name, "user_id")
        self.assertIsNotNone(moderation_commands.moderation_unban_autocomplete)

    def test_unban_autocomplete_lists_and_filters_bans(self):

        class FakeUser:
            def __init__(self, name, uid):
                self.name = name
                self.id = uid

            def __str__(self):
                return self.name

        class FakeBans:
            def __init__(self, pairs):
                self._pairs = pairs

            def __aiter__(self):
                self._walk = iter(self._pairs)
                return self

            async def __anext__(self):
                try:
                    return next(self._walk)
                except StopIteration:
                    raise StopAsyncIteration from None

        pairs = [(FakeUser("Spammer", 11), 11), (FakeUser("Raider", 22), 22)]
        guild = SimpleNamespace(
            bans=lambda limit: FakeBans([SimpleNamespace(user=user) for user, _ in pairs])
        )
        interaction = SimpleNamespace(guild=guild, user=SimpleNamespace(id=1))
        choices = asyncio.run(moderation_commands.moderation_unban_autocomplete(interaction, ""))
        self.assertEqual([choice.value for choice in choices], ["11", "22"])
        self.assertEqual(choices[0].name, "Spammer • 11")
        filtered = asyncio.run(moderation_commands.moderation_unban_autocomplete(interaction, "raid"))
        self.assertEqual([choice.value for choice in filtered], ["22"])
        by_id = asyncio.run(moderation_commands.moderation_unban_autocomplete(interaction, "11"))
        self.assertEqual([choice.value for choice in by_id], ["11"])
        self.assertEqual(
            asyncio.run(moderation_commands.moderation_unban_autocomplete(SimpleNamespace(guild=None), "")),
            [],
        )

        class BrokenBans:
            def __aiter__(self):
                return self

            async def __anext__(self):
                raise discord.HTTPException(SimpleNamespace(status=500, reason="boom"), "no")

        broken = SimpleNamespace(
            guild=SimpleNamespace(bans=lambda limit: BrokenBans()), user=SimpleNamespace(id=1)
        )
        self.assertEqual(asyncio.run(moderation_commands.moderation_unban_autocomplete(broken, "")), [])

    def test_moderation_commands_record_the_member_id_for_history(self):
        import inspect

        import spinback.bot as bot_module
        from spinback.commands.guides import ACCESS_LABELS, COMMAND_ACCESS, catalog, render_guide

        for command, marker in (
            (moderation_commands.moderation_kick, "member={member.id}; "),
            (moderation_commands.moderation_ban, "member={member.id}; "),
            (moderation_commands.moderation_unban, "member={target_id}; "),
            (moderation_commands.moderation_untimeout, "member={member.id}; "),
        ):
            body = inspect.getsource(command.callback)
            self.assertIn(marker, body, command.name)
        purge_body = inspect.getsource(moderation_commands.moderation_purge.callback)
        self.assertIn("_report_clear", purge_body)
        report_body = inspect.getsource(moderation_commands._report_clear)
        self.assertIn("set_footer", report_body)
        self.assertIn('"purge"', report_body)

        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.audit(42, None, 900, "kick", "member=8801; spam")
            database.audit(42, None, 900, "unban", "member=8801; appealed")
            database.audit(42, None, 900, "untimeout", "member=8801; mistake")
            database.audit(42, None, 900, "purge", "channel=5; deleted=10; cleanup")
            actions = [row["action"] for row in database.member_history(42, 8801)]
            self.assertEqual(actions, ["untimeout", "unban", "kick"])
            self.assertNotIn("purge", actions)

        entries = catalog(bot_module.bot.tree)
        rendered = "\n".join(
            value for _, value in render_guide(entries, list(ACCESS_LABELS), max_total=20000)
        )
        for command in ("/unban", "/untimeout", "/purge", "/modlog", "/giveaway list"):
            self.assertIn(command, rendered)
        self.assertEqual(COMMAND_ACCESS["purge"], "staff")
        self.assertEqual(COMMAND_ACCESS["unban"], "staff")
        self.assertEqual(COMMAND_ACCESS["giveaway list"], "admin")

    def test_timestamp_marker_handles_stored_and_missing_times(self):
        from spinback.staff.stats import timestamp_marker

        marker = timestamp_marker("2026-11-16T12:00:00+00:00")
        self.assertTrue(marker.startswith("<t:"))
        self.assertTrue(marker.endswith(":R>"))
        self.assertEqual(timestamp_marker(None), "an unknown time")
        self.assertEqual(timestamp_marker("nonsense"), "an unknown time")

    def test_parse_wipe_time_reads_every_supported_format(self):
        from datetime import datetime, timedelta

        from spinback.community.wipes import parse_wipe_time

        now = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
        self.assertEqual(parse_wipe_time("+3h", now), now + timedelta(hours=3))
        self.assertEqual(parse_wipe_time("+2d", now), now + timedelta(days=2))
        self.assertEqual(parse_wipe_time("+90m", now), now + timedelta(minutes=90))
        self.assertEqual(parse_wipe_time(" +1w ", now), now + timedelta(weeks=1))
        self.assertEqual(parse_wipe_time("2026-12-01 18:00", now), datetime(2026, 12, 1, 18, 0, tzinfo=UTC))
        self.assertEqual(parse_wipe_time("2026-12-01T07:05", now), datetime(2026, 12, 1, 7, 5, tzinfo=UTC))
        self.assertEqual(parse_wipe_time("<t:1796000000:R>", now), datetime.fromtimestamp(1796000000, tz=UTC))
        self.assertEqual(parse_wipe_time("1796000000", now), datetime.fromtimestamp(1796000000, tz=UTC))
        for broken in ("", "soon", "+0m", "2026-13-01 18:00", "12", "tomorrow at 6"):
            with self.assertRaises(ValueError):
                parse_wipe_time(broken, now)
        self.assertIn("wipe time", parse_wipe_time.__doc__ or "")

    def test_wipe_service_stores_lists_announces_and_removes(self):
        from spinback.community.wipes import WipeService, new_wipe_id

        self.assertEqual(len(new_wipe_id()), 8)
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            service = WipeService(database)
            soon = service.schedule(42, region="eu", title="  Weekly   wipe ", when_text="+1h", actor_id=7)
            later = service.schedule(42, region="NA", title="Season start", when_text="+10d", actor_id=7)
            self.assertEqual(soon["region"], "EU")
            self.assertEqual(soon["title"], "Weekly wipe")
            self.assertNotEqual(soon["wipe_id"], later["wipe_id"])
            self.assertEqual(
                [row["wipe_id"] for row in service.listing(42)], [soon["wipe_id"], later["wipe_id"]]
            )
            self.assertEqual(service.listing(99), [])
            self.assertEqual(service.cancel(99, soon["wipe_id"], 7), None)
            self.assertEqual(service.due(42), [])

            for region, title, when in (
                ("", "x", "+1h"),
                ("E" * 40, "x", "+1h"),
                ("EU", "   ", "+1h"),
                ("EU", "y" * 200, "+1h"),
            ):
                with self.assertRaises(ValueError):
                    service.schedule(42, region=region, title=title, when_text=when, actor_id=7)

            forced = service.schedule(42, region="EU", title="Past wipe", when_text="+1m", actor_id=7)
            with database.connect() as connection:
                connection.execute(
                    "UPDATE wipes SET scheduled_at=? WHERE wipe_id=?",
                    ("2020-01-01T00:00:00+00:00", forced["wipe_id"]),
                )
            due = service.due(42)
            self.assertEqual([row["wipe_id"] for row in due], [forced["wipe_id"]])

            when = "2026-11-16T12:00:00+00:00"
            self.assertTrue(
                database.mark_wipe_announced(42, forced["wipe_id"], channel_id=555, message_id=999, when=when)
            )
            self.assertFalse(
                database.mark_wipe_announced(
                    42, forced["wipe_id"], channel_id=555, message_id=1000, when=when
                )
            )
            self.assertEqual(service.due(42), [])
            counts = database.wipe_counts(42)
            self.assertEqual(counts["announced"], 1)
            self.assertEqual(counts["upcoming"], 2)
            self.assertEqual(counts["due"], 0)

            removed = service.cancel(42, later["wipe_id"], 7)
            self.assertEqual(removed["wipe_id"], later["wipe_id"])
            self.assertIsNone(database.wipe(42, later["wipe_id"]))
            self.assertIsNone(database.wipe(99, soon["wipe_id"]))
            with database.connect() as connection:
                actions = [
                    row["action"]
                    for row in connection.execute("SELECT action FROM audit_log WHERE guild_id=42")
                ]
            self.assertIn("wipe_scheduled", actions)
            self.assertIn("wipe_announced", actions)
            self.assertIn("wipe_removed", actions)

    def test_wipe_helpers_render_lines_embeds_and_sections(self):
        from spinback.community.wipes import (
            wipe_announcement,
            wipe_line,
            wipe_region_emoji,
            wipe_sections,
            wipe_state,
        )

        upcoming = {
            "wipe_id": "AAA1",
            "region": "EU",
            "title": "Weekly wipe",
            "scheduled_at": "2999-01-01T00:00:00+00:00",
            "announced_at": None,
        }
        due = {
            "wipe_id": "BBB2",
            "region": "NA",
            "title": "Season start",
            "scheduled_at": "2000-01-01T00:00:00+00:00",
            "announced_at": None,
        }
        done = {
            "wipe_id": "CCC3",
            "region": "ZZ",
            "title": "Old wipe",
            "scheduled_at": "2000-01-01T00:00:00+00:00",
            "announced_at": "2000-01-02T00:00:00+00:00",
        }
        self.assertEqual(wipe_region_emoji("eu"), "🇪🇺")
        self.assertEqual(wipe_region_emoji("XX"), "🌍")
        self.assertEqual(wipe_state(upcoming), "🗓️ scheduled")
        self.assertEqual(wipe_state(due), "⏰ due now")
        self.assertEqual(wipe_state(done), "✅ announced")
        line = wipe_line(upcoming)
        self.assertIn("AAA1", line)
        self.assertIn("<t:", line)
        self.assertIn("Weekly wipe", line)

        upcoming_lines, past_lines, hidden = wipe_sections([upcoming, due, done])
        self.assertEqual([len(upcoming_lines), len(past_lines), hidden], [1, 2, 0])
        limited, _, hidden = wipe_sections([upcoming, due, done], limit=1)
        self.assertEqual((len(limited), hidden), (1, 2))

        content, announcement = wipe_announcement(upcoming, ping_role_id=4321)
        self.assertEqual(content, "<@&4321>")
        self.assertIn("WIPE ANNOUNCEMENT", announcement.title)
        self.assertEqual(announcement.fields[1].value, "AAA1")
        self.assertIsNone(wipe_announcement(upcoming)[0])

    def test_wipe_planning_moved_to_the_rce_bot(self):
        import spinback.bot as bot_module
        from spinback.commands.guides import (
            ACCESS_LABELS,
            COMMAND_ACCESS,
            PREFIX_COMMANDS,
            catalog,
            render_guide,
        )

        self.assertIsNone(bot_module.bot.tree.get_command("wipefeed"))
        self.assertIsNone(bot_module.bot.tree.get_command("wipe"))
        self.assertIsNone(bot_module.bot.get_command("wipe"))
        self.assertIsNotNone(bot_module.bot.wipes)  # wipes already scheduled are still announced
        self.assertFalse(any(name.startswith("wipe") for name in COMMAND_ACCESS))
        self.assertFalse(any(name == "wipe" for name, _, _ in PREFIX_COMMANDS))
        entries = catalog(bot_module.bot.tree)
        rendered = "\n".join(
            value for _, value in render_guide(entries, list(ACCESS_LABELS), max_total=20000)
        )
        self.assertNotIn("/wipe", rendered)
        self.assertNotIn("wipefeed", rendered.lower())

        for module in (
            "bot.py",
            "community/wipes.py",
            "commands/guides.py",
            "ui/dashboard_setup.py",
            "ui/views.py",
            "core/database.py",
        ):
            source = (ROOT / "spinback" / module).read_text(encoding="utf-8")
            self.assertNotIn("wipefeed", source.lower(), module)

    def test_staff_member_ignores_discord_permissions(self):
        from spinback.core.utils import staff_member

        class FakeDatabase:
            def __init__(self, roles):
                self.roles = roles

            def configured_permission_role_ids(self, guild_id):
                return self.roles

        def member(member_id, roles=(), owner=False, administrator=False):
            person = MagicMock(spec=discord.Member)
            person.id = member_id
            person.guild = SimpleNamespace(id=42, owner_id=member_id if owner else 1)
            person.roles = [SimpleNamespace(id=role_id) for role_id in roles]
            person.guild_permissions = (
                discord.Permissions.all() if administrator else discord.Permissions.none()
            )
            return person

        self.assertFalse(staff_member(member(7, administrator=True)))
        self.assertTrue(staff_member(member(7, roles=(77,)), FakeDatabase([77])))
        self.assertFalse(staff_member(member(7, administrator=True), FakeDatabase([77])))
        self.assertFalse(staff_member(member(7, roles=(78,)), FakeDatabase([77])))
        self.assertFalse(staff_member(member(7, roles=(77,)), FakeDatabase([])))
        self.assertTrue(staff_member(member(1, owner=True), FakeDatabase([])))
        self.assertFalse(staff_member(object(), FakeDatabase([77])))

    def test_clear_channel_batches_and_respects_budgets(self):

        class FakeChannel:
            def __init__(self, total):
                self.remaining = total
                self.calls = []

            async def purge(self, limit, reason=None):
                taken = min(limit, self.remaining)
                self.remaining -= taken
                self.calls.append((limit, reason))
                return [object()] * taken

        channel = FakeChannel(250)
        self.assertEqual(
            asyncio.run(moderation_commands._clear_channel(channel, count=None, reason="test")), (250, False)
        )
        self.assertEqual([limit for limit, _ in channel.calls], [100, 100, 100])
        self.assertEqual(channel.remaining, 0)
        self.assertIn("test", channel.calls[0][1])

        limited = FakeChannel(250)
        self.assertEqual(
            asyncio.run(moderation_commands._clear_channel(limited, count=150, reason="test")), (150, False)
        )
        self.assertEqual([limit for limit, _ in limited.calls], [100, 50])
        self.assertEqual(limited.remaining, 100)

        budget = FakeChannel(500)
        self.assertEqual(
            asyncio.run(moderation_commands._clear_channel(budget, count=None, reason="test", seconds=0.0)),
            (100, True),
        )
        self.assertEqual(budget.remaining, 400)

        self.assertEqual(
            asyncio.run(moderation_commands._clear_channel(FakeChannel(0), count=None, reason="test")),
            (0, False),
        )
        self.assertEqual(
            asyncio.run(moderation_commands._clear_channel(FakeChannel(9), count=0, reason="test")),
            (0, False),
        )

    def test_clear_empties_the_channel_behind_a_confirmation(self):
        from spinback.commands.guides import prefix_guide_lines

        source = inspect.getsource(prefix_commands.prefix_clear.callback)
        self.assertIn("ConfirmView", source)
        self.assertIn("_report_clear", source)
        self.assertIn("count: int | None = None", source)
        self.assertIn("Delete everything", source)
        self.assertTrue(prefix_commands.prefix_clear._buckets)

        report = inspect.getsource(moderation_commands._report_clear)
        self.assertIn('"purge"', report)
        self.assertIn("everything", report)
        self.assertIn("stopped", report)

        purge = moderation_commands.moderation_purge
        self.assertIn("everything", inspect.getsource(purge.callback))
        self.assertFalse(purge._params["everything"].required)
        self.assertTrue(purge._params["count"].required)
        self.assertIn("!clear [count] [reason]", "\n".join(prefix_guide_lines()))

    def test_staff_access_comes_only_from_the_configured_roles(self):
        import spinback.bot as bot_module

        def member(member_id, roles=(), owner_permissions=()):
            person = MagicMock(spec=discord.Member)
            person.id = member_id
            person.roles = [SimpleNamespace(id=role_id) for role_id in roles]
            person.guild_permissions = (
                discord.Permissions.all() if "admin" in owner_permissions else discord.Permissions.none()
            )
            return person

        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            guild = SimpleNamespace(id=4242, owner_id=1)
            admin_interaction = SimpleNamespace(guild=guild, user=member(8, owner_permissions=("admin",)))
            with patch.object(bot_module.bot, "database", database, create=True):
                # nothing configured yet: even an Administrator is refused
                self.assertEqual(
                    database.missing_permission_roles(4242), list(database.PERMISSION_ROLE_FIELDS)
                )
                self.assertFalse(database.permission_roles_ready(4242))
                self.assertFalse(access_module._privileged(admin_interaction, True))
                self.assertFalse(access_module._privileged(admin_interaction, False))
                self.assertIn("/setup roles", access_module._access_notice(guild))

                database.upsert_config(
                    4242,
                    owner_role=10,
                    co_owner_role=11,
                    head_admin_role=12,
                    admin_role=13,
                    moderator_role=14,
                )
                self.assertTrue(database.permission_roles_ready(4242))
                self.assertEqual(database.missing_permission_roles(4242), [])
                self.assertEqual(database.configured_admin_role_ids(4242), [10, 11, 12, 13])
                self.assertIn("configured staff role", access_module._access_notice(guild))

                # Discord permissions alone still grant nothing
                self.assertFalse(access_module._privileged(admin_interaction, True))
                self.assertFalse(access_module._privileged(admin_interaction, False))

                moderator = SimpleNamespace(guild=guild, user=member(9, roles=(14,)))
                self.assertTrue(access_module._privileged(moderator, True))
                self.assertFalse(access_module._privileged(moderator, False))

                head_admin = SimpleNamespace(guild=guild, user=member(9, roles=(12,)))
                self.assertTrue(access_module._privileged(head_admin, True))
                self.assertTrue(access_module._privileged(head_admin, False))

                self.assertTrue(
                    access_module._privileged(SimpleNamespace(guild=guild, user=member(1)), False)
                )
                self.assertTrue(
                    access_module._privileged(
                        SimpleNamespace(guild=guild, user=member(bot_module.settings.owner_id)), False
                    )
                )
                self.assertFalse(
                    access_module._privileged(SimpleNamespace(guild=None, user=member(7, roles=(10,))), False)
                )

    def test_staff_commands_refuse_with_the_setup_reason(self):
        import spinback.bot as bot_module

        self.assertTrue(issubclass(access_module.StaffAccessError, app_commands.CheckFailure))
        giveaway_config = bot_module.bot.tree.get_command("giveaway").get_command("config")

        for command in (moderation_commands.moderation_kick, ticket_commands.ticket_stats, giveaway_config):
            self.assertTrue(command.checks, command.name)
        self.assertIn("_access_notice(interaction.guild)", inspect.getsource(access_module._permission_check))

    def test_prefix_commands_are_registered_and_documented(self):
        from spinback.bot import bot as runtime_bot
        from spinback.commands.guides import PREFIX_COMMANDS, prefix_command_names, prefix_guide_lines

        names = prefix_command_names()
        registered = set()
        for command in runtime_bot.commands:
            if not command.name.islower():
                continue
            registered.add(command.name)
            self.assertIn(command.name, names, command.name)
            self.assertTrue(
                command.help and command.help[0] not in "abcdefghijklmnopqrstuvwxyz", command.name
            )
        for name in names:
            self.assertIsNotNone(runtime_bot.get_command(name), name)
        self.assertLessEqual(len("\n".join(prefix_guide_lines())), 1024)
        for usage, access in ((usage, access) for _, usage, access in PREFIX_COMMANDS):
            self.assertTrue(usage.startswith("!"))
            self.assertIn(access, {"Everyone", "Staff role"})
        # Moderation lives in the slash commands; the ! copies of them were removed.
        for removed in (
            "kick",
            "ban",
            "unban",
            "warn",
            "timeout",
            "untimeout",
            "modlog",
            "slowmode",
            "wipe",
            "ping",
        ):
            self.assertIsNone(runtime_bot.get_command(removed), removed)
        for guarded in ("stats", "clear", "lock", "unlock"):
            source = inspect.getsource(runtime_bot.get_command(guarded).callback)
            self.assertTrue("_require_staff_prefix" in source or "_prefix_privileged" in source, guarded)

    def test_setup_status_reports_what_is_missing(self):

        status = setup_commands.setup_group.get_command("status")
        self.assertIsNotNone(status)
        self.assertTrue(status.checks)
        source = inspect.getsource(status.callback)
        self.assertIn("missing_permission_roles", source)
        self.assertIn("PERMISSION_ROLE_FIELDS", source)
        self.assertIn("/setup roles", source)

        help_source = (ROOT / "spinback" / "commands" / "general.py").read_text(encoding="utf-8")
        self.assertIn("prefix_guide_lines", help_source)
        self.assertIn("Prefix commands", help_source)
        self.assertIn("/setup roles", help_source)

    def test_ticket_queue_overview_orders_by_priority_then_age(self):
        from spinback.staff.stats import queue_overview, sort_open_queue

        rows = [
            {
                "ticket_id": "LOW",
                "channel_id": 1,
                "priority": "low",
                "claimed_by": None,
                "opened_at": "2026-11-16T08:00:00+00:00",
            },
            {
                "ticket_id": "URGENT",
                "channel_id": 2,
                "priority": "urgent",
                "claimed_by": 42,
                "opened_at": "2026-11-16T11:00:00+00:00",
            },
            {
                "ticket_id": "LOW2",
                "channel_id": 3,
                "priority": "low",
                "claimed_by": 7,
                "opened_at": "2026-11-16T07:00:00+00:00",
            },
        ]
        self.assertEqual([row["ticket_id"] for row in sort_open_queue(rows)], ["URGENT", "LOW2", "LOW"])
        lines, hidden = queue_overview(rows, limit=2)
        self.assertEqual(hidden, 1)
        self.assertIn("🔴 Urgent", lines[0])
        self.assertIn("<@42>", lines[0])
        self.assertIn("<#3>", lines[1])
        self.assertIn("unclaimed", [line for line in queue_overview(rows, limit=3)[0] if "<#1>" in line][0])
        empty_lines, empty_hidden = queue_overview([])
        self.assertEqual((empty_lines, empty_hidden), ([], 0))

    def test_moderation_history_and_note_lines_render_stored_records(self):
        from spinback.staff.stats import history_detail, moderation_history_lines, note_lines

        rows = [
            {
                "actor_id": 99,
                "action": "warn",
                "metadata": "member=12345; spamming chat",
                "created_at": "2026-11-16T11:00:00+00:00",
            },
            {
                "actor_id": 98,
                "action": "ban",
                "metadata": "member=12345; raiding",
                "created_at": "2026-11-16T10:00:00+00:00",
            },
        ]
        lines = moderation_history_lines(rows)
        self.assertIn("**warn**", lines[0])
        self.assertIn("by <@99>", lines[0])
        self.assertIn("spamming chat", lines[0])
        self.assertNotIn("member=12345", lines[0])
        self.assertEqual(history_detail(None), "no details recorded")
        self.assertEqual(len(history_detail("x" * 400)), 140)
        notes = note_lines(
            [
                {
                    "actor_id": 5,
                    "metadata": json.dumps({"note": "Refund approved"}),
                    "created_at": "2026-11-16T11:00:00+00:00",
                },
                {"actor_id": 6, "metadata": "not json", "created_at": "2026-11-16T11:00:00+00:00"},
                {
                    "actor_id": 7,
                    "metadata": json.dumps({"note": "   "}),
                    "created_at": "2026-11-16T11:00:00+00:00",
                },
            ]
        )
        self.assertEqual(len(notes), 1)
        self.assertIn("Refund approved", notes[0])
        self.assertIn("<@5>", notes[0])

    def test_ticket_notes_and_member_history_read_from_sqlite(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.create_ticket(
                ticket_id="NOTE1",
                guild_id=42,
                channel_id=9801,
                owner_id=8801,
                issue="general",
                region="EU",
                opened_at="2026-11-16T09:00:00+00:00",
                last_activity_at="2026-11-16T09:00:00+00:00",
            )
            stored = database.add_ticket_note("NOTE1", 42, 8802, "  Customer   asked for a refund  ")
            self.assertEqual(stored, "Customer asked for a refund")
            with self.assertRaises(ValueError):
                database.add_ticket_note("NOTE1", 42, 8802, "   ")
            self.assertEqual(
                len(database.add_ticket_note("NOTE1", 42, 8802, "second note")), len("second note")
            )
            notes = database.ticket_notes(42, "NOTE1")
            self.assertEqual(len(notes), 2)
            self.assertEqual(notes[0]["actor_id"], 8802)
            self.assertIn("second note", notes[0]["metadata"])
            self.assertEqual(database.ticket_notes(99, "NOTE1"), [])
            database.audit(42, None, 777, "warn", "member=8801; posted spam")
            database.audit(42, None, 777, "warn", "member=8802; unrelated member")
            database.audit(42, None, 777, "note", "member=8801; not a moderation record")
            history = database.member_history(42, 8801)
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0]["action"], "warn")
            self.assertEqual(history[0]["actor_id"], 777)
            self.assertEqual(database.member_history(42, 8801, limit=0)[0]["action"], "warn")
            self.assertEqual(database.member_history(99, 8801), [])

    def test_new_staff_commands_are_registered_and_guided(self):
        import spinback.bot as bot_module
        from spinback.commands.guides import ACCESS_LABELS, COMMAND_ACCESS, catalog, render_guide

        tickets = ticket_commands.ticket_group
        for name in ("list", "note", "notes"):
            self.assertIsNotNone(tickets.get_command(name), name)
        self.assertIsNotNone(bot_module.bot.tree.get_command("modlog"))
        entries = catalog(bot_module.bot.tree)
        rendered = "\n".join(
            value for _, value in render_guide(entries, list(ACCESS_LABELS), max_total=20000)
        )
        for command in ("/ticket list", "/ticket note", "/ticket notes", "/modlog"):
            self.assertIn(command, rendered)
            self.assertEqual(COMMAND_ACCESS[command.lstrip("/")], "staff")
        for flag in ("list", "note", "notes"):
            self.assertIsNotNone(
                tickets.get_command(flag)._params["text"] if flag == "note" else tickets.get_command(flag)
            )

    def test_guide_catalog_covers_every_runtime_command(self):
        from spinback.bot import bot as runtime_bot
        from spinback.commands.guides import ACCESS_LABELS, COMMAND_ACCESS, catalog

        entries = catalog(runtime_bot.tree)
        self.assertGreaterEqual(len(entries), 30)
        self.assertEqual([entry.path for entry in entries if entry.path not in COMMAND_ACCESS], [])
        for entry in entries:
            self.assertIn(entry.access, ACCESS_LABELS)
            self.assertTrue(entry.usage.startswith("/" + entry.path))
        priority = next(entry for entry in entries if entry.path == "ticket priority")
        self.assertEqual(priority.options, (("priority", True),))
        self.assertIn("priority", priority.usage)
        self.assertEqual(priority.access_label, "Configured staff role")
        claim = next(entry for entry in entries if entry.path == "ticket claim")
        self.assertEqual(claim.usage, "/ticket claim")

    def test_guide_shows_only_what_the_viewer_may_use(self):
        from types import SimpleNamespace

        from spinback.bot import bot as runtime_bot
        from spinback.commands.guides import catalog, render_guide, viewer_access

        class FakeDatabase:
            def config(self, guild_id):
                return {"owner_role": 10, "co_owner_role": 11}

            def configured_permission_role_ids(self, guild_id):
                return [12, 13]

        fake_bot = SimpleNamespace(settings_owner_id=999, database=FakeDatabase())
        guild = SimpleNamespace(id=1, owner_id=5)

        def member(member_id, roles=(), **permissions):
            granted = {
                "administrator": False,
                "manage_guild": False,
                "manage_messages": False,
                "manage_channels": False,
            }
            granted.update(permissions)
            return SimpleNamespace(
                id=member_id,
                roles=[SimpleNamespace(id=role_id) for role_id in roles],
                guild_permissions=SimpleNamespace(**granted),
            )

        entries = catalog(runtime_bot.tree)
        plain = render_guide(entries, viewer_access(fake_bot, member(7), guild))
        titles = [name for name, _ in plain]
        self.assertNotIn("🔧 Bot owner", titles)
        self.assertNotIn("⚙️ Server setup", titles)
        self.assertIn("🚀 Start here", titles)
        self.assertTrue(any("info server" in value for _, value in plain))
        self.assertFalse(any("/sync" in value for _, value in plain))

        staff = render_guide(entries, viewer_access(fake_bot, member(7, roles=(12,)), guild))
        self.assertIn("🛡️ Moderation", [name for name, _ in staff])
        self.assertFalse(any("/giveaway config" in value for _, value in staff))

        admin = render_guide(entries, viewer_access(fake_bot, member(7, roles=(11,)), guild), max_total=6000)
        admin_values = "\n".join(value for _, value in admin)
        self.assertIn("⚙️ Server setup", [name for name, _ in admin])
        self.assertIn("/giveaway config", admin_values)
        self.assertNotIn("/sync", admin_values)

        discord_perms = render_guide(
            entries,
            viewer_access(
                fake_bot, member(7, administrator=True, manage_guild=True, manage_channels=True), guild
            ),
            max_total=6000,
        )
        discord_values = "\n".join(value for _, value in discord_perms)
        self.assertNotIn("⚙️ Server setup", [name for name, _ in discord_perms])
        self.assertNotIn("/giveaway config", discord_values)
        self.assertFalse(any("Moderation" == name.replace("🛡️ ", "") for name, _ in discord_perms))

        owner = render_guide(entries, viewer_access(fake_bot, member(5), guild))
        self.assertIn("⚙️ Server setup", [name for name, _ in owner])

        full = render_guide(entries, viewer_access(fake_bot, member(999), guild), max_total=6000)
        self.assertLessEqual(sum(len(name) + len(value) for name, value in full), 6000)
        for _name, value in full:
            self.assertLessEqual(len(value), 1024)

    def test_guide_autocomplete_and_detail_helpers(self):
        from spinback.bot import bot as runtime_bot
        from spinback.commands.guides import build_choices, catalog, command_detail, match_entries

        entries = catalog(runtime_bot.tree)
        matched = match_entries(entries, "ticket")
        self.assertTrue(all(entry.path.startswith("ticket") for entry in matched[:4]))
        self.assertIn("ban", [entry.path for entry in match_entries(entries, "ba")])
        self.assertLessEqual(len(match_entries(entries, "")), 25)
        self.assertEqual(match_entries(entries, "nothing-like-this"), [])

        detail = command_detail(next(entry for entry in entries if entry.path == "help"))
        self.assertIn("Usage: `/help [command]`", detail)
        self.assertIn("Access: Everyone", detail)

        rows = [
            {"question": "Which map?", "poll_id": "POLL1", "status": "open"},
            {"question": "Which mode?", "poll_id": "POLL2", "status": "ended"},
            {"question": "Hidden", "poll_id": None, "status": "open"},
        ]
        labelled = build_choices(rows, ("question", "poll_id", "status"), "poll_id", "")
        self.assertEqual(labelled[0], ("Which map? • POLL1 • open", "POLL1"))
        self.assertEqual(len(labelled), 2)
        self.assertEqual(
            build_choices(rows, ("question", "poll_id"), "poll_id", "mode"),
            [("Which mode? • POLL2", "POLL2")],
        )
        self.assertEqual(build_choices(rows, ("question", "poll_id"), "poll_id", "missing"), [])
        long_labels = build_choices(
            [{"question": "x" * 400, "poll_id": "P" * 40}], ("question", "poll_id"), "poll_id", ""
        )
        self.assertEqual(len(long_labels[0][0]), 100)
        self.assertEqual(len(rows), 3)

    def test_error_helper_text_and_command_paths(self):
        from spinback.bot import _wait_text, command_path
        from spinback.commands.tickets import ticket_group

        self.assertEqual(_wait_text(0), "1s")
        self.assertEqual(_wait_text(45.4), "45s")
        self.assertEqual(_wait_text(75), "1m 15s")
        self.assertEqual(command_path(ticket_group.get_command("priority")), "ticket priority")
        self.assertEqual(command_path(ticket_group), "ticket")

    def test_guild_polls_lists_every_status_for_autocomplete(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.create_poll(
                poll_id="POLLOLD",
                guild_id=42,
                channel_id=9200,
                creator_id=7001,
                question="Which map?",
                options_json='["Island", "Ragnarok"]',
                created_at="2026-01-01T00:00:00+00:00",
                ends_at="2026-01-02T00:00:00+00:00",
            )
            database.create_poll(
                poll_id="POLLNEW",
                guild_id=42,
                channel_id=9200,
                creator_id=7001,
                question="Which mode?",
                options_json='["Casual", "Hardcore"]',
                created_at="2026-02-01T00:00:00+00:00",
                ends_at="2026-02-02T00:00:00+00:00",
            )
            database.create_poll(
                poll_id="POLLOTHER",
                guild_id=99,
                channel_id=9201,
                creator_id=7001,
                question="Other server",
                options_json='["A", "B"]',
                created_at="2026-03-01T00:00:00+00:00",
                ends_at="2026-03-02T00:00:00+00:00",
            )
            database.end_poll("POLLOLD", 7001, "2026-01-03T00:00:00+00:00")
            polls = database.guild_polls(42)
            self.assertEqual([row["poll_id"] for row in polls], ["POLLNEW", "POLLOLD"])
            self.assertEqual({row["status"] for row in polls}, {"open", "ended"})
            self.assertEqual(database.guild_polls(42, limit=1)[0]["poll_id"], "POLLNEW")
            self.assertEqual([row["poll_id"] for row in database.active_polls(42)], ["POLLNEW"])

    def test_identifier_commands_offer_live_autocomplete(self):
        import asyncio
        from types import SimpleNamespace

        import spinback.bot as bot_module

        tree = bot_module.bot.tree
        giveaway_end = tree.get_command("giveaway").get_command("end")
        for command, parameter in ((giveaway_end, "giveaway_id"),):
            self.assertIsNotNone(command._params[parameter].autocomplete, command.name)
        help_command = tree.get_command("help")
        self.assertIsNotNone(help_command._params["command"].autocomplete)
        self.assertEqual(
            asyncio.run(
                giveaway_end._params["giveaway_id"].autocomplete(SimpleNamespace(guild_id=None), "ni")
            ),
            [],
        )

    def test_error_handler_answers_with_one_clear_ephemeral_message(self):
        import asyncio
        from types import SimpleNamespace

        from discord import app_commands

        import spinback.bot as bot_module

        class Recorder:
            def __init__(self):
                self.messages = []

            async def send_message(self, content=None, **kwargs):
                self.messages.append(content)

            async def send(self, content=None, **kwargs):
                self.messages.append(content)

            def is_done(self):
                return False

        def answer(error):
            target = SimpleNamespace(
                response=Recorder(),
                followup=Recorder(),
                guild_id=1,
                user=SimpleNamespace(id=2),
            )
            asyncio.run(bot_module.on_app_command_error(target, error))
            return " ".join(str(item) for item in target.response.messages)

        self.assertIn("42s", answer(app_commands.CommandOnCooldown(app_commands.Cooldown(1, 30.0), 42.0)))
        failure = app_commands.CheckFailure("no access")
        failure.command = ticket_commands.ticket_group.get_command("stats")
        self.assertIn("type `ticket stats` on its panel", answer(failure))
        self.assertIn("manage_messages", answer(app_commands.BotMissingPermissions(["manage_messages"])))
        self.assertIn("inside a server", answer(app_commands.NoPrivateMessage()))

    def test_destructive_and_expensive_commands_are_rate_limited(self):
        from spinback.bot import bot as runtime_bot

        limited = {
            "report": runtime_bot.tree.get_command("report"),
            "ticket stats": ticket_commands.ticket_group.get_command("stats"),
            "ticket transcript": ticket_commands.ticket_group.get_command("transcript"),
            "info server": info_commands.info_group.get_command("server"),
        }
        for label, command in limited.items():
            self.assertGreaterEqual(len(command.checks), 1, label)
        unlimited = ticket_commands.ticket_group.get_command("claim")
        self.assertEqual([check for check in unlimited.checks], list(unlimited.checks))

    def test_status_endpoint_serves_a_compact_health_document(self):
        import urllib.error
        import urllib.request

        from spinback.core.health import DEFAULT_PORT, HealthServer, health_enabled, resolve_port

        self.assertEqual(resolve_port({}), DEFAULT_PORT)
        self.assertEqual(resolve_port({"PORT": "1919"}), 1919)
        self.assertEqual(resolve_port({"PORT": "1919", "HEALTH_PORT": "2020"}), 2020)
        self.assertEqual(resolve_port({"PORT": "http"}), DEFAULT_PORT)
        self.assertEqual(resolve_port({"HEALTH_PORT": "70000"}), DEFAULT_PORT)
        self.assertTrue(health_enabled({}))
        self.assertFalse(health_enabled({"HEALTH_DISABLED": "TRUE"}))

        server = HealthServer(
            lambda: {"connected_servers": 2, "uptime_seconds": 15, "schema_version": SCHEMA_VERSION},
            host="127.0.0.1",
            port=0,
        )
        self.assertTrue(server.start())
        self.assertTrue(server.running)
        base = f"http://127.0.0.1:{server.port}"
        try:
            with urllib.request.urlopen(f"{base}/health", timeout=5) as response:
                self.assertEqual(response.status, 200)
                self.assertEqual(response.headers["Cache-Control"], "no-store")
                payload = json.loads(response.read().decode("utf-8"))
            self.assertEqual(payload["status"], "ok")
            self.assertEqual(payload["connected_servers"], 2)
            self.assertEqual(payload["schema_version"], SCHEMA_VERSION)
            with urllib.request.urlopen(f"{base}/", timeout=5) as root_response:
                self.assertEqual(root_response.status, 200)
            with self.assertRaises(urllib.error.HTTPError) as missing:
                urllib.request.urlopen(f"{base}/does-not-exist", timeout=5)
            self.assertEqual(missing.exception.code, 404)
            rejected_request = urllib.request.Request(f"{base}/health", data=b"{}", method="POST")
            with self.assertRaises(urllib.error.HTTPError) as rejected:
                urllib.request.urlopen(rejected_request, timeout=5)
            self.assertEqual(rejected.exception.code, 405)
        finally:
            server.stop()
        self.assertFalse(server.running)

    def test_status_endpoint_degrades_when_the_report_fails(self):
        import urllib.error
        import urllib.request

        from spinback.core.health import HealthServer

        def broken():
            raise RuntimeError("boom")

        server = HealthServer(broken, host="127.0.0.1", port=0)
        self.assertEqual(
            server.document(),
            (503, {"status": "degraded", "detail": "status report unavailable"}),
        )
        self.assertTrue(server.start())
        try:
            with self.assertRaises(urllib.error.HTTPError) as failure:
                urllib.request.urlopen(f"http://127.0.0.1:{server.port}/health", timeout=5)
            self.assertEqual(failure.exception.code, 503)
            body = json.loads(failure.exception.read().decode("utf-8"))
            self.assertEqual(body["status"], "degraded")
        finally:
            server.stop()

    def test_bot_health_report_keeps_only_coarse_runtime_facts(self):
        from spinback.bot import bot as runtime_bot

        report = runtime_bot.health_report()
        self.assertEqual(report["status"], "ok")
        self.assertEqual(report["service"], "spinback-manager")
        self.assertEqual(report["schema_version"], SCHEMA_VERSION)
        self.assertIsInstance(report["uptime_seconds"], int)
        self.assertIsInstance(report["connected_servers"], int)
        self.assertNotIn("token", json.dumps(report).lower())
        self.assertNotIn("guild_ids", report)
        runtime_bot.health_server.stop()
        self.assertFalse(runtime_bot.health_server.running)

    def test_feedback_round_trip_replaces_rating_and_audits_it(self):
        from datetime import datetime

        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.create_ticket(
                ticket_id="FB1",
                guild_id=42,
                channel_id=9601,
                owner_id=8801,
                issue="general",
                region="EU",
                opened_at="2026-11-16T09:00:00+00:00",
                last_activity_at="2026-11-16T09:00:00+00:00",
            )
            database.update_ticket(
                "FB1", status="closed", closed_at="2026-11-16T10:00:00+00:00", closed_by=8802
            )
            noon = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
            self.assertIsNone(database.feedback_for("FB1"))
            self.assertEqual(database.feedback_pending(now=noon), ["FB1"])

            self.assertEqual(database.save_feedback("FB1", 42, 8801, 5), 5)
            self.assertEqual(database.save_feedback("FB1", 42, 8801, 4), 4)
            self.assertEqual(database.feedback_summary(42), (4.0, 1))
            self.assertEqual(database.feedback_scores(42), [4])
            self.assertEqual(database.feedback_for("FB1")["score"], 4)
            self.assertEqual(database.feedback_pending(now=noon), [])
            self.assertEqual(database.feedback_pending(now=datetime(2026, 11, 30, 12, 0, tzinfo=UTC)), [])
            self.assertEqual(database.feedback_summary(99), (None, 0))
            with database.connect() as db:
                audit = db.execute(
                    "SELECT * FROM audit_log WHERE ticket_id='FB1' AND action='feedback_recorded'"
                ).fetchall()
            self.assertEqual(len(audit), 2)
            with self.assertRaises(ValueError):
                database.save_feedback("FB1", 42, 8801, 9)

    def test_feedback_view_rejects_strangers_and_records_owner_rating(self):
        from spinback.core.utils import feedback_custom_id
        from spinback.ui.views import TicketFeedbackView

        self.assertEqual(feedback_custom_id(5, "FB1"), "spinback:feedback:FB1:5")
        self.assertEqual(feedback_custom_id(3, "bad id!/../x"), "spinback:feedback:badidx:3")
        for bad_score, bad_id in ((0, "FB1"), (6, "FB1"), (3, "")):
            with self.assertRaises(ValueError):
                feedback_custom_id(bad_score, bad_id)

        class Response:
            def __init__(self):
                self.messages = []
                self.deferred = False

            def is_done(self):
                return False

            async def send_message(self, message, ephemeral=False):
                self.messages.append(message)

            async def defer(self, ephemeral=False):
                self.deferred = True

        class Followup:
            def __init__(self):
                self.messages = []

            async def send(self, message, ephemeral=False, view=None):
                self.messages.append(message)

        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.create_ticket(
                ticket_id="FB1",
                guild_id=42,
                channel_id=9601,
                owner_id=8801,
                issue="general",
                region="EU",
                opened_at="2026-11-16T09:00:00+00:00",
                last_activity_at="2026-11-16T09:00:00+00:00",
            )
            database.update_ticket(
                "FB1", status="closed", closed_at="2026-11-16T10:00:00+00:00", closed_by=8802
            )
            service = SimpleNamespace(db=database)
            view = TicketFeedbackView(service, "FB1")
            self.assertEqual(
                sorted(item.custom_id for item in view.children),
                [f"spinback:feedback:FB1:{score}" for score in (1, 2, 3, 4, 5)],
            )

            stranger = SimpleNamespace(
                user=SimpleNamespace(id=9999), response=Response(), followup=Followup()
            )
            asyncio.run(view._rate(stranger, 5))
            self.assertIn("Only the ticket owner", stranger.response.messages[0])
            self.assertIsNone(database.feedback_for("FB1"))

            owner = SimpleNamespace(user=SimpleNamespace(id=8801), response=Response(), followup=Followup())
            asyncio.run(view._rate(owner, 5))
            self.assertTrue(owner.response.deferred)
            self.assertEqual(database.feedback_for("FB1")["score"], 5)
            self.assertIn("5/5", owner.followup.messages[0])

            unknown = TicketFeedbackView(service, "NOPE")
            ghost = SimpleNamespace(user=SimpleNamespace(id=8801), response=Response(), followup=Followup())
            asyncio.run(unknown._rate(ghost, 3))
            self.assertIn("Only the ticket owner", ghost.response.messages[0])

    def test_ticket_close_request_is_atomic_and_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.create_ticket(
                ticket_id="REQCLOSE",
                guild_id=42,
                channel_id=9011,
                owner_id=7004,
                issue="general",
                region="EU",
                opened_at="now",
                last_activity_at="now",
            )
            self.assertTrue(database.request_ticket_close("REQCLOSE", 7004))
            self.assertFalse(database.request_ticket_close("REQCLOSE", 7004))
            self.assertEqual(database.ticket("REQCLOSE")["status"], "close_requested")
            database.update_ticket("REQCLOSE", status="closed")
            self.assertFalse(database.request_ticket_close("REQCLOSE", 7004))

    def test_owner_keep_open_clears_close_request_and_auto_close(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.create_ticket(
                ticket_id="KEEP",
                guild_id=42,
                channel_id=9010,
                owner_id=7003,
                issue="general",
                region="EU",
                opened_at="now",
                last_activity_at="old",
            )
            database.update_ticket(
                "KEEP",
                status="close_requested",
                close_requested_by=7003,
                inactivity_notice_at="old",
                auto_close_at="later",
                auto_close_reason="owner_left",
            )
            self.assertTrue(database.keep_ticket_open("KEEP"))
            row = database.ticket("KEEP")
            self.assertEqual(row["status"], "open")
            self.assertIsNone(row["close_requested_by"])
            self.assertIsNone(row["inactivity_notice_at"])
            self.assertIsNone(row["auto_close_at"])
            self.assertIsNone(row["auto_close_reason"])
            self.assertFalse(database.keep_ticket_open("missing"))

    def test_ticket_claim_requires_explicit_transfer_and_is_audited(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.create_ticket(
                ticket_id="CLAIM1",
                guild_id=42,
                channel_id=9012,
                owner_id=7001,
                issue="general",
                region="EU",
                opened_at="now",
                last_activity_at="now",
            )
            self.assertEqual(database.assign_ticket("CLAIM1", 7101), ("assigned", None))
            self.assertEqual(database.assign_ticket("CLAIM1", 7101), ("already_assigned", 7101))
            self.assertEqual(database.assign_ticket("CLAIM1", 7102), ("already_claimed", 7101))
            self.assertEqual(
                database.assign_ticket("CLAIM1", 7102, actor_id=7103, allow_reassign=True),
                ("assigned", 7101),
            )
            self.assertEqual(database.ticket("CLAIM1")["claimed_by"], 7102)
            with database.connect() as db:
                audits = db.execute(
                    "SELECT actor_id, action FROM audit_log WHERE ticket_id='CLAIM1' AND action LIKE 'ticket_%' ORDER BY id"
                ).fetchall()
            self.assertEqual(
                [(row["actor_id"], row["action"]) for row in audits],
                [
                    (7101, "ticket_claimed"),
                    (7103, "ticket_reassigned"),
                ],
            )

    def test_inactivity_dm_failure_is_recorded_once_without_auto_close(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.create_ticket(
                ticket_id="NODM1",
                guild_id=42,
                channel_id=9013,
                owner_id=7002,
                issue="general",
                region="EU",
                opened_at="now",
                last_activity_at="old",
            )
            self.assertTrue(database.mark_inactivity_dm_unavailable("NODM1", "2026-01-01T00:00:00+00:00"))
            row = database.ticket("NODM1")
            self.assertIsNotNone(row["inactivity_notice_at"])
            self.assertIsNone(row["auto_close_at"])
            self.assertEqual(row["auto_close_reason"], "dm_unavailable")
            self.assertFalse(database.mark_inactivity_dm_unavailable("NODM1", "2026-01-01T00:05:00+00:00"))
            database.mark_activity("NODM1")
            self.assertTrue(database.mark_inactivity_dm_unavailable("NODM1", "2026-01-01T01:00:00+00:00"))
            with database.connect() as db:
                count = db.execute(
                    "SELECT COUNT(*) FROM audit_log WHERE ticket_id='NODM1' AND action='inactivity_notice_dm_unavailable'"
                ).fetchone()[0]
            self.assertEqual(count, 2)

    def test_one_open_ticket_constraint(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            values = dict(
                guild_id=42,
                owner_id=7001,
                issue="first",
                region="EU",
                opened_at="now",
                last_activity_at="now",
            )
            database.create_ticket(ticket_id="ONE", channel_id=1, **values)
            with self.assertRaises(sqlite3.IntegrityError):
                database.create_ticket(ticket_id="TWO", channel_id=2, **values)
            database.update_ticket("ONE", status="closed")
            database.create_ticket(ticket_id="TWO", channel_id=2, **values)

    def test_orphaned_ticket_cleanup_is_audited_and_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.create_ticket(
                ticket_id="ORPHAN",
                guild_id=42,
                channel_id=9002,
                owner_id=7002,
                issue="missing channel",
                region="EU",
                opened_at="now",
                last_activity_at="now",
            )
            self.assertTrue(database.close_orphaned_ticket("ORPHAN"))
            self.assertFalse(database.close_orphaned_ticket("ORPHAN"))
            row = database.ticket("ORPHAN")
            self.assertEqual(row["status"], "closed")
            self.assertEqual(row["close_reason"], "Channel missing (auto-cleaned)")
            with database.connect() as db:
                audit = db.execute(
                    "SELECT action FROM audit_log WHERE ticket_id='ORPHAN' AND action='channel_missing_cleanup'"
                ).fetchone()
            self.assertEqual(audit["action"], "channel_missing_cleanup")

    def test_ticket_close_is_atomic_and_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.create_ticket(
                ticket_id="CLOSE1",
                guild_id=42,
                channel_id=9003,
                owner_id=7003,
                issue="general",
                region="EU",
                opened_at="now",
                last_activity_at="now",
            )
            values = dict(
                closed_by=7004,
                reason="Resolved",
                closed_at="2025-01-01T00:00:00+00:00",
                region="EU",
                issue="general",
                transcript_filename="CLOSE1.html",
            )
            self.assertTrue(database.finalize_ticket_close("CLOSE1", **values))
            self.assertFalse(database.finalize_ticket_close("CLOSE1", **values))
            row = database.ticket("CLOSE1")
            self.assertEqual(row["status"], "closed")
            self.assertEqual(row["transcript_filename"], "CLOSE1.html")
            self.assertEqual(database.closed_count(42, "EU"), 1)
            with database.connect() as db:
                audit_count = db.execute(
                    "SELECT COUNT(*) FROM audit_log WHERE ticket_id='CLOSE1' AND action='closed'"
                ).fetchone()[0]
            self.assertEqual(audit_count, 1)

    def test_migration_adds_poll_metadata_and_giveaway_tables_to_legacy_database(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "manager.sqlite3"
            legacy = sqlite3.connect(path)
            legacy.execute(
                "CREATE TABLE polls (poll_id TEXT PRIMARY KEY, guild_id INTEGER NOT NULL, "
                "channel_id INTEGER NOT NULL, message_id INTEGER, creator_id INTEGER NOT NULL, "
                "question TEXT NOT NULL, options_json TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', "
                "created_at TEXT NOT NULL, ends_at TEXT NOT NULL, ended_at TEXT)"
            )
            legacy.execute(
                "INSERT INTO polls(poll_id,guild_id,channel_id,creator_id,question,options_json,created_at,ends_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    "OLDPOLL",
                    42,
                    9200,
                    7001,
                    "Legacy question",
                    json.dumps(["Yes", "No"]),
                    "2026-01-01T00:00:00+00:00",
                    "2026-01-02T00:00:00+00:00",
                ),
            )
            legacy.commit()
            legacy.close()

            database = Database(path)
            database.migrate()
            self.assertTrue(database.startup_check()["ok"])
            self.assertEqual(database.startup_check()["schema_version"], SCHEMA_VERSION)
            self.assertEqual(database.poll_for_guild(42, "OLDPOLL")["description"], "")
            with database.connect() as db:
                tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("giveaways", tables)
            self.assertIn("giveaway_entries", tables)
            self.assertIn("ticket_feedback", tables)

    def test_poll_storage_configuration_votes_and_removal(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            self.assertIsNone(database.poll_settings(42))
            database.upsert_poll_settings(42, channel_id=9200, default_duration_hours=12)
            settings = database.poll_settings(42)
            self.assertEqual(settings["channel_id"], 9200)
            self.assertEqual(settings["default_duration_hours"], 12)
            database.clear_poll_channel(42)
            settings = database.poll_settings(42)
            self.assertIsNone(settings["channel_id"])
            self.assertEqual(settings["default_duration_hours"], 12)
            database.upsert_poll_settings(42, channel_id=9200)
            with self.assertRaises(ValueError):
                database.upsert_poll_settings(42, default_duration_hours=0)

            database.create_poll(
                poll_id="POLL1234",
                guild_id=42,
                channel_id=9200,
                creator_id=7001,
                question="Which map?",
                description="Choose the next community map.",
                options_json='["Island", "Ragnarok"]',
                created_at="2026-01-01T00:00:00+00:00",
                ends_at="2026-01-02T00:00:00+00:00",
            )
            self.assertEqual(
                database.poll_for_guild(42, "POLL1234")["description"], "Choose the next community map."
            )
            self.assertIsNone(database.poll_for_guild(99, "POLL1234"))
            self.assertEqual(database.poll_options("POLL1234"), ["Island", "Ragnarok"])
            self.assertTrue(database.set_poll_message_id("POLL1234", 98765))
            self.assertEqual(database.polls_with_messages_all()[0]["message_id"], 98765)
            self.assertEqual(
                database.cast_poll_vote("POLL1234", 7002, 0, "2026-01-01T01:00:00+00:00"), "recorded"
            )
            self.assertEqual(
                database.cast_poll_vote("POLL1234", 7002, 1, "2026-01-01T02:00:00+00:00"), "recorded"
            )
            self.assertEqual(database.poll_results("POLL1234"), {1: 1})
            self.assertEqual(
                database.cast_poll_vote("POLL1234", 7003, 4, "2026-01-01T03:00:00+00:00"), "invalid_option"
            )
            self.assertTrue(database.end_poll("POLL1234", 7001, "2026-01-01T04:00:00+00:00"))
            self.assertEqual(
                database.cast_poll_vote("POLL1234", 7003, 0, "2026-01-01T05:00:00+00:00"), "closed"
            )
            self.assertEqual(database.polls_with_messages_all()[0]["status"], "ended")
            removed = database.remove_poll("POLL1234", removed_by=7001)
            self.assertEqual(removed["question"], "Which map?")
            self.assertEqual(database.poll_results("POLL1234"), {})
            self.assertIsNone(database.poll_for_guild(42, "POLL1234"))

            database.create_poll(
                poll_id="EXPIRED1",
                guild_id=42,
                channel_id=9200,
                creator_id=7001,
                question="Expired?",
                options_json='["Yes", "No"]',
                created_at="2026-01-01T00:00:00+00:00",
                ends_at="2026-01-01T01:00:00+00:00",
            )
            self.assertEqual(
                database.cast_poll_vote("EXPIRED1", 7002, 0, "2026-01-01T01:00:00+00:00"), "expired"
            )
            self.assertEqual(database.poll_for_guild(42, "EXPIRED1")["status"], "ended")

    def test_giveaway_entries_and_winner_draw_persist_safely(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.create_giveaway(
                giveaway_id="GIVEAWAY1",
                guild_id=42,
                channel_id=9201,
                creator_id=7001,
                reward_type="RCE item pack",
                ping_role_id=None,
                winner_count=2,
                created_at="2026-01-01T00:00:00+00:00",
                ends_at="2026-01-02T00:00:00+00:00",
            )
            self.assertTrue(database.set_giveaway_message_id("GIVEAWAY1", 55501))
            self.assertEqual(len(database.active_giveaways(42)), 1)
            self.assertEqual(
                database.enter_giveaway(42, "GIVEAWAY1", 7002, "2026-01-01T01:00:00+00:00"), "entered"
            )
            self.assertEqual(
                database.enter_giveaway(42, "GIVEAWAY1", 7002, "2026-01-01T01:01:00+00:00"), "already_entered"
            )
            self.assertEqual(
                database.enter_giveaway(99, "GIVEAWAY1", 7003, "2026-01-01T02:00:00+00:00"), "missing"
            )
            self.assertEqual(database.giveaway_entry_count("GIVEAWAY1"), 1)
            row, winners, state = database.finalize_giveaway(42, "GIVEAWAY1", "2026-01-01T12:00:00+00:00")
            self.assertEqual(state, "not_due")
            self.assertEqual(row["status"], "open")
            self.assertEqual(winners, [])
            row, winners, state = database.finalize_giveaway(
                42, "GIVEAWAY1", "2026-01-01T12:00:00+00:00", ended_by=7001, force=True
            )
            self.assertEqual(state, "ended")
            self.assertEqual(row["status"], "ended")
            self.assertEqual(winners, [7002])
            row, winners_again, state = database.finalize_giveaway(
                42, "GIVEAWAY1", "2026-01-01T13:00:00+00:00", ended_by=7001, force=True
            )
            self.assertEqual(state, "already_ended")
            self.assertEqual(winners_again, winners)
            self.assertEqual(database.active_giveaways(42), [])

    def test_giveaway_commands_are_registered_from_their_module(self):
        for name, group, expected in (
            ("community/giveaways.py", "giveaway_group", {"config", "end", "list"}),
        ):
            path = ROOT / "spinback" / name
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            registered = set()
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for decorator in node.decorator_list:
                    if not _is_command_decorator(decorator):
                        continue
                    command_factory = decorator.func
                    if not (
                        isinstance(command_factory.value, ast.Name) and command_factory.value.id == group
                    ):
                        continue
                    command_name = next(
                        (keyword.value.value for keyword in decorator.keywords if keyword.arg == "name"),
                        None,
                    )
                    if command_name:
                        registered.add(command_name)
            self.assertEqual(registered, expected, name)
        source = bot_sources()
        self.assertNotIn("register_poll_commands(bot", source)  # /poll belongs to the RCE bot now
        self.assertIn("register_giveaway_commands(bot, giveaway_group", source)
        self.assertNotIn(
            "def register_poll_commands",  # open polls still finish; the /poll commands are gone
            (ROOT / "spinback" / "community" / "polls.py").read_text(encoding="utf-8"),
        )
        self.assertIn(
            "def register_giveaway_commands",
            (ROOT / "spinback" / "community" / "giveaways.py").read_text(encoding="utf-8"),
        )

    def test_giveaway_dashboard_exposes_the_expected_controls(self):
        from spinback.community.giveaways import GiveawayDashboardView, GiveawayEntryView, GiveawayService

        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            giveaway_service = GiveawayService(database)
            giveaway_view = GiveawayDashboardView(giveaway_service, 42, 7001)
            entry_view = GiveawayEntryView(giveaway_service, "GIVEAWAY1")
        self.assertEqual(
            {item.label for item in giveaway_view.children}, {"Configure Giveaway", "View Active"}
        )
        self.assertIsNone(entry_view.timeout)
        self.assertEqual(entry_view.children[0].custom_id, "spinback:giveaway:GIVEAWAY1:enter")

    def test_giveaway_commands_are_registered_on_the_runtime_tree(self):
        from spinback.bot import bot as runtime_bot

        giveaway_group = runtime_bot.tree.get_command("giveaway")
        self.assertIsNotNone(giveaway_group)
        self.assertEqual(
            {command.name for command in giveaway_group.commands},
            {"config", "end", "list"},
        )

    def test_commands_the_rce_bot_owns_are_not_duplicated(self):
        from spinback.bot import bot as runtime_bot

        # Both bots sit in the same server: /poll, /wipe and /leaderboard belong to the RCE bot.
        for name in ("poll", "wipe", "leaderboard"):
            self.assertIsNone(runtime_bot.tree.get_command(name), name)
        self.assertIsNotNone(runtime_bot.tree.get_command("staffboard"))
        # Open polls from before still close on time and keep their vote buttons.
        self.assertTrue(hasattr(runtime_bot, "poll_expiration_loop"))

    def test_optional_postgres_baseline_lists_poll_tables(self):
        source = (ROOT / "spinback" / "core" / "postgres.py").read_text(encoding="utf-8")
        for table in ("poll_settings", "polls", "poll_votes"):
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {table}", source)

    def test_poll_options_are_parsed_and_bounded(self):
        self.assertEqual(parse_poll_options(" Island | Ragnarok "), ["Island", "Ragnarok"])
        with self.assertRaises(ValueError):
            parse_poll_options("Only one")
        with self.assertRaises(ValueError):
            parse_poll_options("Yes|Yes")
        with self.assertRaises(ValueError):
            parse_poll_options("|".join(f"Option {i}" for i in range(11)))
        with self.assertRaises(ValueError):
            parse_poll_options("x" * 101 + "|No")

    def test_poll_embed_shows_results_and_actual_end_time(self):
        poll = {
            "poll_id": "POLL1234",
            "question": "Which map?",
            "description": "Community context for the choice.",
            "status": "ended",
            "ends_at": "2026-01-02T00:00:00+00:00",
            "ended_at": "2026-01-01T00:00:00+00:00",
        }
        result = poll_embed(poll, ["Island", "Ragnarok"], {0: 2, 1: 1})
        self.assertEqual(result.title, "📊 Which map?")
        self.assertTrue(result.description.startswith("Community context for the choice."))
        self.assertIn("Voting has ended", result.description)
        self.assertEqual(result.fields[2].name, "🗳️ Total votes")
        self.assertEqual(result.fields[2].value, "**3**")
        self.assertEqual(result.fields[3].name, "🕒 Closed at")
        self.assertEqual(result.fields[3].value, "<t:1767225600:R>")
        self.assertIn("Poll ID: POLL1234", result.footer.text)
        self.assertNotIn("Change vote anytime", result.footer.text)

    def test_poll_vote_view_has_a_persistent_per_poll_component_id(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            view = PollVoteView(database, "POLL1234", ["Yes", "No"])
            self.assertIsNone(view.timeout)
            selectors = [item for item in view.children if isinstance(item, discord.ui.Select)]
            self.assertEqual(len(selectors), 1)
            self.assertEqual(selectors[0].custom_id, "spinback:poll:POLL1234:vote")

    def test_extra_ticket_roles_enforce_the_ten_role_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            for role_id in range(1, 11):
                self.assertTrue(database.add_staff_role(42, role_id))
            self.assertFalse(database.add_staff_role(42, 10))
            with self.assertRaises(ValueError):
                database.add_staff_role(42, 11)
            self.assertEqual(database.staff_role_ids(42), list(range(1, 11)))

    def test_ticket_access_roles_deduplicate_and_keep_permission_roles_first(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.upsert_config(
                42, owner_role=11, co_owner_role=12, head_admin_role=13, admin_role=14, moderator_role=15
            )
            database.add_staff_role(42, 15)
            database.add_staff_role(42, 16)
            self.assertEqual(database.ticket_access_role_ids(42), [11, 12, 13, 14, 15, 16])

    def test_inactivity_component_ids_are_ticket_specific_and_bounded(self):
        first = inactivity_custom_id("keep", "A1B2C3D4")
        second = inactivity_custom_id("keep", "E5F6G7H8")
        self.assertNotEqual(first, second)
        self.assertEqual(first, "spinback:inactive:A1B2C3D4:keep")
        self.assertLessEqual(len(inactivity_custom_id("close", "x" * 200)), 100)
        with self.assertRaises(ValueError):
            inactivity_custom_id("unknown", "A1B2C3D4")

    def test_inactivity_indicator_accepts_legacy_naive_timestamps(self):
        from datetime import datetime

        naive_now = datetime.now(UTC).replace(tzinfo=None).isoformat()
        indicator, duration = inactivity_indicator(naive_now, 24)
        self.assertEqual(indicator, "🟢")
        self.assertTrue(duration.endswith("m"))

    def test_ticket_status_title_is_idempotent_and_bounded(self):
        once = ticket_status_title("💜 Support Ticket", "🟢")
        twice = ticket_status_title(once, "🟡")
        self.assertEqual(once, "🟢 🎫 Support Ticket")
        self.assertEqual(twice, "🟡 🎫 Support Ticket")
        self.assertEqual(ticket_status_title("🟢 🎫 " + "x" * 400, "🔴")[:2], "🔴 ")
        self.assertLessEqual(len(ticket_status_title("🎫 " + "x" * 400, "🔴")), 256)

    def test_schema_urgent_columns_and_configured_permission_roles(self):
        with tempfile.TemporaryDirectory() as directory:
            database = Database(Path(directory) / "manager.sqlite3")
            database.migrate()
            database.upsert_config(
                42, owner_role=11, co_owner_role=12, head_admin_role=13, admin_role=14, moderator_role=15
            )
            database.create_ticket(
                ticket_id="URGENT",
                guild_id=42,
                channel_id=3,
                owner_id=9,
                issue="x",
                region="EU",
                opened_at="now",
                last_activity_at="now",
            )
            database.update_ticket("URGENT", urgent_at="now", urgent_by=99)
            config_columns = {row[1] for row in database.connect().execute("PRAGMA table_info(guild_config)")}
            ticket_columns = {row[1] for row in database.connect().execute("PRAGMA table_info(tickets)")}
            self.assertTrue({"urgent_at", "urgent_by"} <= config_columns)
            self.assertTrue({"urgent_at", "urgent_by"} <= ticket_columns)
            self.assertEqual(database.configured_permission_role_ids(42), [11, 12, 13, 14, 15])

    def test_deferred_interactions_never_answer_with_initial_response(self):
        def call_path(call):
            parts = []
            current = call.func
            while isinstance(current, ast.Attribute):
                parts.append(current.attr)
                current = current.value
            if isinstance(current, ast.Name):
                parts.append(current.id)
            return ".".join(reversed(parts))

        def scoped_nodes(root):
            pending = list(ast.iter_child_nodes(root))
            while pending:
                child = pending.pop()
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)):
                    continue
                yield child
                pending.extend(ast.iter_child_nodes(child))

        for path in (
            *BOT_FILES,
            ROOT / "spinback" / "ui" / "views.py",
            ROOT / "spinback" / "ui" / "dashboard_setup.py",
            ROOT / "spinback" / "tickets" / "service.py",
            ROOT / "spinback" / "commands" / "general.py",
        ):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                calls = [child for child in scoped_nodes(node) if isinstance(child, ast.Call)]
                defer_lines = [call.lineno for call in calls if call_path(call).endswith("response.defer")]
                response_lines = [
                    call.lineno for call in calls if call_path(call).endswith("response.send_message")
                ]
                for defer_line in defer_lines:
                    self.assertFalse(
                        any(line > defer_line for line in response_lines),
                        f"{path}:{node.name} sends an initial response after deferring",
                    )

    def test_report_proof_urls_require_absolute_http_or_https(self):
        self.assertTrue(is_http_url("https://evidence.example/report/123"))
        self.assertTrue(is_http_url("http://example.org/file.png"))
        self.assertFalse(is_http_url("javascript:alert(1)"))
        self.assertFalse(is_http_url("relative/path"))
        self.assertFalse(is_http_url("https://"))

    def test_report_command_is_public_and_accepts_link_or_uploaded_proof(self):
        source = (ROOT / "spinback" / "commands" / "moderation.py").read_text(encoding="utf-8")
        start = source.index('@bot.tree.command(name="report"')
        end = source.index('@bot.tree.command(name="modlog"', start)
        command = source[start:end]
        self.assertIn("member: discord.Member", command)
        self.assertIn("proof_link: str | None", command)
        self.assertIn("proof_file: discord.Attachment | None", command)
        self.assertNotIn("has_permissions", command)
        self.assertIn("report_channel", command)

    def test_dashboard_deferred_updates_fall_back_to_ephemeral_confirmation(self):
        source = (ROOT / "spinback" / "ui" / "dashboard_setup.py").read_text(encoding="utf-8")
        self.assertIn("async def finish(self, interaction, result_embed, view=None):", source)
        self.assertIn("await interaction.followup.send(embed=result_embed, ephemeral=True)", source)
        self.assertEqual(source.count("await interaction.edit_original_response("), 1)

    def test_dashboard_channel_select_resolves_command_channel_values(self):
        from spinback.ui.dashboard_setup import _resolve_selected_channel

        selected = SimpleNamespace(id=123)
        cached_channel = object()

        class CachedGuild:
            id = 42

            def get_channel(self, channel_id):
                return cached_channel if channel_id == 123 else None

            def get_thread(self, channel_id):
                return None

            async def fetch_channel(self, channel_id):
                raise AssertionError("cached channel should not be fetched")

        resolved = asyncio.run(_resolve_selected_channel(CachedGuild(), selected))
        self.assertIs(resolved, cached_channel)

        fetched_channel = object()

        class UncachedGuild:
            id = 42

            def get_channel(self, channel_id):
                return None

            def get_thread(self, channel_id):
                return None

            async def fetch_channel(self, channel_id):
                return fetched_channel

        resolved = asyncio.run(_resolve_selected_channel(UncachedGuild(), selected))
        self.assertIs(resolved, fetched_channel)

    def test_dashboard_save_callbacks_acknowledge_before_database_writes(self):
        source = (ROOT / "spinback" / "ui" / "dashboard_setup.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        expected_writes = {
            ("PermissionRolesStepTwoView", "save"): "self.database.upsert_config",
            ("TicketSetupWizardView", "save"): "self.save_settings",
            ("TicketSetupWizardView", "publish"): "self.save_settings",
            ("ExtraTicketAccessWizardView", "apply"): "self.database.add_staff_role",
            ("WelcomeStepTwoView", "save"): "self.database.upsert_config",
            ("VerificationWizardView", "save"): "self.save_settings",
            ("VerificationWizardView", "publish"): "self.save_settings",
            ("AnnouncementSettingsWizardView", "save"): "self.database.upsert_config",
            ("ReportChannelWizardView", "save"): "self.database.upsert_config",
        }
        for class_node in (node for node in tree.body if isinstance(node, ast.ClassDef)):
            for method in class_node.body:
                if not isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                key = (class_node.name, method.name)
                write_marker = expected_writes.get(key)
                if not write_marker:
                    continue
                body = ast.get_source_segment(source, method)
                defer = body.find("await interaction.response.defer()")
                write = body.find(write_marker)
                self.assertGreaterEqual(defer, 0, key)
                self.assertGreaterEqual(write, 0, key)
                self.assertLess(defer, write, key)
                expected_writes.pop(key)
        self.assertFalse(expected_writes, f"dashboard callbacks were not found: {expected_writes}")

    def test_stale_guild_command_cleanup_runs_after_ready(self):
        source = bot_sources()
        setup_hook = source.split("async def setup_hook", 1)[1].split(
            "async def clear_stale_guild_command_copies", 1
        )[0]
        self.assertNotIn("for existing_guild in self.guilds", setup_hook)
        self.assertIn("async def clear_stale_guild_command_copies", source)
        self.assertIn("async def on_ready():\n    await bot.clear_stale_guild_command_copies()", source)

    def test_custom_embed_requires_manage_messages(self):
        source = (ROOT / "spinback" / "commands" / "general.py").read_text(encoding="utf-8")
        embed_command = source.split('name="embed"', 1)[1].split('name="sync"', 1)[0]
        self.assertIn("has_permissions(manage_messages=True, send_messages=True)", embed_command)

    def test_dashboard_server_owner_can_initialize_before_roles_are_configured(self):
        bot_source = (ROOT / "spinback" / "commands" / "access.py").read_text(encoding="utf-8")
        views = (ROOT / "spinback" / "ui" / "views.py").read_text(encoding="utf-8")
        command_access = bot_source.split("def _dashboard_access", 1)[1].split("def dashboard_access", 1)[0]
        view_access = views.split("def authorized", 1)[1].split("async def interaction_check", 1)[0]
        self.assertLess(
            command_access.index("interaction.user.id == interaction.guild.owner_id"),
            command_access.index("config = bot.database.config"),
        )
        self.assertLess(
            view_access.index("member.id == guild.owner_id"),
            view_access.index("config = self.database.config"),
        )

    def test_dashboard_is_simple_and_configure_button_follows_selection(self):
        view = DashboardView(object(), None)
        selectors = [item for item in view.children if isinstance(item, discord.ui.Select)]
        buttons = [item for item in view.children if isinstance(item, discord.ui.Button)]
        self.assertEqual(len(selectors), 1)
        self.assertEqual(
            {item.custom_id for item in buttons},
            {"spinback:dashboard:configure", "spinback:dashboard:home", "spinback:dashboard:close"},
        )
        configure = next(item for item in buttons if item.custom_id == "spinback:dashboard:configure")
        self.assertTrue(configure.disabled)
        self.assertEqual(configure.label, "Choose an area")
        view.selected_module = "ticket"
        view._sync_configure_button()
        self.assertFalse(configure.disabled)
        self.assertEqual(configure.label, "Set up section")
        view.selected_module = "status"
        view._sync_configure_button()
        self.assertTrue(configure.disabled)
        self.assertEqual(configure.label, "View only")
        view.selected_module = "permission"
        view.viewer_id = 200
        view.guild_owner_id = 100
        view._sync_configure_button()
        self.assertTrue(configure.disabled)
        view.viewer_id = 100
        view._sync_configure_button()
        self.assertFalse(configure.disabled)
        setup_source = (ROOT / "spinback" / "ui" / "dashboard_setup.py").read_text(encoding="utf-8")
        for wizard in view.CONFIG_WIZARDS.values():
            self.assertIn(f"class {wizard}(", setup_source)

    def test_dashboard_configuration_uses_native_dropdowns(self):
        source = (ROOT / "spinback" / "ui" / "dashboard_setup.py").read_text(encoding="utf-8")
        self.assertIn("discord.ui.RoleSelect", source)
        self.assertIn("discord.ui.ChannelSelect", source)
        self.assertIn("class TicketSetupWizardView", source)
        self.assertIn("class WelcomeStepOneView", source)
        self.assertIn("class ReportChannelWizardView", source)

    def test_support_panel_uses_the_requested_copy_and_keeps_the_issue_picker(self):
        embeds = (ROOT / "spinback" / "ui" / "embeds.py").read_text(encoding="utf-8")
        views = (ROOT / "spinback" / "ui" / "views.py").read_text(encoding="utf-8")
        panel = embeds.split("def support_panel", 1)[1].split("def inactivity_indicator", 1)[0]
        for marker in (
            "In-game inquiries",
            "Billing",
            "Bounty claims",
            "General",
            "Need a hand? Pick what it's about below and fill in the short form.",
            "Please be patient.",
        ):
            self.assertIn(marker, embeds)
        for detail in (
            "Raids, reports, getting raided, bugs, teleports",
            "Store, VIP, queue skips, ranks, packs, gems",
            "Claim from a bounty raid, with clips",
            "Clans, pubs, linking, appeals, anything else",
        ):
            self.assertIn(detail, embeds)
        self.assertIn("TICKET_PANEL_CATEGORIES", panel)
        self.assertNotIn("inline=True", panel)
        self.assertIn("class TicketTypeSelect", views)
        self.assertIn("What's your ticket about?", views)
        self.assertNotIn('label="How it works"', views)

    def test_ticket_modal_passes_all_required_details_and_region(self):
        source = (ROOT / "spinback" / "ui" / "views.py").read_text(encoding="utf-8")
        region_select = source.split("class RegionSelect", 1)[1].split("class RegionView", 1)[0]
        ticket_select = source.split("class TicketTypeSelect", 1)[1].split("class TicketPanel", 1)[0]
        self.assertIn("DetailsModal(self.service, self.issue, self.label, self.values[0])", region_select)
        self.assertIn("RegionView(self.service, option.value, option.label)", ticket_select)

    def test_refresh_panels_isolates_failures_per_guild(self):
        source = (ROOT / "spinback" / "client.py").read_text(encoding="utf-8")
        loop = source.split("@tasks.loop(seconds=60)", 1)[1].split("@tasks.loop(minutes=5)", 1)[0]
        self.assertIn("await self.refresh_guild_panel(guild)", loop)
        self.assertIn("except Exception:", loop)
        self.assertIn("continuing with other guilds", loop)

    def test_postgres_baseline_includes_closed_ticket_archive_table(self):
        source = (ROOT / "spinback" / "core" / "postgres.py").read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS closed_tickets", source)
        for column in (
            "guild BIGINT",
            "region TEXT",
            "issue TEXT",
            "closed_by BIGINT",
            "reason TEXT",
            "closed_at TEXT",
        ):
            self.assertIn(column, source)

    def test_ticket_controls_require_active_records_and_offer_owner_closure_request(self):
        controls = TicketControls(object())
        buttons = [item for item in controls.children if isinstance(item, discord.ui.Button)]
        self.assertEqual([b.label for b in buttons], ["Claim", "Staff tools", "Get staff", "Close"])
        ids = [b.custom_id for b in buttons]
        self.assertEqual(len(ids), len(set(ids)))
        # Old tickets' buttons keep working until their welcome message refreshes.
        legacy = [
            i.custom_id for i in LegacyTicketControls(object()).children if isinstance(i, discord.ui.Button)
        ]
        self.assertIn("spinback:ticket:request-close", legacy)
        source = (ROOT / "spinback" / "tickets" / "tools.py").read_text(encoding="utf-8")
        self.assertIn("active_ticket_owner(row, interaction.user.id)", source)
        self.assertIn("owner_close_requested", source)
        self.assertIn("ticket_kept_open", (ROOT / "spinback" / "ui" / "views.py").read_text(encoding="utf-8"))

    def test_discord_visibility_matches_the_documented_access(self):
        import spinback.bot as bot_module
        from spinback.commands import guides

        expected = {
            guides.EVERYONE: 0,
            guides.POLL_CREATOR: 0,
            guides.TICKET_PARTICIPANT: 0,
            guides.MANAGE_MESSAGES: 8192,
            guides.STAFF: 8192,
            guides.ADMIN: 32,
            guides.DASHBOARD: 32,
            guides.SERVER_OWNER: 8,
            guides.BOT_OWNER: 8,
        }
        visibility: dict[str, int] = {}

        def visit(prefix: str, node: object) -> None:
            children = tuple(getattr(node, "commands", ()) or ())
            path = f"{prefix} {getattr(node, 'name', '')}".strip()
            if children:
                for child in children:
                    visit(path, child)
                return
            permissions = getattr(node, "default_permissions", None)
            visibility[path] = permissions.value if permissions is not None else 0

        for command in bot_module.bot.tree.get_commands():
            visit("", command)
        self.assertGreater(len(visibility), 40)
        for entry in guides.catalog(bot_module.bot.tree):
            self.assertIn(entry.access, expected, f"{entry.path} uses an unknown access tier")
            self.assertEqual(
                visibility[entry.path],
                expected[entry.access],
                f"{entry.path} should be hidden from members without {entry.access_label}",
            )

    def test_staff_commands_declare_discord_visibility(self):
        tiers = (
            ("manage_messages", ("staff()", "_staff_only()", "has_permissions(manage_messages=True")),
            ("manage_guild", ("admin()", "dashboard_access()", "dashboard")),
            ("administrator", ("server_owner_only()",)),
        )
        files = (
            *BOT_FILES,
            ROOT / "spinback" / "commands" / "general.py",
            ROOT / "spinback" / "community" / "polls.py",
            ROOT / "spinback" / "community" / "giveaways.py",
        )
        gated = 0
        for path in files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) or not node.decorator_list:
                    continue
                command_decorator = next(
                    (
                        item
                        for item in node.decorator_list
                        if _is_command_decorator(item) and _is_slash_command(item)
                    ),
                    None,
                )
                if command_decorator is None:
                    continue
                source = " ".join(ast.unparse(item) for item in node.decorator_list)
                expected = next(
                    (name for name, markers in tiers if any(marker in source for marker in markers)),
                    None,
                )
                if expected is None:
                    continue
                declared = [name for name, _ in tiers if f"default_permissions({name}=True)" in source]
                self.assertIn(
                    expected,
                    declared,
                    f"{path}:{node.name} should declare default_permissions({expected}=True) for Discord visibility",
                )
                gated += 1
        self.assertGreater(gated, 30)

    def test_command_descriptions_avoid_emoji_and_slash_options_keep_hints(self):
        files = (
            *BOT_FILES,
            ROOT / "spinback" / "commands" / "general.py",
            ROOT / "spinback" / "community" / "polls.py",
            ROOT / "spinback" / "community" / "giveaways.py",
        )
        checked = 0
        for path in files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for decorator in node.decorator_list:
                    if not _is_command_decorator(decorator):
                        continue
                    keywords = {keyword.arg: keyword.value for keyword in decorator.keywords if keyword.arg}
                    help_text = keywords.get("description") or keywords.get("help")
                    self.assertIsInstance(
                        help_text, ast.Constant, f"{path}:{node.name} needs a visible command description"
                    )
                    self.assertFalse(
                        _contains_emoji(help_text.value),
                        f"{path}:{node.name} description should be plain words, without emoji",
                    )
                    checked += 1
                    if _is_slash_command(decorator):
                        described = _described_options(node)
                        for parameter in node.args.args[1:]:
                            self.assertIn(
                                parameter.arg,
                                described,
                                f"{path}:{node.name} needs a description for every slash option",
                            )
        self.assertGreater(checked, 60)

    def test_every_slash_command_documents_its_options(self):
        files = (
            *BOT_FILES,
            ROOT / "spinback" / "commands" / "general.py",
            ROOT / "spinback" / "community" / "polls.py",
            ROOT / "spinback" / "community" / "giveaways.py",
        )
        checked = 0
        for path in files:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                for decorator in node.decorator_list:
                    if not _is_command_decorator(decorator) or not _is_slash_command(decorator):
                        continue
                    keywords = {keyword.arg: keyword.value for keyword in decorator.keywords if keyword.arg}
                    self.assertIn("description", keywords, f"{path}:{node.name} needs a slash description")
                    described = _described_options(node)
                    parameters = {argument.arg for argument in node.args.args[1:]}
                    self.assertTrue(
                        parameters <= described,
                        f"{path}:{node.name} needs descriptions for every slash option",
                    )
                    checked += 1
        self.assertGreater(checked, 40)

    def test_help_lists_every_section_and_command_from_the_live_tree(self):
        from spinback.bot import bot as runtime_bot
        from spinback.commands.guides import ACCESS_LABELS, SECTIONS, catalog, render_guide

        entries = catalog(runtime_bot.tree)
        fields = render_guide(entries, list(ACCESS_LABELS), max_total=20000)
        rendered = "\n".join(value for _, value in fields)
        titles = {title for title, _ in SECTIONS}
        self.assertEqual(len(titles), len(SECTIONS))
        for title in titles:
            self.assertTrue(any(title in name for name, _ in fields), title)
        for command in (
            "/help",
            "/report",
            "/dashboard",
            "/info server",
            "/setup tickets",
            "/setup welcomer",
            "/ticket transfer",
            "/ticket close",
            "/ticket priority",
            "/ticket stats",
            "/giveaway config",
            "/giveaway end",
            "/anti-links",
            "/embed-edit",
            "/sync",
        ):
            self.assertIn(command, rendered)
        for command in ("/info user", "/info bot", "/avatar", "/slowmode", "/modstats"):
            self.assertIn(command, rendered)

    def test_help_never_advertises_removed_commands_or_stale_options(self):
        from spinback.bot import bot as runtime_bot
        from spinback.commands.guides import ACCESS_LABELS, catalog, render_guide

        rendered = "\n".join(
            value for _, value in render_guide(catalog(runtime_bot.tree), list(ACCESS_LABELS), max_total=6000)
        )
        for stale in ("`/staff`", "whitelist domains", "bypass roles", "allowed link roles", "/setup staff"):
            self.assertNotIn(stale, rendered)
        self.assertIn("/anti-links", rendered)

    def test_anti_links_ignores_sentence_periods_and_numeric_versions(self):
        for sentence in (
            "Hello there. How are you?",
            "Yes. Thanks",
            "Version 1.2 is out",
        ):
            self.assertEqual(detected_external_links(sentence), [], sentence)
        self.assertTrue(detected_external_links("Visit example . com"))
        self.assertTrue(detected_external_links("Visit https : / / example . com"))
        invite_links = detected_external_links("Join discord . gg / example")
        self.assertEqual(len(invite_links), 1)
        self.assertIn("discord.gg", invite_links[0].casefold())

    def test_anti_link_partial_updates_preserve_omitted_settings(self):
        self.assertEqual(
            anti_link_config_updates(enabled=False),
            {"anti_links_enabled": 0},
        )
        self.assertEqual(
            anti_link_config_updates(action="delete_log"),
            {"anti_links_action": "delete_log"},
        )
        self.assertEqual(
            anti_link_config_updates(clear_log_channel=True),
            {"anti_links_log_channel": None},
        )
        with self.assertRaises(ValueError):
            anti_link_config_updates(action="invalid")

    def test_anti_links_source_checks(self):
        self.assertTrue(detected_external_links("visit https://example.com or discord.gg/example"))
        self.assertEqual(detected_external_links("example.com is okay", ("example.com",)), [])
        for path in sorted((ROOT / "spinback").rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source, filename=str(path))
            self.assertNotIn("[more lines in file", source.lower(), str(path))
            self.assertNotIn("todo: implement", source.lower(), str(path))
            self.assertIsNotNone(tree)


if __name__ == "__main__":
    unittest.main()


def _json_smoke(value):
    return json.loads(value)
