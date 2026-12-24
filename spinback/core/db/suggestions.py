"""Suggestions: posted suggestions and their votes."""

from __future__ import annotations

import sqlite3
from datetime import timedelta

from spinback.core.utils import utcnow


class SuggestionsMixin:
    """Database methods for suggestions. Mixed into `Database`, which provides `connect()`."""

    def published_suggestions_all(self) -> list[sqlite3.Row]:
        """Every published suggestion across guilds, for persistent vote buttons."""
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM suggestions WHERE message_id IS NOT NULL ORDER BY created_at ASC"
            ).fetchall()

    def create_suggestion(
        self, *, suggestion_id: str, guild_id: int, author_id: int, body: str, created_at: str
    ) -> None:
        """Store a member's suggestion before it is published."""
        with self.connect() as db:
            db.execute(
                "INSERT INTO suggestions(suggestion_id, guild_id, author_id, body, created_at) VALUES (?, ?, ?, ?, ?)",
                (suggestion_id, guild_id, author_id, body.strip(), created_at),
            )

    def update_suggestion(self, suggestion_id: str, **changes: object) -> None:
        """Change a suggestion: where it is, what staff answered, or how it looked when it was drawn last."""
        wrong = set(changes) - {"channel_id", "message_id", "status", "answer", "answered_by", "look"}
        if wrong:
            raise ValueError(f"unknown suggestion field: {', '.join(sorted(wrong))}")
        with self.connect() as db:
            db.execute(
                f"UPDATE suggestions SET {', '.join(f'{name}=?' for name in changes)} WHERE suggestion_id=?",
                (*changes.values(), suggestion_id),
            )

    def forget_suggestion(self, suggestion_id: str) -> None:
        """Delete a suggestion and its votes."""
        with self.connect() as db:
            db.execute("DELETE FROM suggestion_votes WHERE suggestion_id=?", (suggestion_id,))
            db.execute("DELETE FROM suggestions WHERE suggestion_id=?", (suggestion_id,))

    def suggestions_since(self, guild_id: int, author_id: int, when: str) -> int:
        """How many suggestions a member sent since then."""
        with self.connect() as db:
            return db.execute(
                "SELECT COUNT(*) FROM suggestions WHERE guild_id=? AND author_id=? AND created_at>=?",
                (guild_id, author_id, when),
            ).fetchone()[0]

    def suggestions_to_draw(self, days: int, limit: int = 100) -> list[sqlite3.Row]:
        """The newest published suggestions, of every server, that still follow a new look."""
        since = (utcnow() - timedelta(days=days)).isoformat()
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM suggestions WHERE message_id IS NOT NULL AND created_at>=? "
                "ORDER BY created_at DESC LIMIT ?",
                (since, limit),
            ).fetchall()

    def suggestion(self, guild_id: int, suggestion_id: str) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM suggestions WHERE guild_id=? AND suggestion_id=?",
                (guild_id, (suggestion_id or "").strip().upper()),
            ).fetchone()

    def guild_suggestions(self, guild_id: int, limit: int = 25) -> list[sqlite3.Row]:
        """The newest published suggestions of a server, newest first."""
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM suggestions WHERE guild_id=? AND message_id IS NOT NULL "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (guild_id, limit),
            ).fetchall()

    def record_suggestion_vote(self, suggestion_id: str, user_id: int, value: int, when: str) -> int:
        """Add, replace, or remove one member's vote and return what is stored now (0 = none)."""
        if value not in (1, -1):
            raise ValueError("A vote is either 1 or -1.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                existing = db.execute(
                    "SELECT value FROM suggestion_votes WHERE suggestion_id=? AND user_id=?",
                    (suggestion_id, user_id),
                ).fetchone()
                if existing and int(existing["value"]) == value:
                    db.execute(
                        "DELETE FROM suggestion_votes WHERE suggestion_id=? AND user_id=?",
                        (suggestion_id, user_id),
                    )
                    stored = 0
                else:
                    db.execute(
                        "INSERT INTO suggestion_votes(suggestion_id, user_id, value, created_at) VALUES (?, ?, ?, ?) "
                        "ON CONFLICT(suggestion_id, user_id) DO UPDATE SET value=excluded.value, created_at=excluded.created_at",
                        (suggestion_id, user_id, value, when),
                    )
                    stored = value
                db.execute("COMMIT")
                return stored
            except Exception:
                db.execute("ROLLBACK")
                raise

    def suggestion_votes(self, suggestion_id: str) -> dict[str, int]:
        """Total up and down votes for one suggestion."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT value, COUNT(*) AS total FROM suggestion_votes WHERE suggestion_id=? GROUP BY value",
                (suggestion_id,),
            ).fetchall()
        counts = {"up": 0, "down": 0}
        for row in rows:
            if int(row["value"]) > 0:
                counts["up"] = int(row["total"])
            else:
                counts["down"] = int(row["total"])
        return counts

    def suggestion_votes_many(self, suggestion_ids: list[str]) -> dict[str, dict[str, int]]:
        """Vote totals for several suggestions at once, for one listing pass."""
        totals: dict[str, dict[str, int]] = {
            suggestion_id: {"up": 0, "down": 0} for suggestion_id in suggestion_ids
        }
        if not totals:
            return totals
        marks = ",".join("?" for _ in totals)
        with self.connect() as db:
            rows = db.execute(
                f"SELECT suggestion_id, value, COUNT(*) AS total FROM suggestion_votes "
                f"WHERE suggestion_id IN ({marks}) GROUP BY suggestion_id, value",
                tuple(totals),
            ).fetchall()
        for row in rows:
            bucket = totals[row["suggestion_id"]]
            if int(row["value"]) > 0:
                bucket["up"] = int(row["total"])
            else:
                bucket["down"] = int(row["total"])
        return totals
