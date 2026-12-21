"""Render a ticket channel's history as the plain-text transcript staff keep.

The layout: a boxed title, then TICKET OVERVIEW (server, channel, ticket, owner, who claimed it, how it ended),
TIMELINE & METRICS (opened, escalated, closed, how long, message counts, how fast the bots answered), an
ACTIVITY SUMMARY worked out from the messages, and the MESSAGE LOG with one tree per message. Times are UK time.
Attachment bytes are never read, so the file stays small and the ticket closes fast.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, datetime, tzinfo
from typing import Any

from spinback.brand.identity import BRAND_NAME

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
MAX_BODY = 1500
"""Longest embed or card text kept per message; the rest is cut with an ellipsis."""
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
)
STAFF_ALERT = re.compile(r"^📣 .*? — (?P<notice>.+?)(?: \(ticket \*\*[^*]+\*\*\))?\.?$", re.S)
WAITED = re.compile(r"waited (\d+) ?min", re.I)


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


def _component_text(component: Any, out: list[str]) -> None:
    """Text inside a Components v2 card (text displays, nested in containers and sections)."""
    content = getattr(component, "content", None)
    if isinstance(content, str) and content.strip():
        out.append(content.strip())
    for attribute in ("children", "components"):
        for child in getattr(component, attribute, None) or []:
            _component_text(child, out)


MENTION = re.compile(r"<(@[!&]?|#)(\d+)>")


def readable(text: str, message: Any, guild: Any) -> str:
    """Turn <@id>, <@&id> and <#id> into @name, @role and #channel."""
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

    return MENTION.sub(name, text)


def _clip(text: str, limit: int = MAX_BODY) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _message_parts(message: Any, guild: Any) -> list[str]:
    """The lines under one message: who it mentioned, its text, embeds, cards and attachments."""
    parts: list[str] = []
    content = str(getattr(message, "content", "") or "").strip()
    roles = list(getattr(message, "role_mentions", None) or [])
    alert = STAFF_ALERT.match(content) if content.startswith("📣") else None
    if alert and _is_bot(message):
        notice = single_line(alert.group("notice"))
        icon, label = ("⏰", "SLA Reminder") if WAITED.search(notice) else ("📣", "Staff Alert")
        count = len(roles)
        who = f"Pinged {count} Staff Role{'s' if count != 1 else ''}" if count else "Pinged staff"
        parts.append(f'{icon} {label}: {who} — "{notice}"')
        content = ""
    users = [u for u in getattr(message, "mentions", None) or [] if not getattr(u, "bot", False)]
    if users and _is_bot(message) and not content.replace("<@", "").strip(" <>@!0123456789,"):
        parts.append("Mentioned: " + ", ".join("@" + display_name(u) for u in users))
        content = ""
    if content:
        parts.extend(_clip(readable(content, message, guild)).splitlines())
    for embed in getattr(message, "embeds", None) or []:
        title = single_line(
            getattr(embed, "title", "") or getattr(getattr(embed, "author", None), "name", "") or ""
        )
        body = str(getattr(embed, "description", "") or "").strip()
        fields = [
            f"{single_line(getattr(f, 'name', ''))}: {single_line(getattr(f, 'value', ''))}"
            for f in getattr(embed, "fields", None) or []
        ]
        text = readable("\n".join([body, *fields]).strip(), message, guild)
        lines = [line for line in _clip(text).splitlines() if line.strip()] if text else []
        parts.append("\n".join([f"📦 [Embed{': ' + title if title else ''}]", *lines]))
    card: list[str] = []
    for component in getattr(message, "components", None) or []:
        _component_text(component, card)
    if card and not getattr(message, "embeds", None):
        lines = [
            line for line in _clip(readable("\n".join(card), message, guild)).splitlines() if line.strip()
        ]
        parts.append("\n".join(["📦 [Card]", *lines]))
    for attachment in getattr(message, "attachments", None) or []:
        filename = single_line(getattr(attachment, "filename", "attachment"))
        url = single_line(getattr(attachment, "url", ""))
        parts.append(f"📎 Attachment: {filename}" + (f" — {url}" if url else ""))
    return parts or ["(no text)"]


def _tree(parts: list[str]) -> list[str]:
    """`├─` for every line but the last, `└─` for the last; wrapped lines keep the trunk."""
    lines = []
    for index, part in enumerate(parts):
        last = index == len(parts) - 1
        first, *more = part.split("\n")
        lines.append(("   └─ " if last else "   ├─ ") + first)
        lines.extend(("         " if last else "   │     ") + line for line in more)
    return lines


def _author_icon(message: Any, me: Any) -> str:
    if not _is_bot(message):
        return "👤"
    return "🤖" if _same_user(getattr(message, "author", None), me) or me is None else "⚙️"


