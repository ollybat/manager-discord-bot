"""Wipe announcements: scheduled wipes and when they were announced."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from spinback.core.utils import utcnow


class WipesMixin:
    """Database methods for wipes. Mixed into `Database`, which provides `connect()`."""

    def create_wipe(
        self,
        *,
        wipe_id: str,
        guild_id: int,
        region: str,
        title: str,
        scheduled_at: str,
        created_by: int,
        created_at: str,
    ) -> None:
        """Save a scheduled wipe after validating its label, region, and time."""
        region = (region or "").strip().upper()
        title = " ".join((title or "").split())
        if not region or len(region) > 24:
            raise ValueError("Region must contain 1–24 characters, such as EU or NA.")
        if not title or len(title) > 120:
            raise ValueError("Wipe title must contain 1–120 characters.")
        if not scheduled_at:
            raise ValueError("A wipe needs a scheduled time.")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    "INSERT INTO wipes(wipe_id, guild_id, region, title, scheduled_at, created_by, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (wipe_id, guild_id, region, title, scheduled_at, created_by, created_at),
                )
                db.execute(
                    "INSERT INTO audit_log(guild_id, actor_id, action, metadata, created_at) VALUES (?, ?, ?, ?, ?)",
                    (
                        guild_id,
                        created_by,
                        "wipe_scheduled",
                        json.dumps({"wipe_id": wipe_id, "region": region, "scheduled_at": scheduled_at}),
                        created_at,
                    ),
                )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    def wipes(self, guild_id: int, limit: int = 50) -> list[sqlite3.Row]:
        """Every stored wipe for a guild, soonest scheduled first."""
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM wipes WHERE guild_id=? ORDER BY scheduled_at ASC LIMIT ?",
                (guild_id, max(1, min(int(limit), 200))),
            ).fetchall()

    def wipe(self, guild_id: int, wipe_id: str) -> sqlite3.Row | None:
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM wipes WHERE guild_id=? AND wipe_id=?",
                (guild_id, (wipe_id or "").strip().upper()),
            ).fetchone()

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

    def remove_wipe(self, guild_id: int, wipe_id: str, actor_id: int, when: str) -> sqlite3.Row | None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT * FROM wipes WHERE guild_id=? AND wipe_id=?",
                    (guild_id, (wipe_id or "").strip().upper()),
                ).fetchone()
                if not row:
                    db.execute("ROLLBACK")
                    return None
                db.execute("DELETE FROM wipes WHERE wipe_id=?", (row["wipe_id"],))
                db.execute(
                    "INSERT INTO audit_log(guild_id, actor_id, action, metadata, created_at) VALUES (?, ?, ?, ?, ?)",
                    (guild_id, actor_id, "wipe_removed", json.dumps({"wipe_id": row["wipe_id"]}), when),
                )
                db.execute("COMMIT")
                return row
            except Exception:
                db.execute("ROLLBACK")
                raise

    def wipe_counts(self, guild_id: int) -> dict[str, int]:
        """How many wipes are upcoming, announced, or still waiting to be posted."""
        with self.connect() as db:
            rows = db.execute(
                "SELECT status, announced_at, scheduled_at FROM wipes WHERE guild_id=?", (guild_id,)
            ).fetchall()
        now = utcnow().isoformat()
        counts = {"upcoming": 0, "announced": 0, "due": 0, "past": 0}
        for row in rows:
            if row["scheduled_at"] > now:
                counts["upcoming"] += 1
                continue
            if row["announced_at"] is None:
                counts["due"] += 1
            else:
                counts["announced"] += 1
            counts["past"] += 1
        return counts
