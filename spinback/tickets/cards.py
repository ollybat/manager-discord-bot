"""What everything about a ticket looks like: the support panel, the card on top of a ticket, the notes in it, the
private messages to the player, the rating, the card in the log and the numbers.

Only looks. The code that sends these is in panel.py, service.py, tools.py and player_updates.py.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

import discord

from spinback.brand.theme import BLUE, MUTED, SKY
from spinback.core.utils import DEFAULT_PRIORITY, PRIORITY_LABELS, issue_name, region_display, utcnow
from spinback.staff.stats import MONTH_WINDOW_DAYS, RECENT_WINDOW_DAYS, TicketStats, parse_time, row_value
from spinback.ui import kit
from spinback.ui.kit import Card

TOPICS = (
    ("ingame", "🎮", "In-game", "Raids, reports, bugs, teleports"),
    ("billing", "🛒", "Billing", "The store, VIP, queue skips, ranks, packs, gems"),
    ("bounty", "🏆", "Bounty claims", "Claim the prize of a bounty raid, with your clips"),
    ("general", "🎫", "General", "Clans, linking, appeals and anything else"),
)
"""What a ticket can be about: the name it is saved under, an emoji, and the two lines on the support panel."""

MARKS = {key: emoji for key, emoji, _name, _about in TOPICS} | {
    "base": "🏠",
    "clan": "🛡️",
    "shop": "🛒",
    "raid": "💥",
    "bug": "🛠️",
    "reimburse": "🎒",
}


def heading(issue: str) -> str:
    """'🛒 Billing'"""
    return f"{MARKS.get(issue, '🎫')} {issue_name(issue)}"


# ---------------------------------------------------------------- the support panel


def support_panel(invite: str, picked: kit.Picked | None) -> Card:
    """The panel in the support channel. It stays there for months, so it doesn't dress up for a holiday."""
    invite = re.sub(r"^https?://(www\.)?", "", invite or "").rstrip("/")
    return Card(
        kit.banner("tickets", "## 🎫 SpinBack support", plain=True),
        "Need a hand? Pick what it's about and fill in the short form. A private ticket opens that only you and "
        "staff can see.",
        kit.divider(),
        "\n\n".join(f"**{emoji} {name}**\n{about}" for _key, emoji, name, about in TOPICS),
        kit.divider(),
        kit.menu(
            "What's it about?",
            [(name, key, about, emoji) for key, emoji, name, about in TOPICS],
            picked,
            id="spinback:ticket:type",
        ),
        "-# Answers come quickest during the day." + (f" Our Discord: {invite}" if invite else ""),
        colour=SKY,
        timeout=None,
    )


# ---------------------------------------------------------------- the card on top of a ticket


def answers(details: str | None) -> list[tuple[str, str]]:
    """The filled-in form as (question, answer): "In-game name: Kestrel" and "What's wrong? Nothing came".

    A line that starts with a space belongs to the answer above it. The form used to be saved with an emoji in front
    of every line; tickets from then are read too.
    """
    found: list[tuple[str, str]] = []
    for raw in (details or "").splitlines():
        line = raw.lstrip("🎮❓📝\ufe0f ").strip()
        if not line:
            continue
        marked = raw[0] in "🎮❓📝"
        named = re.match(r"([^:?]{1,60}[:?])\s+(.+)", line)
        if raw.startswith(" ") and found:
            found[-1] = (found[-1][0], f"{found[-1][1]}\n{line}")
        elif named and "http" not in named[1]:
            found.append((named[1], named[2]))
        elif found and not marked:
            found[-1] = (found[-1][0], f"{found[-1][1]} {line}")
        else:
            found.append(("" if marked else "What happened:", line))
    return found


def quiet(last_activity_at: Any, hours: float, owner_left: bool = False) -> str:
    """🟢 someone wrote lately, 🟡 nobody has for `hours`, 🔴 for twice as long, or the player has left."""
    last = parse_time(last_activity_at)
    waited = (utcnow() - last).total_seconds() / 3600 if last else 0
    if owner_left or waited >= 2 * hours:
        return "🔴"
    return "🟡" if waited >= hours else "🟢"


def _state(row: Any, hours: float) -> str | None:
    """The line that says something is about to happen to the ticket. Most of the time there is none."""
    if row["status"] == "close_requested":
        return "✅ **The player is done.** This ticket is ready to close."
    if row_value(row, "owner_left"):
        return "🔴 **The player left the server.** Staff can close this ticket."
    closes = parse_time(row_value(row, "auto_close_at"))
    if closes:
        return f"🔴 **Closes {kit.when(closes)}**, unless someone writes here."
    colour = quiet(row["last_activity_at"], hours)
    last = parse_time(row["last_activity_at"])
    if colour == "🟢" or last is None:
        return None
    return f"{colour} **Quiet.** The last message was {kit.when(last)}."


