"""Writes a ticket's chat down as the plain text file that staff and the player keep.

The layout is the one the server's owner asked for: a boxed title, then TICKET OVERVIEW (server, channel, ticket,
owner, what it was about, who claimed it, how it ended), TIMELINE & METRICS (opened, escalated, closed, how long,
message counts, how fast the bots answered), an ACTIVITY SUMMARY worked out from the messages, and the MESSAGE LOG with
one tree per message. Times are UK time. Files are linked, never read, so a ticket closes fast.

Every message is understood once (`understand`): who said it, the lines under it, and what it means for the summary.
That goes for the cards of tickets/cards.py and for the plain texts and embeds the bot used before them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, tzinfo
from typing import Any

from spinback.brand import icons
from spinback.brand.identity import BRAND_NAME
from spinback.core.reading import card_words, embed_words, staff_words, uploads
from spinback.core.utils import PRIORITY_LABELS, region_display
from spinback.tickets import cards
from spinback.ui.kit import unescape

try:
    from zoneinfo import ZoneInfo

    ZONE: tzinfo = ZoneInfo("Europe/London")
except Exception:  # No time zone data on this machine: fall back to UTC and say so.
    ZONE = UTC

WIDTH = 76
TOP = "╔" + "═" * (WIDTH - 2) + "╗"
BOTTOM = "╚" + "═" * (WIDTH - 2) + "╝"
DIVIDER = "─" * WIDTH
END = "═" * WIDTH
TITLE = "📋 SUPPORT TICKET TRANSCRIPT"
LABEL_WIDTH = 17
BOT_MARKER = " [BOT]"
UNKNOWN = "Unknown"
MAX_BODY = 4000
"""The longest text kept per message, as much as fits on a card."""
REPLY_WINDOW_SECONDS = 60
"""A bot message this soon after a member's message counts as an answer, for the average reply time."""

RECORD_FIELDS = (
    "closed_at",
    "claimed_by",
    "opened_at",
    "urgent_at",
    "closed_by",
    "close_reason",
    "owner_id",
    "ticket_id",
    "status",
    "issue",
    "region",
    "priority",
)
OLD_CALL = re.compile(r"^📣 .*? — (?P<notice>.+?)(?: \(ticket \*\*[^*]+\*\*\))?\.?$", re.S)
"""How staff were called before there were cards."""
WAITED = re.compile(r"waited ([^.]+?)(?: with nobody on it)?(?:\.|$)")

CALLS = {
    "The player asks for a person": "User asked for a person; staff were pinged.",
    "The player is done": "User said that the ticket can be closed.",
    "The player still needs help": "User still needed help; staff were pinged.",
    "The player wants their gamer tag unlinked": "User asked to unlink their gamer tag; staff were pinged.",
}
"""What the title of a call for staff (`notify_staff`) means for the summary. Two more are in `_call`."""
NOTES = (
    (re.compile(r"^✋ @(.+) is handling this ticket\.$"), "{} took the ticket."),
    (re.compile(r"^🔁 @(.+) gave this ticket to @(.+)\.$"), "{} gave the ticket to {}."),
    (re.compile(r"^↩️ @(.+?) handed this ticket back\."), "{} handed the ticket back."),
    (re.compile(r"^➕ @(.+) asked @(.+) to help in this ticket\.$"), "{} asked {} to help."),
    (re.compile(r"^➕ @(.+) added @(.+) to this ticket\.$"), "{} added {} to the ticket."),
)
"""The bot's own notes in a ticket (tickets/actions.py) that belong in the summary."""
NOT_SAVED = (
    "Support staff will be with you shortly",
    "Claimed by ",
    "Handled by:",
    "Priority:",
    "Need a person?",
    "🤖 The AI helper answers first.",
)
"""Lines of a ticket's first card that say nothing about the player's problem."""


def single_line(value: Any) -> str:
    """Collapse whitespace so a name or URL cannot break a column."""
    return " ".join(str(value).split())


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def format_timestamp(value: Any) -> str:
    """`Dec 21, 2026 at 5:55:38 PM` in UK time."""
    moment = _as_datetime(value)
    if moment is None:
        return UNKNOWN
    local = moment.astimezone(ZONE)
    hour = local.strftime("%I").lstrip("0") or "12"
    return f"{local.strftime('%b')} {local.day}, {local.year} at {hour}:{local.strftime('%M:%S %p')}"


