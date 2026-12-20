"""The ticket AI: per-server settings and each ticket's AI state."""

from __future__ import annotations

from spinback.core.utils import utcnow


class AIMixin:
    """Database methods for ai. Mixed into `Database`, which provides `connect()`."""

    def ai_settings(self, guild_id: int) -> dict[str, object]:
        """One server's ticket-assistant settings; servers that never set them get the defaults."""
        with self.connect() as db:
            row = db.execute(
                "SELECT enabled, knowledge FROM ai_settings WHERE guild_id=?", (guild_id,)
            ).fetchone()
        if not row:
            return {"enabled": True, "knowledge": ""}
        return {"enabled": bool(row["enabled"]), "knowledge": str(row["knowledge"] or "")}

    def set_ai_settings(
        self, guild_id: int, *, enabled: bool | None = None, knowledge: str | None = None, actor_id: int = 0
    ) -> None:
        """Save the ticket-assistant switch and/or the server notes it answers from."""
        current = self.ai_settings(guild_id)
        new_enabled = current["enabled"] if enabled is None else bool(enabled)
        new_knowledge = current["knowledge"] if knowledge is None else str(knowledge).strip()[:4000]
        with self.connect() as db:
            db.execute(
                "INSERT INTO ai_settings(guild_id, enabled, knowledge, updated_at, updated_by) VALUES (?,?,?,?,?) "
                "ON CONFLICT(guild_id) DO UPDATE SET enabled=excluded.enabled, knowledge=excluded.knowledge, "
                "updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                (guild_id, int(bool(new_enabled)), new_knowledge, utcnow().isoformat(), int(actor_id or 0)),
            )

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
