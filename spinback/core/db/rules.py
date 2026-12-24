"""Rules and branding: rule texts, the rules panel, reaction emojis and the server logo."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from spinback.core.utils import utcnow


class RulesMixin:
    """Database methods for rules. Mixed into `Database`, which provides `connect()`."""

    def rule_row(self, guild_id: int, section: str) -> sqlite3.Row | None:
        """One stored rule section, or None when the guild still uses the starter text."""
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM guild_rules WHERE guild_id=? AND section=?",
                (guild_id, str(section).strip().lower()),
            ).fetchone()

    def rule_text(self, guild_id: int, section: str) -> str | None:
        """Stored rule text for one section (None means the built-in default applies)."""
        row = self.rule_row(guild_id, section)
        return str(row["body"]) if row else None

    def rules_texts(self, guild_id: int) -> dict[str, str]:
        """Every stored rule section for one guild."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT section, body FROM guild_rules WHERE guild_id=?", (guild_id,)
            ).fetchall()
        return {str(row["section"]): str(row["body"]) for row in rows}

    def set_rule_text(
        self, guild_id: int, section: str, body: str, actor_id: int = 0, when: str | None = None
    ) -> None:
        """Replace one rule section, keeping the audit trail of who last changed it."""
        text = (body or "").strip()
        if not text:
            raise ValueError("Rule text cannot be empty.")
        with self.connect() as db:
            db.execute(
                "INSERT INTO guild_rules(guild_id, section, body, updated_at, updated_by) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(guild_id, section) DO UPDATE SET body=excluded.body, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                (
                    guild_id,
                    str(section).strip().lower(),
                    text[:4000],
                    (when or utcnow().isoformat()),
                    int(actor_id or 0),
                ),
            )

    def forget_rule_text(self, guild_id: int, section: str) -> None:
        """The built-in text shows again."""
        with self.connect() as db:
            db.execute(
                "DELETE FROM guild_rules WHERE guild_id=? AND section=?",
                (guild_id, str(section).strip().lower()),
            )

    def replace_rule_text_once(self, guild_id: int, section: str, update: str) -> bool:
        """Forget a server's own text for one section, so the newly written built-in text shows instead.

        Runs once per server for each update id: rules staff write afterwards stay. The old text is kept
        in the audit log. Returns True when there was one.
        """
        action = f"rules_update:{update}"
        key = str(section).strip().lower()
        with self.connect() as db:
            if db.execute(
                "SELECT 1 FROM audit_log WHERE guild_id=? AND action=? LIMIT 1", (guild_id, action)
            ).fetchone():
                return False
            row = db.execute(
                "SELECT body FROM guild_rules WHERE guild_id=? AND section=?", (guild_id, key)
            ).fetchone()
            old = str(row["body"]) if row else None
            db.execute(
                "INSERT INTO audit_log(guild_id, actor_id, action, metadata, created_at) VALUES (?, ?, ?, ?, ?)",
                (guild_id, 0, action, json.dumps({"section": key, "old": old}), utcnow().isoformat()),
            )
            db.execute("DELETE FROM guild_rules WHERE guild_id=? AND section=?", (guild_id, key))
        return old is not None

    def set_guild_logo(
        self, guild_id: int, data: bytes, filename: str, content_type: str, updated_by: int | None = None
    ) -> None:
        """Store one server's uploaded logo so every panel keeps using it after a restart."""
        if not data:
            raise ValueError("Logo data cannot be empty.")
        with self.connect() as db:
            db.execute(
                "INSERT INTO guild_brand(guild_id, logo, filename, content_type, size, updated_at, updated_by) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(guild_id) DO UPDATE SET logo=excluded.logo, filename=excluded.filename, "
                "content_type=excluded.content_type, size=excluded.size, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                (
                    int(guild_id),
                    sqlite3.Binary(data),
                    str(filename),
                    str(content_type),
                    len(data),
                    utcnow().isoformat(),
                    int(updated_by or 0),
                ),
            )

    def guild_logo(self, guild_id: int) -> sqlite3.Row | None:
        """One server's stored logo row, or None when it still uses the bundled mark."""
        if not guild_id:
            return None
        with self.connect() as db:
            return db.execute(
                "SELECT guild_id, logo, filename, content_type, size, updated_at, updated_by FROM guild_brand WHERE guild_id=?",
                (int(guild_id),),
            ).fetchone()

    def clear_guild_logo(self, guild_id: int) -> bool:
        """Forget one server's uploaded logo; the bundled SpinBack mark takes over again."""
        if not guild_id:
            return False
        with self.connect() as db:
            return bool(db.execute("DELETE FROM guild_brand WHERE guild_id=?", (int(guild_id),)).rowcount)

    def rules_emojis(self, guild_id: int) -> dict[str, str]:
        """Emoji overrides for the rules panel: {"discord": ..., "game": ..., "emblem": ...}."""
        config = self.config(guild_id) if guild_id else None
        raw = config["rules_emojis"] if config and "rules_emojis" in config.keys() else None
        if not raw:
            return {}
        try:
            stored = json.loads(raw)
        except (TypeError, ValueError):
            return {}
        if not isinstance(stored, dict):
            return {}
        return {str(key): str(value) for key, value in stored.items() if value}

    def set_rules_emojis(self, guild_id: int, **values: Any) -> dict[str, str]:
        """Merge emoji overrides into one guild's config; an empty value clears that override."""
        merged = self.rules_emojis(guild_id)
        for key, value in values.items():
            text = (value or "").strip()
            if text:
                merged[str(key)] = text[:120]
            else:
                merged.pop(str(key), None)
        self.upsert_config(guild_id, rules_emojis=json.dumps(merged, sort_keys=True))
        return merged