def clock(value: Any) -> str:
    """`05:55:38 PM` in UK time, for the message log."""
    moment = _as_datetime(value)
    return moment.astimezone(ZONE).strftime("%I:%M:%S %p") if moment else "--:--:--"


def duration_text(seconds: float, *, short: bool = False) -> str:
    """`4 hours, 28 minutes, 39 seconds`, or `3h 46m` when short."""
    seconds = max(0, int(seconds))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if short:
        parts = [f"{days}d"] if days else []
        parts += [f"{hours}h"] if hours else []
        parts += [f"{minutes}m"] if minutes or not parts else []
        return " ".join(parts)
    named = [(days, "day"), (hours, "hour"), (minutes, "minute"), (secs, "second")]
    parts = [f"{n} {word}{'' if n == 1 else 's'}" for n, word in named if n]
    return ", ".join(parts) or "0 seconds"


def display_name(user: Any) -> str:
    """Return the best available name for a Discord user or member."""
    for attribute in ("display_name", "global_name", "name"):
        value = getattr(user, attribute, None)
        if isinstance(value, str) and value.strip():
            return single_line(value)
    return UNKNOWN


def server_tag(user: Any) -> str:
    """Return the member's four-character Discord server tag, when they have one."""
    tag = getattr(getattr(user, "primary_guild", None), "tag", None)
    return single_line(tag) if isinstance(tag, str) and tag.strip() else ""


def author_label(user: Any) -> str:
    """Name shown in a message header, with the bot marker or the member's server tag."""
    name = display_name(user)
    if getattr(user, "bot", False):
        return f"{name}{BOT_MARKER}"
    tag = server_tag(user)
    return f"{name} | {tag}" if tag else name


def record_value(record: Any, key: str) -> Any:
    """Read one column from a sqlite3.Row or dict without assuming the column exists."""
    if key not in RECORD_FIELDS or record is None:
        return None
    try:
        return record[key]
    except (IndexError, KeyError, TypeError):
        return None


def _member(guild: Any, user_id: Any) -> Any:
    text = str(user_id or "").strip()
    if guild is None or not text.isdigit():
        return None
    try:
        return guild.get_member(int(text))
    except (AttributeError, TypeError, ValueError):
        return None


def _person(guild: Any, user_id: Any, fallback: str, *, with_id: bool = False) -> str:
    member = _member(guild, user_id)
    if member is None:
        return f"{fallback} (ID: {user_id})" if with_id and str(user_id or "").isdigit() else fallback
    name = display_name(member)
    return f"{name} (ID: {member.id if getattr(member, 'id', None) else user_id})" if with_id else name


def _row(label: str, value: str) -> str:
    return f"• {label:<{LABEL_WIDTH}}{value}"


def _is_bot(message: Any) -> bool:
    return bool(getattr(getattr(message, "author", None), "bot", False))


def _same_user(a: Any, b: Any) -> bool:
    return a is not None and b is not None and getattr(a, "id", object()) == getattr(b, "id", None)


MENTION = re.compile(r"<(@[!&]?|#)(\d+)>")
TIME = re.compile(r"<t:(-?\d+)(?::[a-zA-Z])?>")
COMMAND = re.compile(r"</([^:>]+):\d+>")
EMOJI = re.compile(r"<a?(:\w+:)\d+>")
SIGNS = re.compile(r"^(?:#{1,3} |-# )|(?<!\\)\*\*|(?<!\\)`", re.M)
"""What makes words big, small, bold or code in Discord. In a text file it only gets in the way."""


def readable(text: str, message: Any, guild: Any) -> str:
    """Names instead of numbers for people, roles and channels, and times, commands and emoji written out."""
    people = {str(getattr(u, "id", "")): u for u in getattr(message, "mentions", None) or []}
    roles = {str(getattr(r, "id", "")): r for r in getattr(message, "role_mentions", None) or []}

    def name(match: re.Match) -> str:
        kind, ident = match.group(1), match.group(2)
        if kind == "#":
            found = getattr(guild, "get_channel", lambda _i: None)(int(ident)) if guild is not None else None
            return "#" + (single_line(getattr(found, "name", "")) or "channel") if found else "#channel"
        if kind == "@&":
            role = roles.get(ident) or (
                getattr(guild, "get_role", lambda _i: None)(int(ident)) if guild is not None else None
            )
            return "@" + (single_line(getattr(role, "name", "")) or "role")
        user = people.get(ident) or _member(guild, ident)
        return "@" + display_name(user) if user is not None else "@user"

    text = MENTION.sub(name, icons.plain(text))
    text = TIME.sub(lambda found: format_timestamp(datetime.fromtimestamp(int(found.group(1)), UTC)), text)
    return EMOJI.sub(r"\1", COMMAND.sub(r"/\1", text))


