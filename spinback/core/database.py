"""The SQLite database: schema and migrations, tickets, configs, polls, giveaways, audit records and backups."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from spinback.core.db.ai import AIMixin
from spinback.core.db.constants import (
    ADMIN_ROLE_FIELDS,
    MODERATION_ACTIONS,
    NOTE_ACTION,
    PERMISSION_ROLE_FIELDS,
)
from spinback.core.db.giveaways import GiveawaysMixin
from spinback.core.db.polls import PollsMixin
from spinback.core.db.rules import RulesMixin
from spinback.core.db.staff_roles import StaffRolesMixin
from spinback.core.db.suggestions import SuggestionsMixin
from spinback.core.db.tickets import TicketsMixin
from spinback.core.db.wipes import WipesMixin
from spinback.core.utils import DEFAULT_PRIORITY, utcnow

SCHEMA_VERSION = 28

__all__ = [
    "SCHEMA_VERSION",
    "Database",
    "PERMISSION_ROLE_FIELDS",
    "ADMIN_ROLE_FIELDS",
    "NOTE_ACTION",
    "MODERATION_ACTIONS",
]


class Database(
    TicketsMixin,
    StaffRolesMixin,
    AIMixin,
    PollsMixin,
    GiveawaysMixin,
    WipesMixin,
    RulesMixin,
    SuggestionsMixin,
):
    """Schema, migrations, config and backups live here; each topic's queries live in spinback/core/db/."""

    PERMISSION_ROLE_FIELDS = PERMISSION_ROLE_FIELDS
    ADMIN_ROLE_FIELDS = ADMIN_ROLE_FIELDS

    def __init__(self, path: Path) -> None:
        self.path = path

    def connect(self) -> sqlite3.Connection:
        """Open a configured SQLite connection with WAL and bounded lock waits."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=10, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA busy_timeout=10000")
        return connection

    def migrate(self):
        with self.connect() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS guild_config (guild_id INTEGER PRIMARY KEY, panel_channel INTEGER, panel_message INTEGER, panel_fingerprint TEXT, logs_channel INTEGER, report_channel INTEGER, ticket_category INTEGER, inactivity_hours INTEGER NOT NULL DEFAULT 24, welcome_channel INTEGER, verify_channel INTEGER, link_channel INTEGER, bot_commands_channel INTEGER, shop_channel INTEGER, verify_panel_channel INTEGER, verify_panel_message INTEGER, verify_role INTEGER, staff_role_1 INTEGER, staff_role_2 INTEGER, staff_role_3 INTEGER, staff_role_4 INTEGER, staff_role_5 INTEGER, staff_role_6 INTEGER, staff_role_7 INTEGER, staff_role_8 INTEGER, staff_role_9 INTEGER, staff_role_10 INTEGER, urgent_at TEXT, urgent_by INTEGER, owner_role INTEGER, moderator_role INTEGER, admin_role INTEGER, co_owner_role INTEGER, head_admin_role INTEGER, anti_links_enabled INTEGER NOT NULL DEFAULT 0, anti_links_log_channel INTEGER, anti_links_action TEXT NOT NULL DEFAULT 'delete_warn', anti_links_whitelist_domains TEXT NOT NULL DEFAULT '[]', anti_links_bypass_roles TEXT NOT NULL DEFAULT '[]', anti_links_allowed_roles TEXT NOT NULL DEFAULT '[]')"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS guild_brand (guild_id INTEGER PRIMARY KEY, logo BLOB NOT NULL, filename TEXT NOT NULL, content_type TEXT NOT NULL, size INTEGER NOT NULL, updated_at TEXT NOT NULL, updated_by INTEGER)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS tickets (ticket_id TEXT PRIMARY KEY, guild_id INTEGER NOT NULL, channel_id INTEGER UNIQUE NOT NULL, owner_id INTEGER NOT NULL, issue TEXT NOT NULL, region TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open', claimed_by INTEGER, close_requested_by INTEGER, opened_at TEXT NOT NULL, last_activity_at TEXT NOT NULL, inactivity_notice_at TEXT, owner_left INTEGER NOT NULL DEFAULT 0, auto_close_at TEXT, auto_close_reason TEXT, closed_at TEXT, closed_by INTEGER, close_reason TEXT, transcript_filename TEXT, urgent_at TEXT, urgent_by INTEGER)"""
            )
            existing = {r[1] for r in db.execute("PRAGMA table_info(guild_config)")}
            if "panel_fingerprint" not in existing:
                db.execute("ALTER TABLE guild_config ADD COLUMN panel_fingerprint TEXT")
            cols = {
                **{
                    n: "INTEGER"
                    for n in (
                        "report_channel",
                        "verify_panel_channel",
                        "verify_panel_message",
                        "verify_role",
                        *[f"staff_role_{x}" for x in range(1, 11)],
                        "urgent_by",
                        "owner_role",
                        "moderator_role",
                        "admin_role",
                        "co_owner_role",
                        "head_admin_role",
                        "anti_links_enabled",
                        "anti_links_log_channel",
                        "wipe_channel",
                        "wipe_ping_role",
                        "wipe_announce_enabled",
                        "suggestion_channel",
                        "rules_channel",
                        "rules_message",
                    )
                },
                "urgent_at": "TEXT",
                "rules_emojis": "TEXT",
                "anti_links_action": "TEXT NOT NULL DEFAULT 'delete_warn'",
                "anti_links_whitelist_domains": "TEXT NOT NULL DEFAULT '[]'",
                "anti_links_bypass_roles": "TEXT NOT NULL DEFAULT '[]'",
                "anti_links_allowed_roles": "TEXT NOT NULL DEFAULT '[]'",
                "anti_links_timeout_minutes": "INTEGER NOT NULL DEFAULT 0",
            }
            for n, d in cols.items():
                if n not in existing:
                    db.execute(f"ALTER TABLE guild_config ADD COLUMN {n} {d}")
            db.execute(
                """CREATE TABLE IF NOT EXISTS wipes (wipe_id TEXT PRIMARY KEY, guild_id INTEGER NOT NULL, region TEXT NOT NULL, title TEXT NOT NULL, scheduled_at TEXT NOT NULL, created_by INTEGER, created_at TEXT NOT NULL, announced_at TEXT, message_id INTEGER, channel_id INTEGER, status TEXT NOT NULL DEFAULT 'scheduled')"""
            )
            db.execute("CREATE INDEX IF NOT EXISTS idx_wipes_guild ON wipes(guild_id, scheduled_at)")
            db.execute(
                """CREATE TABLE IF NOT EXISTS suggestions (suggestion_id TEXT PRIMARY KEY, guild_id INTEGER NOT NULL, channel_id INTEGER, message_id INTEGER, author_id INTEGER NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'open')"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_suggestions_guild ON suggestions(guild_id, created_at)"
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS suggestion_votes (suggestion_id TEXT NOT NULL, user_id INTEGER NOT NULL, value INTEGER NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (suggestion_id, user_id))"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS guild_rules (guild_id INTEGER NOT NULL, section TEXT NOT NULL, body TEXT NOT NULL, updated_at TEXT NOT NULL, updated_by INTEGER NOT NULL DEFAULT 0, PRIMARY KEY (guild_id, section))"""
            )
            existing = {r[1] for r in db.execute("PRAGMA table_info(suggestions)")}
            for n, d in {
                "answer": "TEXT NOT NULL DEFAULT ''",
                "answered_by": "INTEGER",
                "look": "TEXT NOT NULL DEFAULT ''",
            }.items():
                if n not in existing:
                    db.execute(f"ALTER TABLE suggestions ADD COLUMN {n} {d}")
            existing = {r[1] for r in db.execute("PRAGMA table_info(tickets)")}
            for n, d in {
                "claimed_by": "INTEGER",
                "close_requested_by": "INTEGER",
                "inactivity_notice_at": "TEXT",
                "owner_left": "INTEGER NOT NULL DEFAULT 0",
                "auto_close_at": "TEXT",
                "auto_close_reason": "TEXT",
                "closed_at": "TEXT",
                "closed_by": "INTEGER",
                "close_reason": "TEXT",
                "transcript_filename": "TEXT",
                "urgent_at": "TEXT",
                "urgent_by": "INTEGER",
                "details": "TEXT",
                "priority": f"TEXT NOT NULL DEFAULT '{DEFAULT_PRIORITY}'",
            }.items():
                if n not in existing:
                    db.execute(f"ALTER TABLE tickets ADD COLUMN {n} {d}")
            # Create audit_log before any index that references it.
            db.execute(
                """CREATE TABLE IF NOT EXISTS audit_log (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, ticket_id TEXT, actor_id INTEGER NOT NULL, action TEXT NOT NULL, metadata TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL)"""
            )
            db.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS only_one_open_ticket ON tickets(guild_id, owner_id) WHERE status IN ('open','close_requested')"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_tickets_guild_status_activity ON tickets(guild_id, status, last_activity_at)"
            )
            db.execute("CREATE INDEX IF NOT EXISTS idx_tickets_channel_status ON tickets(channel_id, status)")
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_tickets_owner_status ON tickets(guild_id, owner_id, status)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_config_panel ON guild_config(panel_channel, panel_message)"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_audit_guild_created ON audit_log(guild_id, created_at)"
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS closed_tickets (id INTEGER PRIMARY KEY AUTOINCREMENT, guild INTEGER NOT NULL, region TEXT NOT NULL, issue TEXT NOT NULL, closed_by INTEGER NOT NULL, reason TEXT NOT NULL, closed_at TEXT NOT NULL)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS ticket_feedback (ticket_id TEXT PRIMARY KEY, guild_id INTEGER NOT NULL, owner_id INTEGER NOT NULL, score INTEGER NOT NULL, created_at TEXT NOT NULL)"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_feedback_guild_created ON ticket_feedback(guild_id, created_at)"
            )
            db.execute("""
                CREATE TABLE IF NOT EXISTS poll_settings (
                    guild_id INTEGER PRIMARY KEY,
                    channel_id INTEGER,
                    default_duration_hours INTEGER NOT NULL DEFAULT 24
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS polls (
                    poll_id TEXT PRIMARY KEY,
                    guild_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    message_id INTEGER,
                    creator_id INTEGER NOT NULL,
                    question TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    options_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL,
                    ends_at TEXT NOT NULL,
                    ended_at TEXT
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS poll_votes (
                    poll_id TEXT NOT NULL REFERENCES polls(poll_id) ON DELETE CASCADE,
                    voter_id INTEGER NOT NULL,
                    option_index INTEGER NOT NULL,
                    voted_at TEXT NOT NULL,
                    PRIMARY KEY (poll_id, voter_id)
                )
            """)
            poll_columns = {row[1] for row in db.execute("PRAGMA table_info(polls)")}
            if "description" not in poll_columns:
                db.execute("ALTER TABLE polls ADD COLUMN description TEXT NOT NULL DEFAULT ''")
            db.execute("""
                CREATE TABLE IF NOT EXISTS giveaways (
                    giveaway_id TEXT PRIMARY KEY,
                    guild_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    message_id INTEGER,
                    creator_id INTEGER NOT NULL,
                    reward_type TEXT NOT NULL,
                    ping_role_id INTEGER,
                    winner_count INTEGER NOT NULL DEFAULT 1 CHECK (winner_count BETWEEN 1 AND 50),
                    status TEXT NOT NULL DEFAULT 'open',
                    created_at TEXT NOT NULL,
                    ends_at TEXT NOT NULL,
                    ended_at TEXT,
                    winners_json TEXT NOT NULL DEFAULT '[]'
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS giveaway_entries (
                    giveaway_id TEXT NOT NULL REFERENCES giveaways(giveaway_id) ON DELETE CASCADE,
                    user_id INTEGER NOT NULL,
                    entered_at TEXT NOT NULL,
                    PRIMARY KEY (giveaway_id, user_id)
                )
            """)
            existing = {row[1] for row in db.execute("PRAGMA table_info(giveaways)")}
            for n, d in {
                "look": "TEXT NOT NULL DEFAULT ''",
                "passed_json": "TEXT NOT NULL DEFAULT '[]'",
            }.items():
                if n not in existing:
                    db.execute(f"ALTER TABLE giveaways ADD COLUMN {n} {d}")
            db.execute("CREATE INDEX IF NOT EXISTS idx_giveaways_guild_status ON giveaways(guild_id, status)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_giveaways_due ON giveaways(status, ends_at)")
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_giveaway_entries_user ON giveaway_entries(giveaway_id, user_id)"
            )
            db.execute("CREATE INDEX IF NOT EXISTS idx_polls_guild_status ON polls(guild_id, status)")
            db.execute("CREATE INDEX IF NOT EXISTS idx_polls_due ON polls(status, ends_at)")
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_poll_votes_poll_option ON poll_votes(poll_id, option_index)"
            )
            db.execute(
                "UPDATE guild_config SET anti_links_enabled=COALESCE(anti_links_enabled,0), anti_links_action=COALESCE(NULLIF(anti_links_action,''),'delete_warn'), anti_links_whitelist_domains=COALESCE(NULLIF(anti_links_whitelist_domains,''),'[]'), anti_links_bypass_roles=COALESCE(NULLIF(anti_links_bypass_roles,''),'[]'), anti_links_allowed_roles=COALESCE(NULLIF(anti_links_allowed_roles,''),'[]')"
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS ai_settings (guild_id INTEGER PRIMARY KEY, enabled INTEGER NOT NULL DEFAULT 1, knowledge TEXT NOT NULL DEFAULT '', updated_at TEXT, updated_by INTEGER)"""
            )
            ai_columns = {row[1] for row in db.execute("PRAGMA table_info(ai_settings)")}
            if "log_channel" not in ai_columns:
                db.execute("ALTER TABLE ai_settings ADD COLUMN log_channel INTEGER")
            db.execute(
                """CREATE TABLE IF NOT EXISTS ai_strikes (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, count INTEGER NOT NULL DEFAULT 0, last_at TEXT NOT NULL, PRIMARY KEY (guild_id, user_id))"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS ticket_ai (ticket_id TEXT PRIMARY KEY, replies INTEGER NOT NULL DEFAULT 0, paused INTEGER NOT NULL DEFAULT 0, handed_off_at TEXT)"""
            )
            db.execute(
                """CREATE TABLE IF NOT EXISTS panel_saves (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, command TEXT NOT NULL, picks TEXT NOT NULL DEFAULT '{}', saved_at TEXT NOT NULL, PRIMARY KEY (guild_id, user_id, command))"""
            )
            db.execute(
                "INSERT OR IGNORE INTO schema_migrations VALUES (?,?)", (SCHEMA_VERSION, utcnow().isoformat())
            )

    def backup(self, destination: Path) -> Path:
        """Create a consistent SQLite backup without altering the live database."""
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        source = self.connect()
        try:
            target = sqlite3.connect(destination)
            try:
                source.backup(target)
            finally:
                target.close()
        finally:
            source.close()
        return destination

    def schema_check(self) -> dict[str, object]:
        return self.startup_check()

    def startup_check(self) -> dict[str, object]:
        with self.connect() as db:
            required = {
                "guild_config",
                "guild_brand",
                "tickets",
                "audit_log",
                "closed_tickets",
                "ticket_feedback",
                "poll_settings",
                "polls",
                "poll_votes",
                "giveaways",
                "giveaway_entries",
                "schema_migrations",
            }
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            missing = sorted(required - tables)
            integrity = db.execute("PRAGMA integrity_check").fetchone()[0]
            version = db.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0]
            return {
                "ok": not missing and integrity == "ok" and version == SCHEMA_VERSION,
                "missing": missing,
                "integrity": integrity,
                "schema_version": version,
                "expected_version": SCHEMA_VERSION,
            }

    def panel_picks(self, guild_id: int, user_id: int, command: str) -> dict[str, Any]:
        """The picks someone saved on a command's panel, or {} when they saved none."""
        with self.connect() as db:
            row = db.execute(
                "SELECT picks FROM panel_saves WHERE guild_id=? AND user_id=? AND command=?",
                (guild_id, user_id, command),
            ).fetchone()
        if not row:
            return {}
        try:
            picks = json.loads(row["picks"])
        except (TypeError, ValueError):
            return {}
        return picks if isinstance(picks, dict) else {}

    def save_panel_picks(self, guild_id: int, user_id: int, command: str, picks: dict[str, Any]) -> None:
        """Remember someone's picks on a command's panel; an empty dict forgets them."""
        with self.connect() as db:
            if not picks:
                db.execute(
                    "DELETE FROM panel_saves WHERE guild_id=? AND user_id=? AND command=?",
                    (guild_id, user_id, command),
                )
                return
            db.execute(
                "INSERT INTO panel_saves (guild_id, user_id, command, picks, saved_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(guild_id, user_id, command) DO UPDATE SET picks=excluded.picks, saved_at=excluded.saved_at",
                (guild_id, user_id, command, json.dumps(picks)[:8000], utcnow().isoformat()),
            )

    def config(self, guild_id: int) -> sqlite3.Row | None:
        """Fetch one guild's persisted configuration, if it has been initialized."""
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM guild_config WHERE guild_id=?",
                (guild_id,),
            ).fetchone()

    def upsert_config(self, guild_id: int, **values: Any) -> None:
        """Create/update one guild's config atomically, rejecting unknown columns."""
        allowed_fields = {
            "panel_channel",
            "panel_message",
            "panel_fingerprint",
            "logs_channel",
            "report_channel",
            "ticket_category",
            "inactivity_hours",
            "welcome_channel",
            "verify_channel",
            "link_channel",
            "bot_commands_channel",
            "shop_channel",
            "verify_panel_channel",
            "verify_panel_message",
            "verify_role",
            "staff_role_1",
            "staff_role_2",
            "staff_role_3",
            "staff_role_4",
            "staff_role_5",
            "staff_role_6",
            "staff_role_7",
            "staff_role_8",
            "staff_role_9",
            "staff_role_10",
            "wipe_announce_enabled",
            "wipe_channel",
            "wipe_ping_role",
            "suggestion_channel",
            "rules_channel",
            "rules_message",
            "rules_emojis",
            "owner_role",
            "moderator_role",
            "admin_role",
            "co_owner_role",
            "head_admin_role",
            "anti_links_enabled",
            "anti_links_log_channel",
            "anti_links_action",
            "anti_links_whitelist_domains",
            "anti_links_bypass_roles",
            "anti_links_allowed_roles",
            "anti_links_timeout_minutes",
        }
        unknown_fields = set(values) - allowed_fields
        if unknown_fields:
            raise ValueError(f"unknown config field: {unknown_fields}")

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "INSERT INTO guild_config(guild_id) VALUES(?) ON CONFLICT DO NOTHING",
                    (guild_id,),
                )
                for field, value in values.items():
                    db.execute(
                        f"UPDATE guild_config SET {field}=? WHERE guild_id=?",
                        (value, guild_id),
                    )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise
