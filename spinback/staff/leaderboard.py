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

import discord

from spinback.brand.identity import BRAND_FOOTER, BRAND_NAME
from spinback.brand.theme import BLUE
from spinback.staff import duty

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


def _pickup(minutes: float | None) -> str:
    if minutes is None:
        return ""
    if minutes < 60:
        return f"⏱️ {max(1, round(minutes))}m"
    return f"⏱️ {minutes / 60:.1f}h"


def line(rank: int, row: StaffWeek) -> str:
    badge = MEDALS[rank] if rank < len(MEDALS) else f"`{rank + 1}.`"
    parts = [f"**{row.closed}** closed", f"**{row.claimed}** claimed"]
    if row.rating is not None:
        parts.append(f"⭐ {row.rating:.1f} ({len(row.ratings)})")
    if row.pickup is not None:
        parts.append(_pickup(row.pickup))
    if row.duty_minutes:
        parts.append(f"🟢 {duty.hours(row.duty_minutes)}")
    return f"{badge} <@{row.user_id}>\n-# " + " · ".join(parts)


def leaderboard_embed(guild: Any, rows: list[StaffWeek], viewer_id: int | None = None) -> discord.Embed:
    box = discord.Embed(
        title="🏆 Staff leaderboard · last 7 days",
        colour=BLUE,
        timestamp=datetime.now(UTC),
    )
    icon = getattr(getattr(guild, "icon", None), "url", None)
    box.set_author(name=f"{BRAND_NAME} · {getattr(guild, 'name', '')}".strip(" ·"), icon_url=icon)
    if not rows:
        box.description = (
            "No staff activity in the last 7 days yet. Claim and close tickets to get on the board!"
        )
    else:
        box.description = "\n".join(line(rank, row) for rank, row in enumerate(rows[:MAX_ROWS]))
        if viewer_id is not None:
            place = next((rank for rank, row in enumerate(rows) if row.user_id == int(viewer_id)), None)
            if place is not None and place >= MAX_ROWS:
                box.add_field(name="You", value=line(place, rows[place]), inline=False)
        team = sum(row.closed for row in rows)
        box.add_field(
            name="Team total", value=f"**{team}** tickets closed by {len(rows)} staff", inline=False
        )
    box.set_footer(
        text=f"{BRAND_FOOTER} · score = closes ×3, claims ×2, good ratings and duty time count too"
    )
    return box