def on_card(text: str, message: Any, guild: Any) -> str:
    """The words on a card, without the signs for headings, bold and small print."""
    return unescape(SIGNS.sub("", readable(text, message, guild))).strip()


def _clip(text: str, limit: int = MAX_BODY) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _lines(text: str) -> list[str]:
    return [line for line in _clip(text).splitlines() if line.strip()]


def _box(kind: str, title: str, text: str) -> str:
    """`📦 [Card: Did that fix it?]` with the words under it."""
    return "\n".join([f"📦 [{kind}{f': {title}' if title else ''}]", *_lines(text)])


@dataclass
class Entry:
    """One message, understood."""

    who: str
    icon: str
    parts: list[str]
    at: datetime | None = None
    person: bool = False  # somebody wrote it, also when the bot posted it for them
    owner: bool = False
    asks_ai: bool = False
    ai: bool = False  # an answer of the AI helper
    other_bot: str = ""  # the name of another bot, like the one for the game server
    command: str = ""
    events: list[tuple[str, str]] = field(default_factory=list)
    """What it adds to the summary: a key, so that nothing is in there twice, and the words."""

    def says(self, key: str, words: str) -> None:
        self.events.append((key, words))


@dataclass
class Asked:
    """Who a message called: how many roles, or the names of the people."""

    roles: int
    people: str

    def __str__(self) -> str:
        if self.roles:
            return f"Pinged {self.roles} Staff Role{'' if self.roles == 1 else 's'}"
        return f"Pinged {self.people or 'staff'}"


def _asked(message: Any, words: str, guild: Any) -> Asked:
    """`words` is the line of a card with the pings; older messages have them in a list of their own."""
    roles = {str(getattr(role, "id", "")) for role in getattr(message, "role_mentions", None) or []}
    roles |= set(re.findall(r"<@&(\d+)>", words))
    people = [f"<@{found}>" for found in re.findall(r"<@!?(\d+)>", words)]
    return Asked(len(roles), readable(", ".join(people), message, guild))


def _call(entry: Entry, asked: Asked, title: str, more: str = "", facts: Iterable[str] = ()) -> None:
    """Staff were called: `title` says what for."""
    facts = list(facts)
    waited = WAITED.search(f"{title}. {more}")
    notice = f"{title}. {more}" if more else title
    icon, label = ("⏰", "SLA Reminder") if waited else ("📣", "Staff Alert")
    entry.parts += [f'{icon} {label}: {asked} — "{notice}"', *facts]
    if waited:
        how_long = re.sub(r"\bmin$", "minutes", waited[1])
        entry.says("sla", f"Ticket went unanswered for {how_long}, triggering an automated reminder.")
    elif title == cards.HANDOVER or "handed this ticket over" in title:
        about = next((fact.partition(": ")[2] for fact in facts if fact.startswith("What it's about: ")), "")
        done = "The AI helper handed the ticket over and re-pinged staff"
        entry.says("handover", f"{done}: {about.rstrip('.')}." if about else f"{done}.")
    elif title in CALLS:
        entry.says("handover" if "asks for a person" in title else title, CALLS[title])
    elif title == "The player is waiting for you":
        entry.says(title, f"User waited for an answer; {asked.people or 'staff'} got a reminder.")
    else:
        _opened(entry, asked)


def _opened(entry: Entry, asked: Asked) -> None:
    roles = f"{asked.roles} staff role{'' if asked.roles == 1 else 's'}" if asked.roles else ""
    entry.says("opened", f"User opened the ticket; bot notified {roles or asked.people or 'staff'}.")


