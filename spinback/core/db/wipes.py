"""Wipes planned with this bot before /wipe moved to the game bot, and when they were announced."""

from __future__ import annotations

import json
import sqlite3
from typing import Any


class WipesMixin:
    """Database methods for wipes. Mixed into `Database`, which provides `connect()`."""

    def wipes(self, guild_id: int, limit: int = 50) -> list[sqlite3.Row]:
        """Every stored wipe for a guild, soonest scheduled first."""
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM wipes WHERE guild_id=? ORDER BY scheduled_at ASC LIMIT ?",
                (guild_id, max(1, min(int(limit), 200))),
            ).fetchall()

    def due_wipes(self, now: str, guild_id: int | None = None, limit: int = 25) -> list[sqlite3.Row]:
        """Scheduled wipes whose time has passed and that were never announced."""
        query = "SELECT * FROM wipes WHERE status='scheduled' AND announced_at IS NULL AND scheduled_at<=?"
        params: list[Any] = [now]
        if guild_id is not None:
            query += " AND guild_id=?"
            params.append(guild_id)
        query += " ORDER BY scheduled_at ASC LIMIT ?"
        params.append(max(1, min(int(limit), 100)))
        with self.connect() as db:
            return db.execute(query, tuple(params)).fetchall()

    def mark_wipe_announced(
        self,
        guild_id: int,
        wipe_id: str,
        *,
        channel_id: int | None,
        message_id: int | None,
        when: str,
        actor_id: int = 0,
    ) -> bool:
        """Record that a wipe was posted so it is never announced twice."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                cursor = db.execute(
                    "UPDATE wipes SET announced_at=?, status='announced', channel_id=?, message_id=? "
                    "WHERE guild_id=? AND wipe_id=? AND announced_at IS NULL",
                    (when, channel_id, message_id, guild_id, wipe_id),
                )
                if cursor.rowcount:
                    db.execute(
                        "INSERT INTO audit_log(guild_id, actor_id, action, metadata, created_at) VALUES (?, ?, ?, ?, ?)",
                        (
                            guild_id,
                            int(actor_id or 0),
                            "wipe_announced",
                            json.dumps({"wipe_id": wipe_id, "message_id": message_id}),
                            when,
                        ),
                    )
                db.execute("COMMIT")
                return bool(cursor.rowcount)
            except Exception:
                db.execute("ROLLBACK")
                raise

    def drop_wipes(self, guild_id: int, by: int, when: str) -> int:
        """Forget every wipe that wasn't announced yet. Gives back how many there were."""
        with self.connect() as db:
            gone = db.execute(
                "DELETE FROM wipes WHERE guild_id=? AND announced_at IS NULL", (guild_id,)
            ).rowcount
            if gone:
                db.execute(
                    "INSERT INTO audit_log(guild_id, actor_id, action, metadata, created_at) VALUES (?, ?, ?, ?, ?)",
                    (guild_id, by, "wipes_dropped", json.dumps({"wipes": gone}), when),
                )
        return gone
