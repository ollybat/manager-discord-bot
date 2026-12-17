"""On-duty shifts: staff clock on with /duty so players' tickets ping the people who are actually around.

While anyone is on duty, staff pings (AI handovers, "talk to staff", urgent tickets) mention the on-duty
staff instead of every staff role. Nobody on duty means the staff roles are pinged as before.
A shift ends by itself after MAX_SHIFT_HOURS, so a forgotten /duty doesn't keep someone on forever.
Every shift is logged, and the weekly leaderboard counts the hours.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any

MAX_SHIFT_HOURS = 12


def pings_enabled() -> bool:
    """DUTY_PINGS=0 keeps pinging the staff roles even while someone is on duty."""
    return os.getenv("DUTY_PINGS", "1").strip().lower() not in {"0", "false", "off", "no"}


def _when(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def ensure_tables(database: Any) -> None:
    with database.connect() as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS staff_duty (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, "
            "since TEXT NOT NULL, PRIMARY KEY (guild_id, user_id))"
        )
        db.execute(
            "CREATE TABLE IF NOT EXISTS duty_log (id INTEGER PRIMARY KEY AUTOINCREMENT, guild_id INTEGER NOT NULL, "
            "user_id INTEGER NOT NULL, started_at TEXT NOT NULL, ended_at TEXT NOT NULL)"
        )


def _end(db: Any, guild_id: int, user_id: int, since: datetime, end: datetime) -> int:
    """Close one shift (capped at MAX_SHIFT_HOURS) and return its length in minutes."""
    end = min(end, since + timedelta(hours=MAX_SHIFT_HOURS))
    db.execute("DELETE FROM staff_duty WHERE guild_id=? AND user_id=?", (guild_id, user_id))
    db.execute(
        "INSERT INTO duty_log(guild_id, user_id, started_at, ended_at) VALUES (?,?,?,?)",
        (guild_id, user_id, since.isoformat(), end.isoformat()),
    )
    return max(0, int((end - since).total_seconds() // 60))


def on_duty(database: Any, guild_id: int, now: datetime | None = None) -> list[tuple[int, datetime]]:
    """(user_id, on since) for everyone on duty now, longest first. Ends shifts that ran out."""
    ensure_tables(database)
    now = now or datetime.now(UTC)
    limit = timedelta(hours=MAX_SHIFT_HOURS)
    current: list[tuple[int, datetime]] = []
    with database.connect() as db:
        for user_id, since in db.execute(
            "SELECT user_id, since FROM staff_duty WHERE guild_id=?", (guild_id,)
        ).fetchall():
            started = _when(since) or now
            if now - started >= limit:
                _end(db, guild_id, int(user_id), started, now)
            else:
                current.append((int(user_id), started))
    return sorted(current, key=lambda pair: pair[1])


def is_on_duty(database: Any, guild_id: int, user_id: int, now: datetime | None = None) -> bool:
    return any(user == int(user_id) for user, _ in on_duty(database, guild_id, now))


def toggle(database: Any, guild_id: int, user_id: int, now: datetime | None = None) -> tuple[bool, int]:
    """Flip one staff member's duty. Returns (now on duty, minutes of the shift that just ended)."""
    now = now or datetime.now(UTC)
    if is_on_duty(database, guild_id, user_id, now):
        with database.connect() as db:
            row = db.execute(
                "SELECT since FROM staff_duty WHERE guild_id=? AND user_id=?", (guild_id, user_id)
            ).fetchone()
            minutes = _end(db, guild_id, int(user_id), _when(row[0]) or now, now) if row else 0
        return False, minutes
    with database.connect() as db:
        db.execute(
            "INSERT OR REPLACE INTO staff_duty(guild_id, user_id, since) VALUES (?,?,?)",
            (guild_id, int(user_id), now.isoformat()),
        )
    return True, 0


def minutes_between(database: Any, guild_id: int, start: datetime, end: datetime) -> dict[int, int]:
    """Minutes each staff member was on duty between start and end, current shifts included."""
    current = on_duty(database, guild_id, end)
    totals: dict[int, int] = {}

    def add(user_id: int, began: datetime | None, ended: datetime | None) -> None:
        if began is None or ended is None:
            return
        overlap = (min(ended, end) - max(began, start)).total_seconds() // 60
        if overlap > 0:
            totals[user_id] = totals.get(user_id, 0) + int(overlap)

    with database.connect() as db:
        for user_id, began, ended in db.execute(
            "SELECT user_id, started_at, ended_at FROM duty_log WHERE guild_id=? AND ended_at>=?",
            (guild_id, start.isoformat()),
        ).fetchall():
            add(int(user_id), _when(began), _when(ended))
    for user_id, since in current:
        add(user_id, since, end)
    return totals


def hours(minutes: int) -> str:
    if minutes < 60:
        return f"{minutes}m"
    whole, rest = divmod(minutes, 60)
    return f"{whole}h {rest}m" if rest else f"{whole}h"