def _own_card(entry: Entry, message: Any, words: str, guild: Any, called: str) -> None:
    """One of this bot's cards (tickets/cards.py). `called`: see `render`."""
    first, _, rest = words.partition("\n")
    title = on_card(first, message, guild)
    body = on_card(rest, message, guild)
    if cards.WELCOME in words:
        # A question stands above its answer on the card, and in front of it in the file.
        body = re.sub(r"^(\*\*[^*\n]+[:?]\*\*)\n", r"\1 ", rest, flags=re.M)
        body = on_card(body, message, guild)
        about = [line for line in body.splitlines() if cards.WELCOME not in line]
        small = [line[3:] for line in rest.splitlines() if line.startswith("-# ")]
        left_out = tuple(on_card(line, message, guild) for line in small) + NOT_SAVED
        kept = [line for line in about if line.strip() and not line.startswith(left_out)]
        entry.parts.append(_box("Ticket Card", title, "\n".join(kept)))
        asked = _asked(message, called, guild)
        if asked.roles or asked.people:
            entry.parts.append(f'📣 Staff Alert: {asked} — "A new ticket"')
        _opened(entry, asked)
    elif first.startswith(cards.AI_NAME):
        entry.ai = True
        answer = "\n".join(line for line in rest.splitlines() if not line.startswith("-# "))
        entry.parts.append("\n".join(["🤖 [AI Response]", *_lines(on_card(answer, message, guild))]))
    elif first.startswith("### 📣 "):
        after = body.partition("\n")[2]
        facts = [line for line in after.splitlines() if line.startswith(("What it's about: ", "Priority: "))]
        more = " ".join(line for line in after.splitlines() if line not in facts)
        asked = _asked(message, rest.partition("\n")[0], guild)
        _call(entry, asked, title.removeprefix("📣 "), more, facts)
    elif cards.FROM_THE_FORM in first:
        from_whom, _, more = body.partition("\n")
        entry.parts += [f"📥 {cards.FROM_THE_FORM} by {from_whom.removeprefix('From ')}", *_lines(more)]
    elif first.startswith("#"):
        entry.parts.append(_box("Card", title, body))
        if "Can this ticket be closed?" in first and (
            asked := re.search(r", @(.+) thinks it's solved", body)
        ):
            entry.says("ask-close", f"{asked[1]} asked whether the ticket can be closed.")
    else:
        entry.parts += _lines(on_card(words, message, guild))
        for note, event in NOTES:
            if found := note.match(title):
                entry.says(title, event.format(*found.groups()))


def understand(message: Any, guild: Any, me: Any, owner_id: str, called: str = "") -> Entry:
    """Who said a message, the lines under it, and what it means for the summary. `called`: see `render`."""
    author = getattr(message, "author", None)
    bot = _is_bot(message)
    own = bot and (me is None or _same_user(author, me))
    entry = Entry(
        author_label(author),
        "👤" if not bot else "🤖" if own else "⚙️",
        [],
        _as_datetime(getattr(message, "created_at", None)),
        person=not bot,
        owner=not bot and str(getattr(author, "id", "")) == owner_id,
        other_bot=display_name(author) if bot and not own else "",
    )
    content = str(getattr(message, "content", "") or "").strip()
    mentioned = list(getattr(message, "mentions", None) or [])
    old = OLD_CALL.match(content) if bot else None
    if old:
        _call(entry, _asked(message, content.partition(" — ")[0], guild), single_line(old.group("notice")))
        content = ""
    people = [u for u in mentioned if not getattr(u, "bot", False)]
    if people and bot and content and not re.sub(r"<@!?\d+>|[\s,]", "", content):
        entry.parts.append("Mentioned: " + ", ".join("@" + display_name(u) for u in people))
        content = ""
    if content:
        entry.parts += _clip(readable(content, message, guild)).splitlines()
    for box in getattr(message, "embeds", None) or []:
        title = getattr(box, "title", "") or getattr(getattr(box, "author", None), "name", "") or ""
        words = embed_words(box).removeprefix(str(getattr(box, "title", "") or "")).strip()
        entry.parts.append(
            _box("Embed", single_line(on_card(title, message, guild)), on_card(words, message, guild))
        )
    sent = staff_words(message) if own else None
    words = card_words(message)
    if sent:
        entry.who, entry.icon, entry.person = f"{sent[0]} (sent with the staff tools)", "👤", True
        answer = "\n".join(line for line in sent[1].splitlines() if not line.startswith("-# "))
        entry.parts += _lines(readable(answer, message, guild))
    elif words and own:
        _own_card(entry, message, icons.plain(words), guild, called)
    elif words:
        first, _, rest = words.partition("\n")
        title, body = (first, rest) if first.startswith("#") else ("", words)
        entry.parts.append(
            _box("Card", single_line(on_card(title, message, guild)), on_card(body, message, guild))
        )
    for file in uploads(message):
        name = single_line(getattr(file, "filename", "attachment"))
        url = single_line(getattr(file, "url", ""))
        entry.parts.append(f"📎 Attachment: {name}" + (f" — {url}" if url else ""))
    entry.parts = entry.parts or ["(no text)"]
    if entry.owner:
        entry.asks_ai = me is not None and any(_same_user(u, me) for u in mentioned)
        entry.asks_ai = entry.asks_ai or bool(re.search(r"\bai\b", content, re.I) and "@" in content)
        entry.command = content.split()[0] if content.startswith("!") else ""
    return entry