def ticket_card(
    row: Any,
    *,
    hours: float = 24,
    about: str = "",
    ai: bool = False,
    asked: str = "",
    logo: str = "",
    buttons: Sequence[Any] = (),
) -> Card:
    """The first message in a ticket. It is drawn again whenever something about the ticket changes.

    `about` is what the game bot knows about the player, `asked` the roles or people that were called, `logo` the web
    address of the server's own picture, `buttons` the rows under it.
    """
    welcome = (
        f"## {heading(row['issue'])}\n<@{row['owner_id']}>, welcome! Only you and staff can see this channel. "
        "Add screenshots or clips here, they help us sort it faster."
    )
    form = "\n".join(
        f"**{question}** {kit.escape(answer)}" if question else kit.escape(answer)
        for question, answer in answers(row_value(row, "details", ""))
    )
    holder = row_value(row, "claimed_by")
    priority = row_value(row, "priority", DEFAULT_PRIORITY) or DEFAULT_PRIORITY
    opened = parse_time(row["opened_at"])
    return Card(
        kit.banner("ticket", None),
        kit.section(welcome, logo) if logo else welcome,
        [kit.divider(), form] if form else None,
        about or None,
        kit.divider(),
        f"**Handled by:** {f'<@{holder}>' if holder else 'nobody yet' + (f', asked {asked}' if asked else '')}\n"
        f"**Priority:** {PRIORITY_LABELS.get(priority, priority.title())}",
        _state(row, hours),
        "🤖 **The AI helper answers first.** It sorts out quick questions and collects what staff need. A person "
        "reads every ticket too."
        if ai
        else None,
        [kit.divider(), "Need a person? Press **Get staff**. All done? Press **Close**.", *buttons]
        if buttons
        else None,
        f"-# {region_display(row['region'])}, ticket `{row['ticket_id']}`"
        + (f", opened {kit.when(opened)}" if opened else ""),
        timeout=None,
    )


# ---------------------------------------------------------------- notes in the ticket


def note(words: str, *parts: Any, colour: discord.Colour = BLUE, timeout: float | None = kit.STAY) -> Card:
    """A small card in the chat of a ticket, without the brand under it."""
    return Card(words, *parts, colour=colour, timeout=timeout, signed=False)


def queue_card(position: int, waiting: int, typical_minutes: float | None, *, dms: bool) -> Card:
    """The player's place in line, once a person has to look at the ticket."""
    title = "You're next in line" if position <= 1 else f"You're number {position} in line"
    lines = []
    if typical_minutes is not None and typical_minutes >= 1:
        lines.append(f"Staff usually take a ticket after about {kit.lasting(typical_minutes)}.")
    lines.append("You don't have to do anything. Add more details or screenshots here while you wait.")
    if dms:
        lines.append(
            "You get a private message when someone takes your ticket, so you can leave this channel."
        )
    return note(f"### 🕒 {title}\n" + "\n".join(lines), colour=SKY)


def staff_call(asked: str, title: str, more: str = "", *, summary: str = "", priority: str = "") -> Card:
    """Calls staff to a ticket: who, what for, and what the AI already found out."""
    facts = []
    if summary:
        facts.append(f"**What it's about:** {summary}")
    if priority in PRIORITY_LABELS:
        facts.append(f"**Priority:** {PRIORITY_LABELS[priority]}")
    return note(
        f"### 📣 {title}\n{asked}" + (f"\n{more}" if more else ""),
        [kit.divider(), "\n".join(facts)] if facts else None,
        colour=SKY,
    )


def goodbye_card(by: str, closes: datetime | None = None, keep: discord.ui.Item | None = None) -> Card:
    """The ticket is about to close. `by`: "player", "staff" or "ai"."""
    title, words = {
        "player": ("👋 Closing your ticket", "Thanks for reaching out, and good luck out there!"),
        "staff": ("🔒 Closing this ticket", "Staff asked for it."),
    }.get(by, ("🔒 Closing this ticket", ""))
    if closes is not None:
        words += f"\nIt closes {kit.when(closes)}. Press **Keep it open** if that's a mistake."
    return note(f"### {title}\n{words}".strip(), kit.row(keep), colour=MUTED, timeout=120)


# ---------------------------------------------------------------- private messages to the player


def open_ticket(url: str, label: str = "Open your ticket") -> discord.ui.Button:
    return kit.link(label, url)


