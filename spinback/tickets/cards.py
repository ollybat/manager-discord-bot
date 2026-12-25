"""What everything about a ticket looks like: the support panel, the card on top of a ticket, the notes in it, the
private messages to the player, the rating, the card in the log and the numbers.

Only looks. The code that sends these is in panel.py, service.py, tools.py and player_updates.py.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from typing import Any

import discord

from spinback.ai.player_memory import RECENT_DAYS, PlayerHistory
from spinback.brand.theme import BLUE, CYAN, MUTED, NAVY, SKY, YELLOW
from spinback.core.rce import day
from spinback.core.utils import DEFAULT_PRIORITY, PRIORITY_LABELS, issue_name, region_display, utcnow
from spinback.staff.stats import MONTH_WINDOW_DAYS, RECENT_WINDOW_DAYS, TicketStats, parse_time, row_value
from spinback.ui import kit
from spinback.ui.kit import Card

HANDOVER = "The AI helper asks for a person"
"""Over the message in which the AI helper calls staff. The saved chat looks for it."""

AI_NAME = "🤖 **AI helper**"
WELCOME = "Only you and staff can see this channel."
FROM_THE_FORM = "Added to the form"
"""What the AI helper and the saved chat recognise its answers, a ticket's first card and the player's files by."""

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


SHOWN_AS = {"In-game name:": "Gamertag / Console ID:"}
"""Questions that read differently on the card than on the form."""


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
    holder = row_value(row, "claimed_by")
    player = f"<@{row['owner_id']}>"
    who = (
        f"Claimed by <@{holder}>. Opened by {player}."
        if holder
        else f"Support staff will be with you shortly, {player}. Please be patient."
    )
    welcome = f"## {heading(row['issue'])}\n{who}"
    form = [
        [kit.divider(), f"**{SHOWN_AS.get(question, question)}**\n{kit.escape(answer)}"]
        for question, answer in answers(row_value(row, "details", ""))
    ]
    priority = row_value(row, "priority", DEFAULT_PRIORITY) or DEFAULT_PRIORITY
    opened = parse_time(row["opened_at"])
    small = [
        f"{region_display(row['region'])}, ticket `{row['ticket_id']}`"
        + (f", opened {kit.when(opened)}" if opened else "")
        + f". {WELCOME}"
    ]
    if ai:
        small.append("The AI helper answers first. Want a person? Press **Add staff**.")
    if asked and not holder:
        small.append(f"Called: {asked}")
    return Card(
        kit.section(welcome, logo) if logo else welcome,
        form,
        [kit.divider(), about] if about else None,
        [kit.divider(), f"**Priority:** {PRIORITY_LABELS.get(priority, priority.title())}"]
        if priority != DEFAULT_PRIORITY
        else None,
        [kit.divider(), state] if (state := _state(row, hours)) else None,
        kit.divider(),
        *buttons,
        "\n".join(f"-# {line}" for line in small),
        colour=YELLOW,
        timeout=None,
    )


def purchases_card(player: str, store: Any) -> Card:
    """What somebody bought in the store, for staff and for the player. `store` is a core.rce.StoreSummary."""
    orders = [
        f"**{kit.escape(order.items)}** for {order.money()}\n"
        + (f"Paid on {day(order.paid_at)}, " if order.paid_at else "")
        + (order.state() if order.paid_at else order.state().capitalize())
        + f". `{order.id}`"
        for order in store.orders
    ]
    facts = [f"**Gems:** {store.gems:,}", f"**VIP:** {store.vip_text().capitalize()}"]
    if store.waiting_for_payment:
        facts.append(f"**Not paid yet:** {kit.plural(store.waiting_for_payment, 'checkout')}")
    return Card(
        f"## 🛒 Purchases\nof {player}",
        kit.divider(),
        "\n\n".join(orders) or "Nothing bought in the store yet.",
        kit.divider(),
        "\n".join(facts),
    )


# ---------------------------------------------------------------- notes in the ticket


def note(words: str, *parts: Any, colour: discord.Colour = BLUE, timeout: float | None = kit.STAY) -> Card:
    """A small card in the chat of a ticket."""
    return Card(words, *parts, colour=colour, timeout=timeout)


def staff_answer(member: Any, words: str, small: str = "") -> Card:
    """An answer staff sent with a button, under their own name."""
    return note(
        kit.section(f"**{kit.escape(member.display_name)}**\n{words}", member.display_avatar.url),
        f"-# {small}" if small else None,
    )


def ai_answer(
    words: str, buttons: Any = None, *, first: bool = False, staff: bool = False, closing: bool = False
) -> Card:
    """An answer of the AI helper. `staff` when it called them, `closing` when the ticket closes now."""
    small = ""
    if closing:
        small = "Closing this ticket, as you asked."
    elif staff:
        small = "Staff were called and will answer here."
    elif first:
        small = "An AI wrote this. Keep typing if you need more, staff read along."
    return note(
        f"{AI_NAME}\n{words}",
        buttons,
        f"-# {small}" if small else None,
        colour=MUTED if closing else SKY if staff else CYAN,
        timeout=None,
    )


def ai_check_in(owner_id: int, buttons: Any = None) -> Card:
    """Some time after an answer: did it help?"""
    return note(
        f"### 👋 Did that fix it?\n<@{owner_id}>, you can close your ticket if it did. If not, write what's still "
        "wrong and the AI helper goes on.",
        buttons,
        colour=CYAN,
        timeout=None,
    )


def place_in_line(position: int) -> str:
    return "You're next in line" if position <= 1 else f"You're number {position} in line"


def queue_card(position: int, typical_minutes: float | None, *, dms: bool) -> Card:
    """The player's place in line, once a person has to look at the ticket."""
    lines = []
    if typical_minutes is not None and typical_minutes >= 1:
        lines.append(f"Staff usually take a ticket after about {kit.lasting(typical_minutes)}.")
    lines.append("You don't have to do anything. Add more details or screenshots here while you wait.")
    if dms:
        lines.append(
            "You get a private message when someone takes your ticket, so you can leave this channel."
        )
    return note(f"### 🕒 {place_in_line(position)}\n" + "\n".join(lines), colour=SKY)