def _tree(parts: list[str]) -> list[str]:
    """`├─` for every line but the last, `└─` for the last; wrapped lines keep the trunk."""
    lines = []
    for index, part in enumerate(parts):
        last = index == len(parts) - 1
        first, *more = part.split("\n")
        lines.append(("   └─ " if last else "   ├─ ") + first)
        lines.extend(("         " if last else "   │     ") + line for line in more)
    return lines


def _summary(entries: list[Entry], final: str) -> list[str]:
    """What happened, in order."""
    events: list[str] = []
    seen: set[str] = set()

    def once(key: str, text: str) -> None:
        if key not in seen:
            seen.add(key)
            events.append(text)

    talked = 0
    staff: list[str] = []
    for index, entry in enumerate(entries):
        for key, words in entry.events:
            once(key, words)
        if entry.owner:
            once("opened", "User opened the ticket.")
            answer = next((later for later in entries[index + 1 :] if not later.owner), None)
            talked += entry.asks_ai or bool(answer and answer.ai)
            if entry.command:
                by = f" via {answer.other_bot}" if answer and answer.other_bot else ""
                once("cmd:" + entry.command, f'User ran the "{entry.command}" command{by}.')
        elif entry.person:
            name = entry.who.removesuffix(" (sent with the staff tools)")
            if name not in staff:
                staff.append(name)
    if talked:
        first = 1 if events and events[0].startswith("User opened") else 0
        events.insert(first, f"User talked to the AI helper ({talked} message{'' if talked == 1 else 's'}).")
    if staff:
        events.append("Staff replied: " + ", ".join(staff) + ".")
    events.append(final)
    return [f"{n}. {text}" for n, text in enumerate(events, 1)]