def _summary(messages: list[Any], guild: Any, me: Any, owner_id: str, final: str) -> list[str]:
    """What happened, in order, worked out from the messages."""
    events: list[str] = []
    seen: set[str] = set()

    def once(key: str, text: str) -> None:
        if key not in seen:
            seen.add(key)
            events.append(text)

    ai_questions = 0
    staff_names: list[str] = []
    for index, message in enumerate(messages):
        author = getattr(message, "author", None)
        content = str(getattr(message, "content", "") or "")
        if _is_bot(message):
            roles = len(getattr(message, "role_mentions", None) or [])
            if content.startswith("📣") and "handed this ticket over" in content:
                once("handover", "The AI helper handed the ticket over and re-pinged staff.")
            elif content.startswith("📣") and (waited := WAITED.search(content)):
                once(
                    "sla",
                    f"Ticket went unanswered for {waited.group(1)} minutes, triggering an automated reminder.",
                )
            elif content.startswith("📣") and "opened" not in seen:
                once(
                    "opened",
                    f"User opened the ticket; bot notified {roles or 'the'} staff role{'s' if roles != 1 else ''}.",
                )
            continue
        if str(getattr(author, "id", "")) == owner_id:
            once("opened", "User opened the ticket.")
            mentions_ai = me is not None and any(
                _same_user(u, me) for u in getattr(message, "mentions", None) or []
            )
            if mentions_ai or re.search(r"\bai\b", content, re.I) and "@" in content:
                ai_questions += 1
            if content.strip().startswith("!"):
                command = content.strip().split()[0]
                answer = messages[index + 1] if index + 1 < len(messages) else None
                by = (
                    f" via {display_name(answer.author)}"
                    if answer is not None and _is_bot(answer) and not _same_user(answer.author, me)
                    else ""
                )
                once("cmd:" + command, f'User ran the "{command}" command{by}.')
        else:
            name = display_name(author)
            if name not in staff_names:
                staff_names.append(name)
    if ai_questions:
        events.insert(
            1 if events and events[0].startswith("User opened") else 0,
            f"User talked to the AI helper ({ai_questions} message{'s' if ai_questions != 1 else ''}).",
        )
    if staff_names:
        events.append("Staff replied: " + ", ".join(staff_names) + ".")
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
) -> str:
    """Render the plain-text transcript archived when a ticket closes.

    closed_by (the member or user who closed it) and reason fill in Final Status when the ticket record doesn't
    have them yet, which is the case while the ticket is being closed.
    """
    message_list = list(messages)
    guild = getattr(channel, "guild", None)
    me = getattr(guild, "me", None)
    topic = data or {}
    generated_at = datetime.now(UTC)
    owner_id = str(topic.get("owner") or record_value(record, "owner_id") or "")
    ticket_id = str(
        topic.get("id") or record_value(record, "ticket_id") or getattr(channel, "id", "") or UNKNOWN
    )
    bot_name = display_name(me) if me is not None else BRAND_NAME

    opened = _as_datetime(record_value(record, "opened_at")) or _as_datetime(
        getattr(channel, "created_at", None)
    )
    still_open = closed_by is None and str(record_value(record, "status") or "").lower() not in ("", "closed")
    closed = _as_datetime(record_value(record, "closed_at")) or generated_at
    escalated = _as_datetime(record_value(record, "urgent_at"))
    if escalated is None:
        for message in message_list:
            if _is_bot(message) and "handed this ticket over" in str(getattr(message, "content", "") or ""):
                escalated = _as_datetime(getattr(message, "created_at", None))
                break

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
    staff_spoke = any(
        not _is_bot(m) and str(getattr(getattr(m, "author", None), "id", "")) != owner_id
        for m in message_list
    )
    claimed_text = (
        _person(guild, claimed, "Unknown staff")
        if claimed
        else "❌ Unclaimed" + ("" if staff_spoke else " (No staff responded)")
    )

    # Counts and reply speed.
    bots = sum(1 for m in message_list if _is_bot(m))
    users = len(message_list) - bots
    waits = []
    for index, message in enumerate(message_list[:-1]):
        nxt = message_list[index + 1]
        if not _is_bot(message) and _is_bot(nxt):
            a, b = (
                _as_datetime(getattr(message, "created_at", None)),
                _as_datetime(getattr(nxt, "created_at", None)),
            )
            if a and b and 0 <= (b - a).total_seconds() <= REPLY_WINDOW_SECONDS:
                waits.append((b - a).total_seconds())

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
            f"{len(message_list)} message{'s' if len(message_list) != 1 else ''} ({users} User | {bots} Bot)",
        )
    )
    if waits:
        lines.append(_row("Avg Bot Reply:", f"~{sum(waits) / len(waits):.1f} seconds"))
    lines += ["", "📝 ACTIVITY SUMMARY", DIVIDER, *_summary(message_list, guild, me, owner_id, final_line)]
    lines += ["", "💬 MESSAGE LOG", DIVIDER]
    for message in message_list:
        icon = _author_icon(message, me)
        lines.append(
            f"[{clock(getattr(message, 'created_at', None))}] {icon} {author_label(getattr(message, 'author', None))}"
        )
        lines.extend(_tree(_message_parts(message, guild)))
        lines.append("")
    if not message_list:
        lines += ["(no messages)", ""]
    zone = "UK time" if ZONE is not UTC else "UTC"
    lines += [DIVIDER, f"Generated by {bot_name} • {format_timestamp(generated_at)} ({zone})", END]
    return "\n".join(lines) + "\n"
