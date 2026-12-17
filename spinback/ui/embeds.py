"""The embed builders: ticket cards, the support panel text, priority and feedback cards, stats and archives."""

from __future__ import annotations

from datetime import UTC

import discord

from spinback.brand import logo
from spinback.brand.identity import BRAND_NAME, BRAND_SHORT, RULES_EMBLEM_NAMES
from spinback.brand.theme import AZURE, BLUE, CYAN, ICE, MUTED, NAVY, SKY, STEEL
from spinback.core.database import Database
from spinback.core.utils import PRIORITY_LABELS, issue_name, region_display, server_emoji
from spinback.staff.stats import MONTH_WINDOW_DAYS, RECENT_WINDOW_DAYS, TicketStats, format_duration

PANEL_COLOUR = SKY
TICKET_PANEL_FALLBACK_EMOJI = "🎟️"
COLOURS = {
    "reimburse": CYAN,
    "general": BLUE,
    "base": AZURE,
    "clan": STEEL,
    "shop": ICE,
    "raid": NAVY,
    "bug": SKY,
    "ingame": AZURE,
    "billing": ICE,
    "bounty": NAVY,
}


def embed(title: str, description: str, colour: discord.Colour = BLUE) -> discord.Embed:
    return discord.Embed(title=title, description=description, colour=colour)


TICKET_PANEL_TITLE = "Support"
TICKET_PANEL_INTRO = (
    "Need a hand? Pick what it's about below and fill in the short form. "
    "A private ticket opens that only you and staff can see."
)
TICKET_PANEL_FOOTER = (
    "Replies are quickest during the day and can take longer when it's busy. Please be patient."
)
TICKET_PANEL_CATEGORIES: tuple[tuple[str, str, str], ...] = (
    ("🎮", "In-game inquiries", "Raids, reports, getting raided, bugs, teleports"),
    ("🛒", "Billing", "Store, VIP, queue skips, ranks, packs, gems"),
    ("🗂️", "Bounty claims", "Claim from a bounty raid, with clips"),
    ("🎟️", "General", "Clans, pubs, linking, appeals, anything else"),
)
TICKET_TYPE_KEYS = ("ingame", "billing", "bounty", "general")
"""The ticket type stored for each panel line above, in the same order."""
"""The public ticket panel's category lines: emoji, bold heading, and the line under it."""


def ticket_panel_emblem(guild: discord.Guild | None) -> str:
    """The server's own logo emoji when it defines one, otherwise the design's mark."""
    found = server_emoji(guild, RULES_EMBLEM_NAMES + ("support", "ticket", "tickets"))
    return found or TICKET_PANEL_FALLBACK_EMOJI


def support_panel_text(guild: discord.Guild | None, invite: str = "") -> tuple[str, str, str]:
    """The panel's heading, its body (intro and every ticket type) and the small footer line."""
    heading = f"## {ticket_panel_emblem(guild)} {BRAND_SHORT} {TICKET_PANEL_TITLE}"
    lines = [TICKET_PANEL_INTRO]
    for emoji, name, details in TICKET_PANEL_CATEGORIES:
        lines += ["", f"{emoji} **{name}**", f"▸ {details}"]
    invite = invite.removeprefix("https://").removeprefix("http://").removeprefix("www.").rstrip("/")
    footer = f"-# {TICKET_PANEL_FOOTER}" + (f" • {invite}" if invite else "")
    return heading, "\n".join(lines), footer


def inactivity_indicator(
    last_activity_at: str, inactivity_hours: int, owner_left: bool = False
) -> tuple[str, str]:
    from datetime import datetime

    last = datetime.fromisoformat(last_activity_at)
    if last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    else:
        last = last.astimezone(UTC)
    elapsed = max(0, int((datetime.now(UTC) - last).total_seconds()))
    hours, remainder = divmod(elapsed, 3600)
    minutes = remainder // 60
    duration = f"{hours}h {minutes}m" if hours else f"{minutes}m"
    if owner_left or elapsed >= 2 * inactivity_hours * 3600:
        return "🔴", duration
    if elapsed >= inactivity_hours * 3600:
        return "🟡", duration
    return "🟢", duration


TICKET_FIELD_EMOJI = (
    ("gamertag", "🎮"),
    ("clan", "🛡️"),
    ("grid", "📍"),
    ("location", "📍"),
    ("what happened", "📝"),
    ("reason", "📝"),
)
"""Field labels used by the ticket forms, mapped to a matching emoji."""


def ticket_detail_fields(details: str) -> list[tuple[str, str]]:
    """Split a form answer like 'Gamertag: X' into (label, value) pairs."""
    fields: list[tuple[str, str]] = []
    current: tuple[str, list[str]] | None = None
    for raw_line in (details or "").splitlines():
        line = raw_line.rstrip()
        head, separator, tail = line.partition(":")
        if separator and len(head) <= 40 and tail.strip():
            if current:
                fields.append((current[0], " ".join(current[1]).strip()))
            current = (head.strip(), [tail.strip()])
        elif current and line.strip():
            current[1].append(line.strip())
        elif line.strip():
            fields.append(("Details", line.strip()))
    if current:
        fields.append((current[0], " ".join(current[1]).strip()))
    return [(label, value) for label, value in fields if value]