def files_card(owner_id: int, shown: Sequence[str], others: Sequence[str], left_out: Sequence[str]) -> Card:
    """What the player added to the form. `shown` are names of pictures and clips, `others` of other files, and
    `left_out` says which ones are missing and why."""
    return note(
        f"### 📥 {FROM_THE_FORM}\nFrom <@{owner_id}>",
        kit.pictures(*(f"attachment://{name}" for name in shown)),
        *(kit.file(name) for name in others),
        "\n".join([*left_out, "Post what's missing here yourself, please."]) if left_out else None,
    )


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


def taken_card(name: str, url: str) -> Card:
    """Somebody from staff took the player's ticket."""
    return Card(
        f"### ✋ {kit.escape(name)} has your ticket\nThey answer you there. You get a message here when they do.",
        kit.row(open_ticket(url)),
        timeout=None,
    )


def answered_card(name: str, words: str, url: str) -> Card:
    """Staff answered while the player was away. `words` is the start of the answer, nothing for only a file."""
    said = kit.quote(words) if words else "They sent a picture or a file."
    return Card(
        f"### 💬 {kit.escape(name)} answered in your ticket\n{said}",
        kit.row(open_ticket(url, "Answer in your ticket")),
        timeout=None,
    )


def still_there_card(
    row: Any, silent: str, closes: datetime, buttons: Iterable[discord.ui.Item], *, mention: str = ""
) -> Card:
    """Asks the player of a quiet ticket whether it can go. `mention` when it is asked in the ticket itself."""
    return Card(
        f"### 🕒 Do you still need help?\n{f'{mention}, nobody' if mention else 'Nobody'} has written in "
        f"{'this ticket' if mention else 'your ticket'} for {silent}. It closes {kit.when(closes)}, unless you "
        "want to keep it.",
        f"**Ticket:** {heading(row['issue'])} `{row['ticket_id']}`",
        kit.row(*buttons),
        colour=SKY,
        timeout=None,
    )


def rating_block(stars: Iterable[discord.ui.Item]) -> list[Any]:
    return [
        "### ⭐ How did we do?\nPress a star: 1 is poor, 5 is great. Staff can see your rating.",
        kit.row(*stars),
    ]


def rating_card(stars: Iterable[discord.ui.Item] = ()) -> Card:
    """Asks for a rating without anything else around it."""
    return Card(*rating_block(stars), timeout=None)


def thanks_card(score: int, more: discord.ui.Item) -> Card:
    """After pressing a star."""
    return Card(
        f"### {'⭐' * score} Thank you!\nPress another star to change it. Want to say more? Staff read every word.",
        kit.row(more),
        timeout=900,
    )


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


def can_close_card(owner_id: int, member: Any, why: str, buttons: Any) -> Card:
    """Staff think the ticket is solved, and ask the player."""
    return note(
        f"### 🔒 Can this ticket be closed?\n<@{owner_id}>, {member.mention} thinks it's solved.\n"
        f"**Why:** {kit.escape(kit.clip(why, 500))}",
        buttons,
        colour=SKY,
        timeout=None,
    )


