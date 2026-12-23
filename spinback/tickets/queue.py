"""The open tickets of a server: `/ticket list` for staff, and `!mytickets` for the ones a member of staff has."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from spinback.core.utils import DEFAULT_PRIORITY, PRIORITY_LABELS, utcnow
from spinback.staff.stats import row_value, sort_open_queue
from spinback.tickets import reply_tracker
from spinback.ui import kit
from spinback.ui.panel import Panel

PAGE = 10


def _mark(row: Any) -> str:
    """The priority as a dot, the same one that stands in front of the channel's name."""
    return PRIORITY_LABELS[row_value(row, "priority") or DEFAULT_PRIORITY].split(" ", 1)[0]


def _waits(since: datetime) -> str:
    return f"**waiting for {kit.lasting((utcnow() - since).total_seconds() / 60)}**"


class OpenTickets(Panel):
    """Every open ticket, the most urgent ones first. Staff can look at only their own, or the ones nobody has."""

    def __init__(self, service: Any, guild: Any, member: Any) -> None:
        self.service, self.guild, self.member = service, guild, member
        self.filter, self.number = "all", 0
        super().__init__()

    def waiting_since(self, row: Any) -> datetime | None:
        """Since when the player waits for a person."""
        if row["claimed_by"]:
            return reply_tracker.waiting_since(self.service.db, row["ticket_id"])
        return self.service.waiting_since(row)

    def line(self, row: Any) -> str:
        since, holder = self.waiting_since(row), row["claimed_by"]
        if row["status"] == "close_requested":
            state = "can be closed"
        elif since is not None:
            state = _waits(since)
        else:
            state = "answered" if holder else "the AI helper answers"
        return (
            f"{_mark(row)} <#{row['channel_id']}>: {f'<@{holder}>' if holder else '**nobody yet**'}, {state}"
        )

    def _look(self, name: str, label: str) -> kit.Button:
        async def pressed(interaction: Any) -> None:
            self.filter, self.number = name, 0
            await self.show(interaction)

        return kit.button(label, pressed, style="blue" if self.filter == name else "grey")

    def _turn(self, label: str, step: int, off: bool) -> kit.Button:
        async def pressed(interaction: Any) -> None:
            self.number += step
            await self.show(interaction)

        return kit.button(label, pressed, off=off, emoji="◀️" if step < 0 else "▶️")

    def home(self) -> kit.Card:
        rows = sort_open_queue(self.service.db.open_tickets(self.guild.id))
        free = [row for row in rows if not row["claimed_by"]]
        waiting = sum(1 for row in rows if self.waiting_since(row) is not None)
        shown = {
            "all": rows,
            "free": free,
            "mine": [row for row in rows if row["claimed_by"] == self.member.id],
        }[self.filter]
        pages = max(1, -(-len(shown) // PAGE))
        self.number = min(self.number, pages - 1)
        here = shown[self.number * PAGE : (self.number + 1) * PAGE]
        about = f"**{len(rows)} open.**"
        if free:
            about += f" Nobody has {'it' if len(rows) == 1 else f'{len(free)} of them'} yet."
        if waiting:
            about += f" {kit.plural(waiting, 'player waits', 'players wait')} for an answer."
        nothing = {
            "all": "Nothing is open right now. 🎉",
            "free": "Somebody has every open ticket. 🎉",
            "mine": "You don't have any open tickets.",
        }
        return self.card(
            "## 🎫 Open tickets",
            about if rows else None,
            kit.divider(),
            "\n".join(map(self.line, here)) or nothing[self.filter],
            kit.divider(),
            kit.row(
                self._look("all", "All"),
                self._look("free", "Nobody has them"),
                self._look("mine", "Mine"),
            )
            if rows
            else None,
            [
                kit.row(
                    self._turn("Previous", -1, self.number == 0),
                    self._turn("Next", 1, self.number == pages - 1),
                ),
                f"-# Page {self.number + 1} of {pages}",
            ]
            if pages > 1
            else None,
        )


def my_tickets(database: Any, guild_id: int, user_id: int) -> kit.Card:
    """The open tickets one member of staff has. Players who wait for them come first, the longest wait on top."""
    waiting, answered = [], []
    for row in sort_open_queue(database.open_tickets(guild_id)):
        if row["claimed_by"] != user_id:
            continue
        since = reply_tracker.waiting_since(database, row["ticket_id"])
        if since is None:
            answered.append(f"{_mark(row)} <#{row['channel_id']}>, answered")
        else:
            waiting.append((since, f"{_mark(row)} <#{row['channel_id']}>, {_waits(since)}"))
    lines = [line for _since, line in sorted(waiting)] + answered
    if not lines:
        about = "You don't have any open tickets. Press **Claim** in one, or answer in it, and it's yours."
    elif waiting:
        about = f"**{kit.plural(len(waiting), 'player waits', 'players wait')} for you.**"
    else:
        about = "Nobody waits for you."
    left_out = len(lines) - 25
    return kit.Card(
        "### 🎫 Your tickets",
        about,
        "\n".join(lines[:25]) or None,
        f"-# {left_out} more not shown." if left_out > 0 else None,
    )
