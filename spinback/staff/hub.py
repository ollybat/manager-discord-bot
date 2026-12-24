"""/staffhub, /duty and /staffboard: one private panel with what staff need before they pick up work.

Who waits and for how long, the tickets you have, reports, who is on duty, what the AI helper did today, and how the
week went.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from spinback.ai.learning import gap_lines, knowledge_gaps
from spinback.core.utils import utcnow
from spinback.staff import duty, leaderboard, reports, stats, weekly_report
from spinback.staff.members import Activity, MemberPages
from spinback.staff.stats import timestamp_marker
from spinback.tickets.cards import stats_parts
from spinback.tickets.queue import OpenTickets
from spinback.ui import kit
from spinback.ui.panel import Panel

PRIORITY_EMOJI = {"urgent": "🔴", "high": "🟠", "normal": "🔵", "low": "⚪"}


def _when(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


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


def duty_line(on: bool, minutes: int) -> str:
    if on:
        return kit.done(
            "You're on duty",
            f"Tickets ping you now. It ends by itself after {duty.MAX_SHIFT_HOURS} hours.",
        )
    return kit.done("You're off duty", f"That was {kit.lasting(minutes)}. Thank you!")


class StaffHub(Panel):
    """/staffhub, /duty and /staffboard."""

    def __init__(self, bot: Any, guild: Any, member: Any) -> None:
        self.bot, self.guild, self.member = bot, guild, member
        self.report: tuple[Any, str] | None = None  # the week, with what the AI wrote about it
        super().__init__()

    def home(self) -> kit.Card:
        now = utcnow()
        data = collect(self.bot.database, self.bot.tickets, self.guild.id, self.member.id, now)
        waiting = [(since, row) for since, row in data.waiting]
        there = {row["ticket_id"] for _since, row in waiting}
        hot = [row for row in data.hot if row["ticket_id"] not in there]
        reported = len(reports.waiting(self.bot.database, self.guild.id))

        async def picked(interaction: Any, values: list[str]) -> None:
            pages = {
                "board": self.go(self.board),
                "week": self.go(self.week),
                "numbers": self.go(self.numbers),
                "gaps": self.go(self.gaps),
                "member": self.opens(lambda: MemberPages(self.bot, self.guild, self.member)),
                "staff": self.opens(lambda: Activity(self.bot, self.guild)),
            }
            await pages[values[0]](interaction)

        return self.card(
            "## 👥 Staff hub",
            self._about(data),
            _some("Waiting the longest", [_ticket(row, now, since) for since, row in waiting], 6),
            _some("Urgent, and somebody has it", [_ticket(row, now) for row in hot], 5),
            _some("Yours", [_ticket(row, now) for row in data.mine], 6),
            kit.divider(),
            kit.section(
                f"**{kit.plural(reported, 'report')}** {'waits' if reported == 1 else 'wait'} for an answer",
                kit.button("Reports", self.go(self.reported), emoji="🚨", style="blue"),
            )
            if reported
            else None,
            kit.section(f"**On duty**\n{self._who(data.on_duty[:5])}", self._duty_button(data.on_duty)),
            kit.divider(),
            f"**The AI helper today:** {kit.plural(data.ai_replies, 'answer')}, {data.ai_closed} solved, "
            f"{data.ai_handovers} passed on to staff\n**Rating this week:** "
            + (
                f"{data.rating_average:.1f} out of 5, from {kit.plural(data.rating_count, 'player')}"
                if data.rating_count
                else "no ratings yet"
            ),
            kit.menu(
                "Open a page",
                [
                    ("Staff board", "board", "Who did what in the last 7 days", "🏆"),
                    ("This week", "week", "The last 7 days, and what players needed", "📅"),
                    ("Support numbers", "numbers", "What's open and how quick you are", "📈"),
                    ("What the AI helper didn't know", "gaps", "", "❓"),
                    ("Look somebody up", "member", "Who they are, and warning or banning them", "🔎"),
                    ("What staff did", "staff", "Warnings, time-outs, kicks and bans", "🛡️"),
                ],
                picked,
            ),
            kit.row(
                kit.button(
                    "Open tickets",
                    self.opens(lambda: OpenTickets(self.bot.tickets, self.guild, self.member)),
                    emoji="🎫",
                    style="blue",
                ),
                kit.button("Refresh", self.go(self.home), emoji="🔄"),
            ),
            banner="staffhub",
        )

    @staticmethod
    def _about(data: HubData) -> str:
        if not data.open_count:
            return "Nothing is open right now. 🎉"
        one = data.open_count == 1
        said = f"**{kit.plural(data.open_count, 'ticket')} {'is' if one else 'are'} open**"
        count = len(data.waiting)
        said += (
            f", {count} {'waits' if count == 1 else 'wait'} for staff"
            if count
            else ", nobody waits for staff"
        )
        return said + (
            f" and {len(data.mine)} {'is' if len(data.mine) == 1 else 'are'} yours." if data.mine else "."
        )

    # ---------------------------------------------------------------- on duty

    @staticmethod
    def _who(on: list[tuple[int, datetime]]) -> str:
        if not on:
            return "Nobody is on duty, so tickets ping every staff role."
        return "\n".join(f"<@{user}>, since {kit.when(since, 't')}" for user, since in on)

    def _duty_button(self, on: list[tuple[int, datetime]]) -> kit.Button:
        mine = any(user == self.member.id for user, _since in on)
        return kit.button(
            "Go off duty" if mine else "Go on duty", self.do(self.switch), style="grey" if mine else "green"
        )

    async def switch(self, _interaction: Any) -> str:
        return duty_line(*duty.toggle(self.bot.database, self.guild.id, self.member.id))

    def shifts(self) -> kit.Card:
        on = duty.on_duty(self.bot.database, self.guild.id)
        return self.card(
            "## 👥 On duty",
            "While somebody is on duty, tickets ping them and not the whole staff.",
            self._who(on),
            kit.row(self._duty_button(on), kit.button("Staff hub", self.go(self.home), emoji="👥")),
        )

    # ---------------------------------------------------------------- reports

    def reported(self) -> kit.Card:
        waiting = reports.waiting(self.bot.database, self.guild.id)
        shown, turning = self.paged(waiting, 5)

        async def picked(interaction: Any, values: list[str]) -> None:
            row = next((row for row in waiting if str(row["report_id"]) == values[0]), None)

            async def sent(press: Any, given: dict[str, Any]) -> str:
                await reports.settle(self.bot, self.guild, press.user, int(values[0]), given["words"])
                return kit.done("Handled")

            await interaction.response.send_modal(reports.handled_form(self.guild, row, self.do(sent)))

        def lines(row: Any) -> str:
            where = f"https://discord.com/channels/{self.guild.id}/{row['channel_id']}/{row['message_id']}"
            return (
                f"**Report {row['report_id']}** about <@{row['target_id']}>, "
                f"{timestamp_marker(row['created_at'])}. [Open it]({where})\n"
                + kit.quote(kit.escape(kit.clip(" ".join(row["words"].split()), 200)))
            )

        return self.card(
            "## 🚨 Reports",
            [[lines(row), kit.gap()] for row in shown] if shown else "No report waits for an answer. 🎉",
            kit.menu(
                "Which one did you handle?",
                [(f"Report {row['report_id']}", row["report_id"], row["words"]) for row in shown],
                picked,
            ),
            turning,
            self.back(),
            banner="reports",
        )

    # ---------------------------------------------------------------- how it goes

    def board(self) -> kit.Card:
        me = self.bot.user
        rows = leaderboard.collect(self.bot.database, self.guild.id, ignore={me.id} if me else None)
        team = sum(row.closed for row in rows)
        return self.card(
            "## 🏆 Staff board",
            f"**The last 7 days:** {kit.plural(team, 'ticket')} closed by staff"
            if rows
            else "Nobody did anything in the last 7 days. Take a ticket and you're on the board.",
            "\n".join(leaderboard.lines(rows, self.member.id)) or None,
            "-# Closing counts the most, then taking one. Good ratings and time on duty help too."
            if rows
            else None,
            kit.row(kit.button("Staff hub", self.go(self.home), emoji="👥")),
            banner="topstaff",
        )

    async def week(self) -> kit.Card:
        if self.report is None:
            self.report = await weekly_report.look(self.bot.database, self.bot.assistant, self.guild.id)
        return self.card(
            "## 📅 This week", *weekly_report.parts(*self.report), kit.divider(), self.back(), banner="weekly"
        )

    def numbers(self) -> kit.Card:
        found = stats_parts(stats.collect(self.bot.database, self.guild.id))
        return self.card("## 📈 Support numbers", *found, kit.divider(), self.back(), banner="numbers")

    def gaps(self) -> kit.Card:
        found = knowledge_gaps(self.bot.database, self.guild.id, days=30, limit=15)
        return self.card(
            "## ❓ What the AI helper didn't know",
            *gap_parts(found),
            self.back(),
        )


def gap_parts(found: list[tuple[str, int]]) -> list[Any]:
    """What players asked in the last 30 days that the AI had no answer to."""
    if not found:
        return ["It had an answer to every question in the last 30 days. 🎉"]
    return [
        "What players asked in the last 30 days:",
        gap_lines(found),
        "Write a saved reply for one, and it knows it in the next ticket: "
        "**Staff tools** under a ticket, then **Saved replies**.",
    ]


def _ticket(row: Any, now: datetime, since: datetime | None = None) -> str:
    began = since or _when(row["opened_at"]) or now
    return f"- {PRIORITY_EMOJI.get(str(row['priority'] or 'normal'), '🔵')} <#{row['channel_id']}>, " + (
        f"waits {kit.lasting((now - began).total_seconds() / 60)}"
        if since
        else f"open for {kit.lasting((now - began).total_seconds() / 60)}"
    )


def _some(heading: str, lines: list[str], most: int) -> str | None:
    if not lines:
        return None
    more = f"\n-# And {len(lines) - most} more" if len(lines) > most else ""
    return f"**{heading}**\n" + "\n".join(lines[:most]) + more
