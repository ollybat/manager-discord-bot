"""Who spoke last in each ticket: the player or staff.

Used for two things:
- the claimed-ticket nudge: when the staff member who has a ticket hasn't answered the player for
  CLAIMED_NUDGE_MINUTES (default 60, 0 = off), the bot pings just them, once per player message;
- !mytickets: a staff member's open tickets, the ones waiting on them first.

Times are stored, so a restart doesn't forget who is waiting. AI replies don't count as staff replies.
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from spinback.core.utils import PRIORITY_LABELS, utcnow
from spinback.staff.stats import format_duration, parse_time


def nudge_minutes() -> int:
    try:
        return max(0, int(os.getenv("CLAIMED_NUDGE_MINUTES", "60")))
    except ValueError:
        return 60


def ensure_tables(database: Any) -> None:
    with database.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS ticket_turns (ticket_id TEXT PRIMARY KEY, guild_id INTEGER NOT NULL, "
            "player_at TEXT, staff_at TEXT, nudged_at TEXT)"
        )


def _set(database: Any, row: Any, column: str, when: datetime | None = None) -> None:
    ensure_tables(database)
    moment = (when or utcnow()).isoformat()
    with database.connect() as db:
        db.execute(
            f"INSERT INTO ticket_turns(ticket_id, guild_id, {column}) VALUES (?,?,?) "  # noqa: S608 - fixed names
            f"ON CONFLICT(ticket_id) DO UPDATE SET {column}=excluded.{column}",
            (row["ticket_id"], row["guild_id"], moment),
        )


def player_wrote(database: Any, row: Any, when: datetime | None = None) -> None:
    _set(database, row, "player_at", when)


def staff_wrote(database: Any, row: Any, when: datetime | None = None) -> None:
    _set(database, row, "staff_at", when)


def turns(database: Any, ticket_id: str) -> dict[str, Any]:
    ensure_tables(database)
    with database.connect() as db:
        found = db.execute(
            "SELECT player_at, staff_at, nudged_at FROM ticket_turns WHERE ticket_id=?", (ticket_id,)
        ).fetchone()
    if not found:
        return {"player_at": None, "staff_at": None, "nudged_at": None}
    return {key: parse_time(found[key]) for key in ("player_at", "staff_at", "nudged_at")}


def waiting_since(database: Any, ticket_id: str) -> datetime | None:
    """When the player started waiting for a staff answer, or None if staff spoke last (or nobody has)."""
    state = turns(database, ticket_id)
    player, staff = state["player_at"], state["staff_at"]
    if player is None or (staff is not None and staff >= player):
        return None
    return player


def due_for_nudge(database: Any, row: Any, now: datetime | None = None) -> float | None:
    """Minutes the player has waited on the claimer, when a nudge is due now; otherwise None."""
    minutes = nudge_minutes()
    if minutes <= 0 or not row["claimed_by"] or row["status"] != "open":
        return None
    state = turns(database, row["ticket_id"])
    since = waiting_since(database, row["ticket_id"])
    if since is None:
        return None
    if state["nudged_at"] is not None and state["nudged_at"] >= since:
        return None  # already nudged for this message
    waited = ((now or utcnow()) - since).total_seconds() / 60
    return waited if waited >= minutes else None


def mark_nudged(database: Any, row: Any, when: datetime | None = None) -> None:
    _set(database, row, "nudged_at", when)


def nudge_text(staff_id: int, owner_id: int, minutes: float) -> str:
    return (
        f"⏰ <@{staff_id}>, <@{owner_id}> has been waiting **{format_duration(minutes)}** for your reply. "
        "Answer here, or use Staff tools → Claim / hand back to give it to someone else."
    )


def my_tickets_lines(database: Any, rows: list[Any], now: datetime | None = None) -> list[str]:
    """One line per ticket, waiting-on-you first (longest wait at the top)."""
    now = now or utcnow()
    waiting, answered = [], []
    for row in rows:
        priority = row["priority"] if "priority" in row.keys() and row["priority"] else "normal"
        label = PRIORITY_LABELS.get(priority, priority.title())
        base = f"<#{row['channel_id']}> · `{row['ticket_id']}` · {label}"
        since = waiting_since(database, row["ticket_id"])
        if since is not None:
            minutes = (now - since).total_seconds() / 60
            waiting.append((-minutes, f"💬 {base} · **waiting {format_duration(minutes)}**"))
        else:
            answered.append(f"✅ {base} · you spoke last")
    return [line for _, line in sorted(waiting)] + answered