def rating_block(stars: Iterable[discord.ui.Item]) -> list[Any]:
    return [
        "### ⭐ How did we do?\nPress a star: 1 is poor, 5 is great. Staff can see your rating.",
        kit.row(*stars),
    ]


def rating_card(stars: Iterable[discord.ui.Item] = ()) -> Card:
    """Asks for a rating without anything else around it."""
    return Card(*rating_block(stars), timeout=None)


def closed_card(
    row: Any, reason: str, filename: str = "", *, server: str = "", stars: Iterable[discord.ui.Item] = ()
) -> Card:
    """What the player gets when their ticket is closed: why, their copy of the chat, and the stars."""
    stars = list(stars)
    return Card(
        kit.banner("closed", "## 🔒 Your ticket is closed"),
        f"**Ticket:** {heading(row['issue'])} `{row['ticket_id']}`"
        + (f"\n**Server:** {kit.escape(server)}" if server else "")
        + (f"\n**Why:** {kit.escape(reason)}" if reason else ""),
        ["Here is your copy of the chat.", kit.file(filename)] if filename else None,
        [kit.divider(), *rating_block(stars)] if stars else None,
        "-# Need more help? Open a new ticket any time.",
        colour=MUTED,
        timeout=None,
    )


# ---------------------------------------------------------------- for staff


def archive_card(row: Any, closer: Any, reason: str, filename: str = "") -> Card:
    """The card in the log channel, with the chat as a file on it."""
    holder = row_value(row, "claimed_by")
    opened = parse_time(row_value(row, "opened_at"))
    priority = row_value(row, "priority", DEFAULT_PRIORITY) or DEFAULT_PRIORITY
    lines = [
        f"**Ticket:** `{row['ticket_id']}`",
        f"**Player:** <@{row['owner_id']}>",
        f"**Handled by:** {f'<@{holder}>' if holder else 'nobody'}",
        f"**Closed by:** {closer.mention}",
        f"**Why:** {kit.escape(reason)}",
        f"**Region:** {region_display(row['region'])}",
        f"**Priority:** {PRIORITY_LABELS.get(priority, priority.title())}",
    ]
    if opened:
        lines.append(f"**Open for:** {kit.lasting((utcnow() - opened).total_seconds() / 60)}")
    return Card(
        f"## 🔒 Ticket closed: {issue_name(row['issue'])}",
        "\n".join(lines),
        kit.file(filename) if filename else None,
        colour=MUTED,
        timeout=None,
    )


def _took(minutes: float | None) -> str:
    return f"about {kit.lasting(minutes)}" if minutes is not None else "not enough tickets yet"


def stats_card(guild: Any, stats: TicketStats) -> Card:
    """The numbers: what's open, what was closed, how quick staff are, and what players thought of it."""
    now = (
        f"**Open now:** {stats.open_total}\n**Nobody on it:** {stats.unclaimed}\n"
        f"**Someone on it:** {stats.claimed}\n**Ready to close:** {stats.close_requested}"
    )
    split = [
        "**By region:** " + ", ".join(f"{region} {count}" for region, count in stats.regions),
        "**By priority:** "
        + ", ".join(
            f"{PRIORITY_LABELS.get(name, name.title())} {count}" for name, count in stats.priorities if count
        ),
    ]
    if stats.open_total:
        now += "\n" + "\n".join(line for line in split if not line.endswith("** "))
    takers = "\n".join(
        f"{place}. <@{user}>: {kit.plural(count, 'ticket')}"
        + (f", after about {kit.lasting(minutes)}" if minutes is not None else "")
        for place, (user, count, minutes) in enumerate(stats.top_claimers, 1)
    )
    rating = (
        f"**Rating:** {stats.rating_average:.1f} out of 5, from {kit.plural(stats.rating_count, 'player')}"
        if stats.rating_average is not None
        else "**Rating:** No ratings yet. Players are asked when their ticket closes."
    )
    return Card(
        kit.banner("numbers", "## 🎫 Support numbers"),
        now if stats.open_total else "Nothing is open right now.",
        kit.divider(),
        f"**Closed in {RECENT_WINDOW_DAYS} days:** {stats.closed_recent}\n"
        f"**Closed in {MONTH_WINDOW_DAYS} days:** {stats.closed_month}\n"
        f"**Until someone takes it:** {_took(stats.average_claim_minutes)}\n"
        f"**Until it's closed:** {_took(stats.average_close_minutes)}\n{rating}",
        [kit.divider(), f"### 🏆 Most tickets taken\n{takers}"] if takers else None,
    )
