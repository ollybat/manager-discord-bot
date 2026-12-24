"""/staffboard: how each staff member did over the last 7 days.

Per staff member: tickets closed, tickets claimed, the average rating on the tickets they held, how quickly
they picked tickets up, and their hours on duty. Ranked by a simple score so helping players well counts
more than just grabbing tickets.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from spinback.staff import duty
from spinback.ui import kit

WEEK = timedelta(days=7)
MAX_ROWS = 10
MEDALS = ("🥇", "🥈", "🥉")


@dataclass
class StaffWeek:
    user_id: int
    closed: int = 0
    claimed: int = 0
    ratings: list[int] = field(default_factory=list)
    pickup_minutes: list[float] = field(default_factory=list)
    duty_minutes: int = 0

    @property
    def rating(self) -> float | None:
        return sum(self.ratings) / len(self.ratings) if self.ratings else None

    @property
    def pickup(self) -> float | None:
        return sum(self.pickup_minutes) / len(self.pickup_minutes) if self.pickup_minutes else None

    @property
    def score(self) -> float:
        bonus = (self.rating - 3) * len(self.ratings) if self.rating is not None else 0
        return self.closed * 3 + self.claimed * 2 + bonus + self.duty_minutes / 120


def _when(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _taker(metadata: Any, actor: Any) -> int | None:
    try:
        data = json.loads(metadata or "{}")
    except (TypeError, ValueError):
        data = {}
    taker = data.get("new_assignee") if isinstance(data, dict) else None
    taker = taker or actor
    try:
        return int(taker) or None
    except (TypeError, ValueError):
        return None


def collect(
    database: Any, guild_id: int, now: datetime | None = None, *, ignore: set[int] | None = None
) -> list[StaffWeek]:
    """Everyone who did support work in the 7 days before `now`, best first. `ignore` skips IDs (the bot)."""
    end = now or datetime.now(UTC)
    start = end - WEEK
    ignore = {int(value) for value in (ignore or set())} | {0}
    rows: dict[int, StaffWeek] = {}

    def person(user_id: int) -> StaffWeek:
        return rows.setdefault(user_id, StaffWeek(user_id))

    since = start.isoformat()
    with database.connect() as db:
        tickets = {
            row["ticket_id"]: row
            for row in db.execute(
                "SELECT ticket_id, owner_id, opened_at, closed_at, closed_by, claimed_by FROM tickets "
                "WHERE guild_id=? AND (closed_at>=? OR opened_at>=? OR status IN ('open','close_requested'))",
                (guild_id, since, (start - WEEK).isoformat()),
            ).fetchall()
        }
        claims = db.execute(
            "SELECT ticket_id, actor_id, metadata, created_at FROM audit_log "
            "WHERE guild_id=? AND action='ticket_claimed' AND created_at>=? ORDER BY created_at",
            (guild_id, since),
        ).fetchall()
        feedback = db.execute(
            "SELECT ticket_id, score, created_at FROM ticket_feedback WHERE guild_id=? AND created_at>=?",
            (guild_id, since),
        ).fetchall()

    seen: set[str] = set()
    for event in claims:
        moment = _when(event["created_at"])
        taker = _taker(event["metadata"], event["actor_id"])
        if moment is None or moment >= end or taker is None or taker in ignore:
            continue
        person(taker).claimed += 1
        ticket = tickets.get(event["ticket_id"])
        if ticket is not None and event["ticket_id"] not in seen:
            seen.add(event["ticket_id"])
            opened = _when(ticket["opened_at"])
            if opened is not None and moment >= opened:
                person(taker).pickup_minutes.append((moment - opened).total_seconds() / 60)

    for ticket in tickets.values():
        closed = _when(ticket["closed_at"])
        closer = ticket["closed_by"]
        if closed is None or not (start <= closed < end) or not closer:
            continue
        if int(closer) in ignore or int(closer) == int(ticket["owner_id"]):
            continue
        person(int(closer)).closed += 1

    for rating in feedback:
        ticket = tickets.get(rating["ticket_id"])
        moment = _when(rating["created_at"])
        holder = ticket["claimed_by"] if ticket is not None else None
        if holder and int(holder) not in ignore and moment is not None and moment < end:
            person(int(holder)).ratings.append(int(rating["score"]))

    for user_id, minutes in duty.minutes_between(database, guild_id, start, end).items():
        if user_id not in ignore:
            person(user_id).duty_minutes = minutes

    return sorted(rows.values(), key=lambda row: (-row.score, -row.closed, row.user_id))


def _line(place: int, row: StaffWeek) -> str:
    did = [
        f"{row.closed} closed" if row.closed else "",
        f"{row.claimed} taken" if row.claimed else "",
        f"rated {row.rating:.1f} by {kit.plural(len(row.ratings), 'player')}"
        if row.rating is not None
        else "",
        f"takes one after {kit.lasting(row.pickup)}" if row.pickup is not None else "",
        f"{kit.lasting(row.duty_minutes)} on duty" if row.duty_minutes else "",
    ]
    badge = MEDALS[place] if place < len(MEDALS) else f"{place + 1}."
    return f"{badge} <@{row.user_id}>: {', '.join(filter(None, did))}"


def lines(rows: list[StaffWeek], viewer_id: int | None = None) -> list[str]:
    """The first ten, and whoever looks at it when they are further down."""
    found = [_line(place, row) for place, row in enumerate(rows[:MAX_ROWS])]
    mine = next((place for place, row in enumerate(rows) if row.user_id == viewer_id), 0)
    return [*found, _line(mine, rows[mine])] if mine >= MAX_ROWS else found