async def render(
    messages: Iterable[Any],
    channel: Any,
    data: dict[str, str] | None = None,
    record: Any = None,
    *,
    closed_by: Any = None,
    reason: str | None = None,
    called: str = "",
) -> str:
    """The whole file. `messages` are oldest first.

    `closed_by` (who closed it) and `reason` fill in the final status while the ticket is being closed, when the
    `record` doesn't have them yet. `called` are the pings the ticket's first card started with: it is drawn again when
    somebody takes the ticket, and doesn't show them after that.
    """
    messages = list(messages)
    guild = getattr(channel, "guild", None)
    me = getattr(guild, "me", None)
    topic = data or {}
    generated_at = datetime.now(UTC)
    owner_id = str(topic.get("owner") or record_value(record, "owner_id") or "")
    ticket_id = str(
        topic.get("id") or record_value(record, "ticket_id") or getattr(channel, "id", "") or UNKNOWN
    )
    bot_name = display_name(me) if me is not None else BRAND_NAME
    entries = [understand(message, guild, me, owner_id, called) for message in messages]

    opened = _as_datetime(record_value(record, "opened_at")) or _as_datetime(
        getattr(channel, "created_at", None)
    )
    still_open = closed_by is None and str(record_value(record, "status") or "").lower() not in ("", "closed")
    closed = _as_datetime(record_value(record, "closed_at")) or generated_at
    escalated = _as_datetime(record_value(record, "urgent_at"))
    if escalated is None:
        called = (entry.at for entry in entries if any(key == "handover" for key, _ in entry.events))
        escalated = next(called, None)

    # How it ended.
    closer_id = record_value(record, "closed_by") or getattr(closed_by, "id", None)
    closer_bot = bool(getattr(closed_by, "bot", False)) or (
        me is not None and str(closer_id) == str(getattr(me, "id", ""))
    )
    why = single_line(reason or record_value(record, "close_reason") or "")
    if closer_id and str(closer_id) == owner_id:
        final = "🔒 Closed by User"
        final_line = "User closed the ticket."
    elif closer_bot:
        final = "🔒 Closed automatically"
        final_line = "The bot closed the ticket."
    elif closer_id:
        name = display_name(closed_by) if closed_by is not None else _person(guild, closer_id, "staff")
        final = f"🔒 Closed by Staff ({name})"
        final_line = f"{name} closed the ticket."
    elif str(record_value(record, "status") or "").lower() not in ("", "closed"):
        final = "🟢 Still open (copy made before closing)"
        final_line = "A copy of the ticket was saved while it was still open."
    else:
        final = "🔒 Closed"
        final_line = "The ticket was closed."
    if why:
        final += f" — {why}"
        final_line = final_line.rstrip(".") + f": {why}."

    # Who claimed it.
    claimed = record_value(record, "claimed_by")
    staff_spoke = any(entry.person and not entry.owner for entry in entries)
    claimed_text = (
        _person(guild, claimed, "Unknown staff")
        if claimed
        else "❌ Unclaimed" + ("" if staff_spoke else " (No staff responded)")
    )

    # Counts and reply speed.
    users = sum(entry.person for entry in entries)
    bots = len(entries) - users
    waits = [
        (after.at - before.at).total_seconds()
        for before, after in zip(entries, entries[1:], strict=False)
        if before.person and not after.person and not after.events and before.at and after.at
    ]
    waits = [seconds for seconds in waits if 0 <= seconds <= REPLY_WINDOW_SECONDS]

    about = []
    if issue := record_value(record, "issue"):
        about.append(_row("Topic:", cards.heading(str(issue))))
    if region := record_value(record, "region"):
        about.append(_row("Region:", region_display(str(region))))
    if priority := record_value(record, "priority"):
        about.append(_row("Priority:", PRIORITY_LABELS.get(str(priority), str(priority).title())))

    owner = _person(guild, owner_id, UNKNOWN, with_id=True)
    title_pad = (WIDTH - 2 - len(TITLE) - 1) // 2
    lines = [
        TOP,
        "║" + " " * title_pad + TITLE + " " * (WIDTH - 2 - title_pad - len(TITLE) - 1) + "║",
        BOTTOM,
        "",
        "📌 TICKET OVERVIEW",
        DIVIDER,
        _row("Server:", single_line(getattr(guild, "name", UNKNOWN))),
        _row("Channel:", "#" + single_line(getattr(channel, "name", "ticket"))),
        _row("Ticket ID:", ticket_id),
        _row("Ticket Owner:", owner),
        *about,
        _row("Claimed By:", claimed_text),
        _row("Final Status:", final),
        "",
        "⏱️ TIMELINE & METRICS",
        DIVIDER,
        _row("Opened:", format_timestamp(opened)),
    ]
    if escalated:
        after = (
            f" (After {duration_text((escalated - opened).total_seconds(), short=True)})" if opened else ""
        )
        lines.append(_row("Escalated:", format_timestamp(escalated) + after))
    lines.append(_row("Copy Made:" if still_open else "Closed:", format_timestamp(closed)))
    if opened:
        label = "Open For:" if still_open else "Total Duration:"
        lines.append(_row(label, duration_text((closed - opened).total_seconds())))
    lines.append(
        _row(
            "Message Count:",
            f"{len(entries)} message{'' if len(entries) == 1 else 's'} ({users} User | {bots} Bot)",
        )
    )
    if waits:
        lines.append(_row("Avg Bot Reply:", f"~{sum(waits) / len(waits):.1f} seconds"))
    lines += ["", "📝 ACTIVITY SUMMARY", DIVIDER, *_summary(entries, final_line)]
    lines += ["", "💬 MESSAGE LOG", DIVIDER]
    for entry in entries:
        lines += [f"[{clock(entry.at)}] {entry.icon} {entry.who}", *_tree(entry.parts), ""]
    if not entries:
        lines += ["(no messages)", ""]
    zone = "UK time" if ZONE is not UTC else "UTC"
    lines += [DIVIDER, f"Generated by {bot_name} • {format_timestamp(generated_at)} ({zone})", END]
    return "\n".join(lines) + "\n"
