"""Giveaways: creating, entering and drawing winners."""

from __future__ import annotations

import json
import secrets
import sqlite3
from typing import Any

from spinback.core.utils import safe_json_list


class GiveawaysMixin:
    """Database methods for giveaways. Mixed into `Database`, which provides `connect()`."""

    def create_giveaway(
        self,
        *,
        giveaway_id: str,
        guild_id: int,
        channel_id: int,
        creator_id: int,
        reward_type: str,
        ping_role_id: int | None,
        winner_count: int,
        created_at: str,
        ends_at: str,
    ) -> None:
        """Persist a giveaway and its audit event before publishing the entry panel."""
        if not 1 <= int(winner_count) <= 50:
            raise ValueError("Giveaways must have between 1 and 50 winners.")
        reward_type = reward_type.strip()
        if not reward_type or len(reward_type) > 200:
            raise ValueError("Reward type must contain 1–200 characters.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "INSERT INTO giveaways "
                    "(giveaway_id, guild_id, channel_id, creator_id, reward_type, ping_role_id, winner_count, created_at, ends_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        giveaway_id,
                        guild_id,
                        channel_id,
                        creator_id,
                        reward_type,
                        ping_role_id,
                        int(winner_count),
                        created_at,
                        ends_at,
                    ),
                )
                db.execute(
                    "INSERT INTO audit_log(guild_id, actor_id, action, metadata, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        guild_id,
                        creator_id,
                        "giveaway_created",
                        json.dumps({"giveaway_id": giveaway_id, "winner_count": int(winner_count)}),
                        created_at,
                    ),
                )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    def discard_unpublished_giveaway(self, giveaway_id: str) -> bool:
        """Remove a draft if no public giveaway message was successfully linked."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT message_id FROM giveaways WHERE giveaway_id=? AND status='open'",
                    (giveaway_id,),
                ).fetchone()
                if not row or row["message_id"] is not None:
                    db.execute("COMMIT")
                    return False
                db.execute("DELETE FROM giveaways WHERE giveaway_id=?", (giveaway_id,))
                db.execute("COMMIT")
                return True
            except Exception:
                db.execute("ROLLBACK")
                raise

    def set_giveaway_message_id(self, giveaway_id: str, message_id: int) -> bool:
        with self.connect() as db:
            changed = db.execute(
                "UPDATE giveaways SET message_id=? WHERE giveaway_id=? AND status='open'",
                (message_id, giveaway_id),
            ).rowcount
        return bool(changed)

    def giveaway_for_guild(self, guild_id: int, giveaway_id: str) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM giveaways WHERE guild_id=? AND giveaway_id=?",
                (guild_id, giveaway_id),
            ).fetchone()

    def open_giveaways_all(self) -> list[sqlite3.Row]:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM giveaways WHERE status='open' AND message_id IS NOT NULL"
            ).fetchall()

    def active_giveaways(self, guild_id: int, limit: int = 25) -> list[sqlite3.Row]:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM giveaways WHERE guild_id=? AND status='open' ORDER BY created_at DESC LIMIT ?",
                (guild_id, max(1, min(int(limit), 25))),
            ).fetchall()

    def giveaways_due(self, now: str) -> list[sqlite3.Row]:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM giveaways WHERE status='open' AND ends_at<=? ORDER BY ends_at",
                (now,),
            ).fetchall()

    def giveaway_entry_count(self, giveaway_id: str) -> int:
        with self.connect() as db:
            return int(
                db.execute(
                    "SELECT COUNT(*) FROM giveaway_entries WHERE giveaway_id=?",
                    (giveaway_id,),
                ).fetchone()[0]
            )

    def enter_giveaway(
        self,
        guild_id: int,
        giveaway_id: str,
        user_id: int,
        entered_at: str,
    ) -> str:
        """Record at most one entry per member while the giveaway is open."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT status, ends_at FROM giveaways WHERE guild_id=? AND giveaway_id=?",
                    (guild_id, giveaway_id),
                ).fetchone()
                if not row:
                    db.execute("COMMIT")
                    return "missing"
                if row["status"] != "open" or row["ends_at"] <= entered_at:
                    db.execute("COMMIT")
                    return "ended"
                changed = db.execute(
                    "INSERT OR IGNORE INTO giveaway_entries(giveaway_id, user_id, entered_at) VALUES(?, ?, ?)",
                    (giveaway_id, user_id, entered_at),
                ).rowcount
                db.execute("COMMIT")
                return "entered" if changed else "already_entered"
            except Exception:
                db.execute("ROLLBACK")
                raise

    def finalize_giveaway(
        self,
        guild_id: int,
        giveaway_id: str,
        ended_at: str,
        *,
        ended_by: int = 0,
        force: bool = False,
    ) -> tuple[dict[str, Any] | None, list[int], str]:
        """Atomically stop entries and randomly choose winners exactly once."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT * FROM giveaways WHERE guild_id=? AND giveaway_id=?",
                    (guild_id, giveaway_id),
                ).fetchone()
                if not row:
                    db.execute("COMMIT")
                    return None, [], "missing"
                if row["status"] != "open":
                    winners = safe_json_list(row["winners_json"], int)
                    db.execute("COMMIT")
                    return dict(row), winners, "already_ended"
                if not force and row["ends_at"] > ended_at:
                    db.execute("COMMIT")
                    return dict(row), [], "not_due"

                entrants = [
                    int(entry[0])
                    for entry in db.execute(
                        "SELECT user_id FROM giveaway_entries WHERE giveaway_id=? ORDER BY entered_at, user_id",
                        (giveaway_id,),
                    ).fetchall()
                ]
                winners = (
                    secrets.SystemRandom().sample(
                        entrants,
                        min(int(row["winner_count"]), len(entrants)),
                    )
                    if entrants
                    else []
                )
                db.execute(
                    "UPDATE giveaways SET status='ended', ended_at=?, winners_json=? "
                    "WHERE giveaway_id=? AND status='open'",
                    (ended_at, json.dumps(winners), giveaway_id),
                )
                action = "giveaway_auto_ended" if ended_by == 0 else "giveaway_ended"
                db.execute(
                    "INSERT INTO audit_log(guild_id, actor_id, action, metadata, created_at) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (
                        guild_id,
                        ended_by,
                        action,
                        json.dumps({"giveaway_id": giveaway_id, "winners": winners}),
                        ended_at,
                    ),
                )
                final_row = db.execute(
                    "SELECT * FROM giveaways WHERE giveaway_id=?",
                    (giveaway_id,),
                ).fetchone()
                db.execute("COMMIT")
                return dict(final_row), winners, "ended"
            except Exception:
                db.execute("ROLLBACK")
                raise
