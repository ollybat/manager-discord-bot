"""The ticket AI: per-server settings and each ticket's AI state."""

from __future__ import annotations

from datetime import datetime, timedelta

from spinback.core.utils import utcnow


class AIMixin:
    """Database methods for ai. Mixed into `Database`, which provides `connect()`."""

    def ai_settings(self, guild_id: int) -> dict[str, object]:
        """One server's ticket-assistant settings; servers that never set them get the defaults."""
        with self.connect() as db:
            row = db.execute(
                "SELECT enabled, knowledge, log_channel FROM ai_settings WHERE guild_id=?", (guild_id,)
            ).fetchone()
        if not row:
            return {"enabled": True, "knowledge": "", "log_channel": None}
        return {
            "enabled": bool(row["enabled"]),
            "knowledge": str(row["knowledge"] or ""),
            "log_channel": int(row["log_channel"]) if row["log_channel"] else None,
        }

    def set_ai_settings(
        self,
        guild_id: int,
        *,
        enabled: bool | None = None,
        knowledge: str | None = None,
        log_channel: int | None = None,
        actor_id: int = 0,
    ) -> None:
        """Save the ticket-assistant switch, the server notes it answers from and/or its log channel."""
        current = self.ai_settings(guild_id)
        new_enabled = current["enabled"] if enabled is None else bool(enabled)
        new_knowledge = current["knowledge"] if knowledge is None else str(knowledge).strip()[:4000]
        new_log = current["log_channel"] if log_channel is None else int(log_channel)
        with self.connect() as db:
            db.execute(
                "INSERT INTO ai_settings(guild_id, enabled, knowledge, log_channel, updated_at, updated_by) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT(guild_id) DO UPDATE SET enabled=excluded.enabled, "
                "knowledge=excluded.knowledge, log_channel=excluded.log_channel, "
                "updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                (
                    guild_id,
                    int(bool(new_enabled)),
                    new_knowledge,
                    new_log,
                    utcnow().isoformat(),
                    int(actor_id or 0),
                ),
            )

    def ai_strikes(self, guild_id: int, user_id: int) -> int:
        """How many times this member has been warned for mocking the AI (expired strikes included)."""
        with self.connect() as db:
            row = db.execute(
                "SELECT count FROM ai_strikes WHERE guild_id=? AND user_id=?", (guild_id, user_id)
            ).fetchone()
        return int(row["count"]) if row else 0

    def add_ai_strike(
        self, guild_id: int, user_id: int, hours: int = 24, now: datetime | None = None
    ) -> int:
        """Count one more mock of the AI and return the new total. A strike older than `hours` starts
        the count again, so an old joke never adds up with a new one."""
        now = now or utcnow()
        with self.connect() as db:
            row = db.execute(
                "SELECT count, last_at FROM ai_strikes WHERE guild_id=? AND user_id=?", (guild_id, user_id)
            ).fetchone()
            count = 1
            if row:
                try:
                    last = datetime.fromisoformat(row["last_at"])
                except ValueError:
                    last = None
                if last is not None and now - last <= timedelta(hours=max(1, hours)):
                    count = int(row["count"]) + 1
            db.execute(
                "INSERT INTO ai_strikes(guild_id, user_id, count, last_at) VALUES (?,?,?,?) "
                "ON CONFLICT(guild_id, user_id) DO UPDATE SET count=excluded.count, last_at=excluded.last_at",
                (guild_id, user_id, count, now.isoformat()),
            )
        return count

    def reset_ai_strikes(self, guild_id: int, user_id: int) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM ai_strikes WHERE guild_id=? AND user_id=?", (guild_id, user_id))

    def ticket_ai(self, ticket_id: str) -> dict[str, object]:
        """How many assistant replies a ticket has had, and whether staff paused the assistant there."""
        with self.connect() as db:
            row = db.execute(
                "SELECT replies, paused, handed_off_at FROM ticket_ai WHERE ticket_id=?", (ticket_id,)
            ).fetchone()
        if not row:
            return {"replies": 0, "paused": False, "handed_off_at": None}
        return {
            "replies": int(row["replies"]),
            "paused": bool(row["paused"]),
            "handed_off_at": row["handed_off_at"],
        }

    def count_ticket_ai_reply(self, ticket_id: str) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO ticket_ai(ticket_id, replies) VALUES (?, 1) "
                "ON CONFLICT(ticket_id) DO UPDATE SET replies=replies+1",
                (ticket_id,),
            )

    def set_ticket_ai_paused(self, ticket_id: str, paused: bool) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO ticket_ai(ticket_id, paused) VALUES (?, ?) "
                "ON CONFLICT(ticket_id) DO UPDATE SET paused=excluded.paused",
                (ticket_id, int(bool(paused))),
            )

    def resume_ticket_ai(self, ticket_id: str) -> None:
        """Turn the AI back on for a ticket, clearing a pause or an earlier hand-over."""
        with self.connect() as db:
            db.execute(
                "INSERT INTO ticket_ai(ticket_id, paused, handed_off_at) VALUES (?, 0, NULL) "
                "ON CONFLICT(ticket_id) DO UPDATE SET paused=0, handed_off_at=NULL",
                (ticket_id,),
            )

    def mark_ticket_ai_handed_off(self, ticket_id: str) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO ticket_ai(ticket_id, handed_off_at) VALUES (?, ?) "
                "ON CONFLICT(ticket_id) DO UPDATE SET handed_off_at=excluded.handed_off_at",
                (ticket_id, utcnow().isoformat()),
            )
