"""Giveaways: creating, entering and drawing winners."""

from __future__ import annotations

import json
import secrets
import sqlite3
from typing import Any

from spinback.core.utils import safe_json_list

chance = secrets.SystemRandom()
"""Draws the winners."""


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
            raise ValueError("Reward type must contain 1 to 200 characters.")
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

    def change_giveaway(self, giveaway_id: str, **changes: object) -> None:
        """Change a running giveaway, where its message is, or how it looked when it was drawn last."""
        wrong = set(changes) - {"message_id", "reward_type", "winner_count", "ends_at", "look"}
        if wrong:
            raise ValueError(f"unknown giveaway field: {', '.join(sorted(wrong))}")
        with self.connect() as db:
            db.execute(
                f"UPDATE giveaways SET {', '.join(f'{name}=?' for name in changes)} WHERE giveaway_id=?",
                (*changes.values(), giveaway_id),
            )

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

    def giveaways_of(self, guild_id: int, limit: int = 100) -> list[sqlite3.Row]:
        """The giveaways of a server that went up, newest first."""
        with self.connect() as db:
            return db.execute(
                "SELECT * FROM giveaways WHERE guild_id=? AND message_id IS NOT NULL "
                "ORDER BY created_at DESC, rowid DESC LIMIT ?",
                (guild_id, limit),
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

    def leave_giveaway(self, giveaway_id: str, user_id: int) -> bool:
        """Take somebody's entry back while the giveaway is open. False when it was over."""
        with self.connect() as db:
            return bool(
                db.execute(
                    "DELETE FROM giveaway_entries WHERE giveaway_id=? AND user_id=? AND EXISTS "
                    "(SELECT 1 FROM giveaways WHERE giveaway_id=? AND status='open')",
                    (giveaway_id, user_id, giveaway_id),
                ).rowcount
            )

    def cancel_giveaway(self, guild_id: int, giveaway_id: str, by: int, when: str) -> bool:
        """End a giveaway without winners. False when it was over already."""
        with self.connect() as db:
            changed = db.execute(
                "UPDATE giveaways SET status='cancelled', ended_at=? "
                "WHERE guild_id=? AND giveaway_id=? AND status='open'",
                (when, guild_id, giveaway_id),
            ).rowcount
            if changed:
                db.execute(
                    "INSERT INTO audit_log(guild_id, actor_id, action, metadata, created_at) VALUES (?, ?, ?, ?, ?)",
                    (guild_id, by, "giveaway_cancelled", json.dumps({"giveaway_id": giveaway_id}), when),
                )
        return bool(changed)

    def draw_another(self, guild_id: int, giveaway_id: str, gone: int, by: int, when: str) -> int | None:
        """Somebody else wins in place of `gone`, who isn't drawn again. None when nobody is left."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                row = db.execute(
                    "SELECT * FROM giveaways WHERE guild_id=? AND giveaway_id=? AND status='ended'",
                    (guild_id, giveaway_id),
                ).fetchone()
                winners = safe_json_list(row["winners_json"], int) if row else []
                drawn = {*winners, *(safe_json_list(row["passed_json"], int) if row else ())}
                left = [
                    entry[0]
                    for entry in db.execute(
                        "SELECT user_id FROM giveaway_entries WHERE giveaway_id=? ORDER BY entered_at, user_id",
                        (giveaway_id,),
                    )
                    if entry[0] not in drawn
                ]
                if gone not in winners or not left:
                    db.execute("COMMIT")
                    return None
                fresh = chance.sample(left, 1)[0]
                db.execute(
                    "UPDATE giveaways SET winners_json=?, passed_json=? WHERE giveaway_id=?",
                    (
                        json.dumps([fresh if user_id == gone else user_id for user_id in winners]),
                        json.dumps([*(drawn - set(winners)), gone]),
                        giveaway_id,
                    ),
                )
                about = {"giveaway_id": giveaway_id, "gone": gone, "winner": fresh}
                db.execute(
                    "INSERT INTO audit_log(guild_id, actor_id, action, metadata, created_at) VALUES (?, ?, ?, ?, ?)",
                    (guild_id, by, "giveaway_drawn_again", json.dumps(about), when),
                )
                db.execute("COMMIT")
                return fresh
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
                    chance.sample(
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
