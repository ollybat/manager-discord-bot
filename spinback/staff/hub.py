"""/staffhub: one panel with everything a staff member needs before they pick up work.

The queue (who is waiting and for how long), the tickets you hold, urgent tickets, what the AI helper
did today and how players rated support this week, with a Refresh button.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import discord

from spinback.brand.identity import BRAND_FOOTER, BRAND_NAME
from spinback.brand.theme import BLUE
from spinback.staff import duty, leaderboard

PRIORITY_EMOJI = {"urgent": "🔴", "high": "🟠", "normal": "🔵", "low": "⚪"}


def _when(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def ago(moment: datetime | None, now: datetime) -> str:
    if moment is None:
        return "?"
    minutes = max(0, int((now - moment).total_seconds() // 60))
    if minutes < 60:
        return f"{minutes}m"
    hours, minutes = divmod(minutes, 60)
    if hours < 48:
        return f"{hours}h {minutes}m" if minutes else f"{hours}h"
    return f"{hours // 24}d"


@dataclass
class HubData:
    open_count: int = 0
    waiting: list[tuple[datetime, Any]] = field(default_factory=list)  # (since, row), oldest first
    mine: list[Any] = field(default_factory=list)
    hot: list[Any] = field(default_factory=list)  # urgent/high and not yours
    ai_replies: int = 0
    ai_closed: int = 0
    ai_handovers: int = 0
    rating_average: float | None = None
    rating_count: int = 0
    on_duty: list[tuple[int, datetime]] = field(default_factory=list)


def collect(database: Any, tickets: Any, guild_id: int, user_id: int, now: datetime) -> HubData:
    data = HubData()
    rows = list(database.open_tickets(guild_id))
    data.open_count = len(rows)
    for row in rows:
        since = tickets.waiting_since(row) if tickets is not None else None
        if since is not None:
            data.waiting.append((since, row))
        if row["claimed_by"] and int(row["claimed_by"]) == int(user_id):
            data.mine.append(row)
        elif str(row["priority"] or "normal") in {"urgent", "high"}:
            data.hot.append(row)
    data.waiting.sort(key=lambda pair: pair[0])
    day = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
    week = (now - timedelta(days=7)).isoformat()
    with database.connect() as db:
        for action, count in db.execute(
            "SELECT action, COUNT(*) FROM audit_log WHERE guild_id=? AND created_at>=? AND action IN "
            "('ai_reply','ai_closed','ai_auto_closed','ai_solved','ai_staff_requested','ai_staff_summary') "
            "GROUP BY action",
            (guild_id, day),
        ).fetchall():
            if action == "ai_reply":
                data.ai_replies += count
            elif action in ("ai_closed", "ai_auto_closed", "ai_solved"):
                data.ai_closed += count
            else:
                data.ai_handovers += count
        rating = db.execute(
            "SELECT AVG(score), COUNT(*) FROM ticket_feedback WHERE guild_id=? AND created_at>=?",
            (guild_id, week),
        ).fetchone()
    if rating and rating[1]:
        data.rating_average, data.rating_count = float(rating[0]), int(rating[1])
    data.on_duty = duty.on_duty(database, guild_id, now)
    return data


def _ticket_line(row: Any, now: datetime, since: datetime | None = None) -> str:
    emoji = PRIORITY_EMOJI.get(str(row["priority"] or "normal"), "🔵")
    waited = ago(since or _when(row["opened_at"]), now)
    return f"{emoji} <#{row['channel_id']}> · {str(row['issue']).title()} · {waited}"


def hub_embed(guild: Any, data: HubData, now: datetime) -> discord.Embed:
    box = discord.Embed(
        title="🛡️ Staff hub",
        description=(
            f"**{data.open_count}** open · **{len(data.waiting)}** waiting for staff · "
            f"**{len(data.mine)}** with you"
        ),
        colour=BLUE,
        timestamp=now,
    )
    icon = getattr(getattr(guild, "icon", None), "url", None)
    box.set_author(name=f"{BRAND_NAME} · {getattr(guild, 'name', '')}".strip(" ·"), icon_url=icon)
    if data.waiting:
        lines = [_ticket_line(row, now, since) for since, row in data.waiting[:6]]
        more = len(data.waiting) - 6
        if more > 0:
            lines.append(f"…and {more} more")
        box.add_field(name="⏳ Waiting longest first", value="\n".join(lines), inline=False)
    else:
        box.add_field(name="⏳ Queue", value="✅ Nobody is waiting for staff right now.", inline=False)
    if data.mine:
        box.add_field(
            name="🙋 Your tickets",
            value="\n".join(_ticket_line(row, now) for row in data.mine[:6]),
            inline=False,
        )
    if data.hot:
        box.add_field(
            name="🔥 Urgent and high",
            value="\n".join(_ticket_line(row, now) for row in data.hot[:5]),
            inline=False,
        )
    box.add_field(
        name="🤖 AI helper today",
        value=f"{data.ai_replies} replies · {data.ai_closed} solved · {data.ai_handovers} handed to staff",
        inline=True,
    )
    rating = (
        f"⭐ {data.rating_average:.1f}/5 from {data.rating_count}" if data.rating_count else "No ratings yet"
    )
    box.add_field(name="💬 Ratings, last 7 days", value=rating, inline=True)
    if data.on_duty:
        people = [f"<@{user_id}> · {ago(since, now)}" for user_id, since in data.on_duty[:8]]
        box.add_field(name=f"🟢 On duty ({len(data.on_duty)})", value="\n".join(people), inline=False)
    else:
        box.add_field(
            name="🟢 On duty",
            value="Nobody is on duty, so staff pings go to the staff roles. Press **Go on duty** to take them.",
            inline=False,
        )
    box.set_footer(text=f"{BRAND_FOOTER} · only you can see this")
    return box


class StaffHubView(discord.ui.View):
    def __init__(self, database: Any, tickets: Any, user_id: int) -> None:
        super().__init__(timeout=900)
        self.database = database
        self.tickets = tickets
        self.user_id = user_id

    def render(self, guild: Any) -> discord.Embed:
        now = datetime.now(UTC)
        return hub_embed(guild, collect(self.database, self.tickets, guild.id, self.user_id, now), now)

    @discord.ui.button(label="Refresh", emoji="🔄", style=discord.ButtonStyle.secondary)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.edit_message(embed=self.render(interaction.guild), view=self)

    @discord.ui.button(label="Go on / off duty", emoji="🟢", style=discord.ButtonStyle.primary)
    async def duty_toggle(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        on, minutes = duty.toggle(self.database, interaction.guild.id, interaction.user.id)
        await interaction.response.edit_message(embed=self.render(interaction.guild), view=self)
        await interaction.followup.send(duty_message(on, minutes), ephemeral=True)

    @discord.ui.button(label="Leaderboard", emoji="🏆", style=discord.ButtonStyle.secondary)
    async def board(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        me = getattr(interaction.client, "user", None)
        rows = leaderboard.collect(self.database, interaction.guild.id, ignore={me.id} if me else None)
        await interaction.response.send_message(
            embed=leaderboard.leaderboard_embed(interaction.guild, rows, interaction.user.id), ephemeral=True
        )


def duty_message(on: bool, minutes: int) -> str:
    if on:
        return (
            "🟢 **You're on duty.** Staff pings for tickets now come to you (and anyone else on duty) "
            f"instead of the whole staff role. Your shift ends by itself after {duty.MAX_SHIFT_HOURS} hours, "
            "or run `/duty` again to clock off."
        )
    return f"⚪ **You're off duty.** Shift length: **{duty.hours(minutes)}**. Thanks for helping out!"