def ticket_embed(
    issue: str,
    region: str,
    details: str,
    status: str = "🟢",
    inactive_for: str = "0m",
    requester: str | None = None,
    ticket_id: str | None = None,
    guild_id: int | None = None,
    database: Database | None = None,
) -> discord.Embed:
    """Welcome panel for one ticket: who asked, what it is, and the submitted form."""
    result = embed(
        f"{status} 🎫 {issue_name(issue)} • Support ticket",
        "Your request is in the staff queue. Everything you write here stays private to you and staff.",
        COLOURS.get(issue, BLUE),
    )
    if requester:
        result.add_field(name="👤 Requested by", value=requester[:1024], inline=True)
    result.add_field(name="🗂️ Category", value=issue_name(issue)[:1024], inline=True)
    result.add_field(name="🌍 Region", value=region_display(region)[:1024], inline=True)
    if ticket_id:
        result.add_field(name="🆔 Reference", value=f"{ticket_id}"[:1024], inline=True)
    fields = ticket_detail_fields(details)
    if fields:
        for label, value in fields[:6]:
            emoji = next((mark for key, mark in TICKET_FIELD_EMOJI if key in label.lower()), "•")
            result.add_field(
                name=f"{emoji} {label}"[:256], value=discord.utils.escape_markdown(value)[:1024], inline=False
            )
    else:
        result.add_field(
            name="📝 Initial report",
            value=discord.utils.escape_markdown(details)[:1024] or "No details were given.",
            inline=False,
        )
    result.add_field(
        name="🕒 Activity",
        value=(
            f"Active • **{inactive_for}**"
            if status == "🟢" and inactive_for == "0m"
            else f"Inactive for **{inactive_for}**"
        ),
        inline=True,
    )
    result.set_footer(text="Keep replies in this channel • Times shown in UTC")
    if guild_id:
        result.set_thumbnail(url=logo.guild_logo_url(guild_id, database))
    return result


def priority_embed(priority: str, actor: discord.abc.User) -> discord.Embed:
    """Confirm a staff priority change inside the ticket channel."""
    label = PRIORITY_LABELS.get(priority, priority.title())
    result = embed(
        f"🚦 Priority set to {label}",
        "Staff triage this queue in priority order, and the change is recorded in the audit log.",
        BLUE,
    )
    result.set_footer(text=f"Set by {actor.display_name}")
    return result


def feedback_embed() -> discord.Embed:
    """Private rating request sent to a ticket owner after closure."""
    result = embed(
        "⭐ How did we do?",
        "Thanks for using support. Tap a star to rate the help you received — it takes a second, and staff only ever see the average.",
        BLUE,
    )
    result.set_footer(text="1 star = poor • 5 stars = excellent • You can change your rating any time")
    return result


def ticket_stats_embed(guild: discord.Guild, stats: TicketStats) -> discord.Embed:
    """Render one guild's ticket workload as a staff-facing statistics panel."""
    server = getattr(guild, "name", "this server")
    result = embed(
        f"📊 {server} • Support statistics",
        "Ticket workload and response times read straight from the ticket database. All times are UTC.",
        BLUE,
    )
    result.add_field(
        name="🎫 Open tickets",
        value=(
            f"Queue: **{stats.open_total}**\n"
            f"🙋 Unclaimed: **{stats.unclaimed}**\n"
            f"✅ Claimed: **{stats.claimed}**\n"
            f"🔒 Closure requested: **{stats.close_requested}**"
        ),
        inline=True,
    )
    result.add_field(
        name="📦 Closed tickets",
        value=(
            f"Last {RECENT_WINDOW_DAYS} days: **{stats.closed_recent}**\n"
            f"Last {MONTH_WINDOW_DAYS} days: **{stats.closed_month}**"
        ),
        inline=True,
    )
    result.add_field(
        name="⏱️ Response times",
        value=(
            f"First staff claim: **{format_duration(stats.average_claim_minutes)}**\n"
            f"Ticket closure: **{format_duration(stats.average_close_minutes)}**"
        ),
        inline=True,
    )
    result.add_field(
        name="🌍 Open by region",
        value=(
            "\n".join(f"{region}: **{count}**" for region, count in stats.regions)
            or "No open tickets right now."
        ),
        inline=True,
    )
    result.add_field(
        name="🥇 Most claims",
        value=(
            "\n".join(
                f"<@{staff_id}> — **{count}**"
                + (f" • {format_duration(minutes)} avg" if minutes is not None else "")
                for staff_id, count, minutes in stats.top_claimers
            )
            or "No claims recorded yet."
        ),
        inline=True,
    )
    result.add_field(
        name="🚦 Open by priority",
        value=(
            "\n".join(
                f"{PRIORITY_LABELS.get(priority, priority.title())}: **{count}**"
                for priority, count in stats.priorities
            )
            or "No open tickets right now."
        ),
        inline=True,
    )
    result.add_field(
        name="⭐ Feedback",
        value=(
            f"Average: **{stats.rating_average:.2f}/5**\nRatings: **{stats.rating_count}**"
            if stats.rating_average is not None
            else "No ratings yet. Owners are asked privately after closure."
        ),
        inline=True,
    )
    result.set_footer(text="Staff only • Use /ticket stats to refresh")
    return result


def ticket_archive_embed(
    ticket_id: str, region: str, issue: str, closer: discord.abc.User, reason: str, priority: str = "normal"
) -> discord.Embed:
    result = embed(
        f"📁 {BRAND_SHORT} • Ticket archived",
        "The ticket transcript is attached for staff records. The ticket channel has been closed.",
        MUTED,
    )
    result.add_field(name="Ticket ID", value=f"`{ticket_id}`", inline=True)
    result.add_field(name="Issue", value=issue_name(issue)[:1024], inline=True)
    result.add_field(name="Region", value=region, inline=True)
    result.add_field(name="Priority", value=PRIORITY_LABELS.get(priority, priority.title()), inline=True)
    result.add_field(name="Closed by", value=closer.mention, inline=True)
    result.add_field(name="Closing reason", value=discord.utils.escape_markdown(reason)[:1024], inline=False)
    result.set_footer(text=f"{BRAND_NAME} • Transcript attached • All times UTC")
    return result