def chat_card(channel: Any, filename: str) -> Card:
    """The chat of an open ticket as a file, for staff."""
    return Card(f"### 📄 The chat so far\nOf {channel.mention}. The ticket stays open.", kit.file(filename))


def copy_card(row: Any, filename: str, *, here: bool = False) -> Card:
    """The chat so far, for the player. `here` when it couldn't go to their private messages."""
    return Card(
        f"### 📄 Your copy of the chat\n**Ticket:** {heading(row['issue'])} `{row['ticket_id']}`",
        "I can't write to you in private, so here it is. Only you can see this." if here else None,
        kit.file(filename),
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


def rated_card(row: Any, score: int | None, comment: str = "", *, low: bool = False) -> Card:
    """What a player thought of it, for staff: a low rating, or something they wrote."""
    holder = row_value(row, "claimed_by") or row_value(row, "closed_by")
    reason = row_value(row, "close_reason")
    title = "⚠️ A low rating" if low else "💬 A player said something"
    return Card(
        f"### {title}" + (f"\n{'⭐' * score} {score} out of 5" if score else ""),
        kit.quote(comment) or None,
        f"**Ticket:** {heading(row['issue'])} `{row['ticket_id']}`\n**Player:** <@{row['owner_id']}>\n"
        f"**Handled by:** {f'<@{holder}>' if holder else 'nobody'}"
        + (f"\n**Closed with:** {kit.escape(reason)}" if reason else ""),
        "-# The whole chat is in this channel. Search for the ticket's number." if low else None,
        colour=NAVY if low else BLUE,
        timeout=None,
    )


def note_lines(rows: Sequence[Any], room: int = 3500) -> str:
    """The notes staff wrote about a ticket, newest first: as many as there's room for."""
    found: list[str] = []
    for number, row in enumerate(rows):
        try:
            words = json.loads(row_value(row, "metadata", "") or "{}").get("note")
        except (AttributeError, TypeError, ValueError):
            words = ""
        written = parse_time(row_value(row, "created_at"))
        if not words:
            continue
        note = f"<@{row['actor_id']}>{f' {kit.when(written)}' if written else ''}\n{kit.quote(words)}"
        room -= len(note)
        if room < 0:
            found.append(f"-# {kit.plural(len(rows) - number, 'older note')} not shown.")
            break
        found.append(note)
    return "\n".join(found)


def history_lines(past: PlayerHistory) -> str:
    """The player's earlier tickets: what each was about, how it ended, who handled it, and what staff noted."""
    if not past:
        return "This is their first ticket."
    found = [f"{kit.plural(past.total, 'earlier ticket')}, {past.recent} in the last {RECENT_DAYS} days."]
    for one in past.tickets:
        opened = parse_time(one.opened_at)
        still = one.status in {"open", "close_requested"}
        lines = [
            f"**{heading(one.issue)}**{f' {kit.when(opened)}' if opened else ''}, `{one.ticket_id}`",
            "Still open"
            if still
            else f"**Closed with:** {kit.escape(kit.clip(one.close_reason or 'no reason', 160))}",
        ]
        if one.claimed_by:
            lines.append(
                f"**Handled by:** <@{one.claimed_by}>"
                + (f", rated {'⭐' * int(one.score)}" if one.score else "")
            )
        if one.ai_summary:
            lines.append(f"🧠 {kit.clip(one.ai_summary, 200)}")
        if one.staff_note:
            lines.append(f"📝 {kit.clip(one.staff_note, 200)}")
        found.append("\n".join(lines))
    return "\n\n".join(found)


def _took(minutes: float | None) -> str:
    return f"about {kit.lasting(minutes)}" if minutes is not None else "not enough tickets yet"


def stats_parts(stats: TicketStats) -> list[Any]:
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
    return [
        now if stats.open_total else "Nothing is open right now.",
        kit.divider(),
        f"**Closed in {RECENT_WINDOW_DAYS} days:** {stats.closed_recent}\n"
        f"**Closed in {MONTH_WINDOW_DAYS} days:** {stats.closed_month}\n"
        f"**Until someone takes it:** {_took(stats.average_claim_minutes)}\n"
        f"**Until it's closed:** {_took(stats.average_close_minutes)}\n{rating}",
        [kit.divider(), f"### 🏆 Most tickets taken\n{takers}"] if takers else None,
    ]


def stats_card(stats: TicketStats) -> Card:
    return Card(kit.banner("numbers", "## 🎫 Support numbers"), *stats_parts(stats))
